"""Wildberries Promotion sync (Реклама).

Fetches campaign list + fullstats into local tables. Campaign detail
reads budget / cluster stats / minus phrases via an explicit whitelist.
Bid changes use PATCH /api/advert/v1/bids and only when allow_write=True.
Start, deposit and campaign creation stay forbidden.
Tables are created lazily (not via shared migrate).
"""
from __future__ import annotations

import base64
import io
import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import ads_sources
from .repository import ReviewRepository

_log = logging.getLogger(__name__)

WB_ADS_API_DEFAULT = ads_sources.ADS_DEFAULT_API_URLS["wb"]
FULLSTATS_MAX_DAYS = 31
FULLSTATS_BATCH = 50
ADVERTS_BATCH = 50
# WB fullstats: 3 req/min, interval 20s — stay safely above the interval.
FULLSTATS_SLEEP_SEC = 21.0
# GET /api/advert/v3/adverts: 5 req/s, interval 200 ms.
ADVERTS_SLEEP_SEC = 0.21

# POST bodies that only *read* data (WB uses POST for several getters).
READ_ONLY_POST_PATHS: frozenset[str] = frozenset(
    {
        "/api/advert/v2/budget",
        "/adv/v0/normquery/get-bids",
        "/adv/v0/normquery/get-minus",
        "/adv/v0/normquery/stats",
        "/adv/v1/normquery/stats",
        "/adv/v0/normquery/list",
        "/api/advert/v1/bids/min",
    }
)

# Mutating GETs (WB uses GET for start/pause/stop). Blocked unless allow_write.
MUTATING_GET_PATHS: frozenset[str] = frozenset(
    {
        "/adv/v0/start",
        "/adv/v0/pause",
        "/adv/v0/stop",
        "/adv/v0/rename",
    }
)

# Write POSTs allowed only when client is constructed with allow_write=True.
# Deposit / start / create campaign stay forbidden even then.
WRITE_POST_PATHS: frozenset[str] = frozenset(
    {
        "/adv/v0/normquery/set-minus",
    }
)

# WB changes listing bids with PATCH, not POST.
WRITE_PATCH_PATHS: frozenset[str] = frozenset(
    {
        "/api/advert/v1/bids",
    }
)

# Write GETs allowed only with allow_write=True (money-safe: pause only, never start).
WRITE_GET_PATHS: frozenset[str] = frozenset(
    {
        "/adv/v0/pause",
    }
)

# Bid changes are allowed only for these campaign statuses.
BID_WRITE_STATUSES = frozenset({4, 9, 11})
WB_SCOPE_PROMOTION = 1 << 6
WB_SCOPE_READ_ONLY = 1 << 30
# Do not block a web request longer than this. A longer WB pause is returned as an error.
MAX_INLINE_RATE_WAIT_SEC = 30.0

# Personal/service interval seconds. Base tokens use the stricter documented pause.
_PERSONAL_INTERVAL_SEC: dict[str, float] = {
    "/adv/v1/promotion/count": 0.2,
    "/api/advert/v3/adverts": 0.2,
    "/api/advert/v4/fullstats": 20.0,
    "/adv/v3/fullstats": 20.0,
    "/api/advert/v2/budget": 3.0,
    "/adv/v0/normquery/get-bids": 0.2,
    "/adv/v0/normquery/get-minus": 0.2,
    "/adv/v0/normquery/stats": 6.0,
    "/adv/v1/normquery/stats": 6.0,
    "/adv/v0/normquery/list": 0.2,
    "/api/advert/v1/bids/min": 3.0,
    "/api/advert/v1/bids": 0.2,
    "/adv/v0/pause": 0.2,
    "/adv/v0/normquery/set-minus": 0.2,
}
_BASE_INTERVAL_SEC: dict[str, float] = {
    "/adv/v1/promotion/count": 15 * 60,
    "/api/advert/v3/adverts": 60 * 60,
    "/api/advert/v4/fullstats": 60 * 60,
    "/adv/v3/fullstats": 60 * 60,
    "/api/advert/v2/budget": 15 * 60,
    "/adv/v0/normquery/get-bids": 12 * 60,
    "/adv/v0/normquery/get-minus": 12 * 60,
    "/adv/v0/normquery/stats": 12 * 60,
    "/adv/v1/normquery/stats": 30 * 60,
    "/adv/v0/normquery/list": 12 * 60,
    "/api/advert/v1/bids/min": 12 * 60,
    "/api/advert/v1/bids": 30 * 60,
    "/adv/v0/pause": 12 * 60,
    "/adv/v0/normquery/set-minus": 12 * 60,
}
_WRITE_PATHS = frozenset(
    {
        "/api/advert/v1/bids",
        "/adv/v0/pause",
        "/adv/v0/normquery/set-minus",
    }
)
_RATE_LOCK = threading.Lock()
_RATE_NEXT_AT: dict[tuple[str, str], float] = {}

# WB campaign statuses (Promotion API).
STATUS_LABELS: dict[int, str] = {
    -1: "Удалена",
    4: "Готова",
    7: "Завершена",
    8: "Отклонена",
    9: "Активна",
    11: "Пауза",
}
# fullstats only for these.
STATS_STATUSES = {7, 9, 11}

_SYNC_JOBS_GUARD = threading.Lock()
_SYNC_JOBS: dict[int, dict[str, Any]] = {}
_SYNC_RUN_LOCKS: dict[int, threading.Lock] = {}


def user_ads_sync_lock(user_id: int) -> threading.Lock:
    uid = int(user_id)
    with _SYNC_JOBS_GUARD:
        lock = _SYNC_RUN_LOCKS.get(uid)
        if lock is None:
            lock = threading.Lock()
            _SYNC_RUN_LOCKS[uid] = lock
        return lock


def _utc_now() -> datetime:
    return datetime.now(UTC)


def parse_iso_date(value: str | None, *, field: str) -> date:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError(f"Укажите {field}")
    try:
        return date.fromisoformat(raw[:10])
    except ValueError as exc:
        raise ValueError(f"{field} должна быть в формате ГГГГ-ММ-ДД") from exc


def validate_period(date_from: date, date_to: date) -> None:
    if date_from > date_to:
        raise ValueError("Дата «с» не может быть позже даты «по»")
    if (date_to - date_from).days + 1 > FULLSTATS_MAX_DAYS:
        raise ValueError(f"Период не больше {FULLSTATS_MAX_DAYS} дней (лимит WB fullstats)")


def _jwt_payload(token: str) -> dict[str, Any]:
    try:
        parts = str(token or "").strip().split(".")
        if len(parts) < 2:
            return {}
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _token_is_base(token: str) -> bool:
    try:
        return int(_jwt_payload(token).get("acc") or 0) == 1
    except (TypeError, ValueError):
        return False


def _rate_group(path: str) -> str:
    if path in ("/api/advert/v4/fullstats", "/adv/v3/fullstats"):
        return "fullstats"
    return path


def _method_interval_sec(token: str, path: str) -> float:
    table = _BASE_INTERVAL_SEC if _token_is_base(token) else _PERSONAL_INTERVAL_SEC
    return float(table.get(path) or 0.2)


def _reserve_rate_slot(token: str, path: str) -> None:
    """Space WB calls by the documented interval. Shared across client instances."""
    group = _rate_group(path)
    key = (token, group)
    interval = _method_interval_sec(token, path)
    while True:
        with _RATE_LOCK:
            now = time.monotonic()
            ready_at = _RATE_NEXT_AT.get(key, 0.0)
            wait = ready_at - now
            if wait <= 0:
                _RATE_NEXT_AT[key] = now + interval
                return
        if wait > MAX_INLINE_RATE_WAIT_SEC:
            raise RuntimeError(
                f"WB Ads limit: следующий запрос можно отправить через {int(wait) + 1} с"
            )
        time.sleep(wait)


def _retry_after_sec(exc: HTTPError, fallback: float) -> float:
    raw = ""
    try:
        raw = str(exc.headers.get("X-Ratelimit-Retry") or exc.headers.get("X-RateLimit-Retry") or "")
    except Exception:
        raw = ""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = 0.0
    if value <= 0:
        value = fallback
    return max(value, 0.0)


def _assert_token_allows(token: str, path: str) -> None:
    payload = _jwt_payload(token)
    if not payload:
        return
    try:
        exp = int(payload.get("exp") or 0)
    except (TypeError, ValueError):
        exp = 0
    if exp and exp <= int(time.time()):
        raise RuntimeError("WB Ads: токен просрочен")
    try:
        mask = int(payload.get("s") or 0)
    except (TypeError, ValueError):
        mask = 0
    if mask and not (mask & WB_SCOPE_PROMOTION):
        raise RuntimeError("WB Ads: у токена нет категории Продвижение")
    if path in _WRITE_PATHS and mask & WB_SCOPE_READ_ONLY:
        raise RuntimeError("WB Ads: токен только на чтение, запись ставки запрещена")


def status_label(status: int | None) -> str:
    if status is None:
        return "—"
    try:
        code = int(status)
    except (TypeError, ValueError):
        return str(status)
    return STATUS_LABELS.get(code, str(code))


def calc_drr_pct(spend: float, revenue: float) -> float | None:
    """Рекламный ДРР = расход / сумма заказов из рекламы * 100."""
    if revenue is None or revenue <= 0:
        return None
    return round((float(spend or 0) / float(revenue)) * 100.0, 2)


def calc_roas(spend: float, revenue: float) -> float | None:
    """ROAS = сумма заказов из рекламы / расход."""
    if spend is None or float(spend) <= 0:
        return None
    return round(float(revenue or 0) / float(spend), 2)


def calc_ctr_pct(clicks: float, views: float) -> float | None:
    """CTR = клики / показы * 100."""
    if views is None or float(views) <= 0:
        return None
    return round((float(clicks or 0) / float(views)) * 100.0, 2)


def ensure_ads_campaign_tables(repo: ReviewRepository) -> None:
    """Lazy DDL for campaign + daily stats. Safe to call repeatedly."""
    ads_sources.ensure_ads_tables(repo)
    with repo._connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ads_campaigns (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                source_id BIGINT NOT NULL REFERENCES ads_sources(id) ON DELETE CASCADE,
                marketplace TEXT NOT NULL DEFAULT 'wb',
                advert_id BIGINT NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                status INTEGER,
                bid_type TEXT NOT NULL DEFAULT '',
                payment_type TEXT NOT NULL DEFAULT '',
                placements_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                nm_settings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
                wb_created_at TIMESTAMPTZ,
                wb_started_at TIMESTAMPTZ,
                wb_updated_at TIMESTAMPTZ,
                wb_deleted_at TIMESTAMPTZ,
                change_time TIMESTAMPTZ,
                autopilot_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                last_synced_at TIMESTAMPTZ,
                raw_json JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL,
                UNIQUE (user_id, source_id, advert_id)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ads_campaigns_user_source
            ON ads_campaigns(user_id, source_id, status)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ads_stats_daily (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                source_id BIGINT NOT NULL REFERENCES ads_sources(id) ON DELETE CASCADE,
                advert_id BIGINT NOT NULL,
                stat_date DATE NOT NULL,
                views BIGINT NOT NULL DEFAULT 0,
                clicks BIGINT NOT NULL DEFAULT 0,
                atbs BIGINT NOT NULL DEFAULT 0,
                orders BIGINT NOT NULL DEFAULT 0,
                canceled BIGINT NOT NULL DEFAULT 0,
                shks BIGINT NOT NULL DEFAULT 0,
                spend DOUBLE PRECISION NOT NULL DEFAULT 0,
                sum_price DOUBLE PRECISION NOT NULL DEFAULT 0,
                cpc DOUBLE PRECISION NOT NULL DEFAULT 0,
                ctr DOUBLE PRECISION NOT NULL DEFAULT 0,
                cr DOUBLE PRECISION NOT NULL DEFAULT 0,
                updated_at TIMESTAMPTZ NOT NULL,
                UNIQUE (user_id, source_id, advert_id, stat_date)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ads_stats_daily_period
            ON ads_stats_daily(user_id, source_id, stat_date)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ads_stats_placement_daily (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                source_id BIGINT NOT NULL REFERENCES ads_sources(id) ON DELETE CASCADE,
                advert_id BIGINT NOT NULL,
                stat_date DATE NOT NULL,
                placement TEXT NOT NULL,
                views BIGINT NOT NULL DEFAULT 0,
                clicks BIGINT NOT NULL DEFAULT 0,
                orders BIGINT NOT NULL DEFAULT 0,
                spend DOUBLE PRECISION NOT NULL DEFAULT 0,
                sum_price DOUBLE PRECISION NOT NULL DEFAULT 0,
                updated_at TIMESTAMPTZ NOT NULL,
                UNIQUE (user_id, source_id, advert_id, stat_date, placement)
            )
            """
        )


class WbAdsClient:
    """Promotion API client — money-safe by default.

    Read: GET (non-mutating) + whitelisted read-only POST.
    Write: only when ``allow_write=True`` and path is in WRITE_* sets.
    Deposit / start are never allowed.
    """

    def __init__(
        self,
        api_key: str,
        *,
        api_url: str | None = None,
        timeout: int = 45,
        allow_write: bool = False,
    ) -> None:
        self.api_key = str(api_key or "").strip()
        if not self.api_key:
            raise ValueError("Пустой API-ключ Promotion")
        base = str(api_url or WB_ADS_API_DEFAULT).strip().rstrip("/")
        self.api_url = base or WB_ADS_API_DEFAULT
        self.timeout = timeout
        self.allow_write = bool(allow_write)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, object] | None = None,
        body: dict[str, object] | list[object] | None = None,
    ) -> Any:
        method_u = method.upper()
        clean_path = str(path or "").split("?", 1)[0]
        if method_u == "GET":
            if body is not None:
                raise RuntimeError("WB Ads GET cannot carry a body")
            if clean_path in MUTATING_GET_PATHS:
                if not self.allow_write or clean_path not in WRITE_GET_PATHS:
                    raise RuntimeError(f"WB Ads client forbids GET {clean_path} (read-only)")
        elif method_u == "POST":
            if clean_path in READ_ONLY_POST_PATHS:
                pass
            elif self.allow_write and clean_path in WRITE_POST_PATHS:
                pass
            else:
                raise RuntimeError(f"WB Ads client forbids POST {clean_path} (read-only)")
        elif method_u == "PATCH":
            if self.allow_write and clean_path in WRITE_PATCH_PATHS:
                pass
            else:
                raise RuntimeError(f"WB Ads client forbids PATCH {clean_path} (read-only)")
        else:
            raise RuntimeError(f"WB Ads client forbids {method_u} (read-only)")
        _assert_token_allows(self.api_key, clean_path)
        qs = (
            ("?" + urlencode({k: v for k, v in (params or {}).items() if v is not None}))
            if params
            else ""
        )
        url = f"{self.api_url}{clean_path}{qs}"
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {
            "Authorization": self.api_key,
            "Accept": "application/json",
            "User-Agent": "FeedPilot-AdsWB/1.0",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        last_error: Exception | None = None
        for attempt in range(2):
            _reserve_rate_slot(self.api_key, clean_path)
            req = Request(url, method=method_u, headers=headers, data=data)
            try:
                with urlopen(req, timeout=self.timeout) as resp:
                    payload = resp.read()
                    if not payload:
                        return {}
                    return json.loads(payload.decode("utf-8"))
            except HTTPError as exc:
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="replace")[:500]
                except Exception:
                    pass
                last_error = RuntimeError(
                    f"WB Ads HTTP {exc.code}: {err_body or exc.reason}"
                )
                if exc.code != 429 or attempt == 1:
                    raise last_error from exc
                wait = _retry_after_sec(exc, _method_interval_sec(self.api_key, clean_path))
                if wait > MAX_INLINE_RATE_WAIT_SEC:
                    raise RuntimeError(
                        f"WB Ads HTTP 429: повторите через {int(wait) + 1} с"
                    ) from exc
                _log.warning(
                    "WB Ads rate limited path=%s, retry after %.0fs",
                    clean_path,
                    wait,
                )
                time.sleep(wait)
        raise last_error or RuntimeError("WB Ads request failed")

    def get_campaign_count(self) -> dict[str, Any]:
        data = self._request("GET", "/adv/v1/promotion/count")
        return data if isinstance(data, dict) else {}

    def get_adverts(self, advert_ids: list[int]) -> list[dict[str, Any]]:
        if not advert_ids:
            return []
        # v3 accepts advertIds alone. Do not mix it with statuses, next or limit.
        ids = ",".join(str(int(x)) for x in advert_ids[:ADVERTS_BATCH])
        data = self._request(
            "GET",
            "/api/advert/v3/adverts",
            params={"advertIds": ids},
        )
        rows: list[dict[str, Any]] = []
        if isinstance(data, dict):
            items = data.get("adverts")
            if isinstance(items, list):
                rows = [x for x in items if isinstance(x, dict)]
            else:
                for key in ("data", "items"):
                    maybe = data.get(key)
                    if isinstance(maybe, list):
                        rows = [x for x in maybe if isinstance(x, dict)]
                        break
        elif isinstance(data, list):
            rows = [x for x in data if isinstance(x, dict)]
        return [normalize_advert_payload(row) for row in rows]

    def get_fullstats_v4(
        self,
        advert_ids: list[int],
        *,
        begin: date,
        end: date,
    ) -> list[dict[str, Any]]:
        if not advert_ids:
            return []
        ids = ",".join(str(int(x)) for x in advert_ids)
        data = self._request(
            "GET",
            "/api/advert/v4/fullstats",
            params={
                "advertIds": ids,
                "beginDate": begin.isoformat(),
                "endDate": end.isoformat(),
            },
        )
        if isinstance(data, dict):
            rows = data.get("rows")
            if isinstance(rows, list):
                return [x for x in rows if isinstance(x, dict)]
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
        raise RuntimeError("WB v4 fullstats: неожиданный ответ")

    def get_fullstats(
        self,
        advert_ids: list[int],
        *,
        begin: date,
        end: date,
    ) -> list[dict[str, Any]]:
        if not advert_ids:
            return []
        ids = ",".join(str(int(x)) for x in advert_ids)
        data = self._request(
            "GET",
            "/adv/v3/fullstats",
            params={
                "ids": ids,
                "beginDate": begin.isoformat(),
                "endDate": end.isoformat(),
            },
        )
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
        if isinstance(data, dict):
            for key in ("data", "stats", "items"):
                maybe = data.get(key)
                if isinstance(maybe, list):
                    return [x for x in maybe if isinstance(x, dict)]
        return []

    def get_budgets(self, advert_ids: list[int]) -> list[dict[str, Any]]:
        ids = [int(x) for x in advert_ids if int(x) > 0][:50]
        if not ids:
            return []
        data = self._request("POST", "/api/advert/v2/budget", body={"advertIds": ids})
        if isinstance(data, dict):
            items = data.get("adverts")
            if isinstance(items, list):
                return [x for x in items if isinstance(x, dict)]
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
        return []

    def get_normquery_bids(self, pairs: list[tuple[int, int]]) -> list[dict[str, Any]]:
        items = [
            {"advert_id": int(advert_id), "nm_id": int(nm_id)}
            for advert_id, nm_id in pairs
            if int(advert_id) > 0 and int(nm_id) > 0
        ][:100]
        if not items:
            return []
        data = self._request("POST", "/adv/v0/normquery/get-bids", body={"items": items})
        if isinstance(data, dict):
            bids = data.get("bids")
            if isinstance(bids, list):
                return [x for x in bids if isinstance(x, dict)]
        return []

    def get_minus_phrases(self, pairs: list[tuple[int, int]]) -> list[dict[str, Any]]:
        items = [
            {"advert_id": int(advert_id), "nm_id": int(nm_id)}
            for advert_id, nm_id in pairs
            if int(advert_id) > 0 and int(nm_id) > 0
        ][:100]
        if not items:
            return []
        data = self._request("POST", "/adv/v0/normquery/get-minus", body={"items": items})
        if isinstance(data, dict):
            rows = data.get("items")
            if isinstance(rows, list):
                return [x for x in rows if isinstance(x, dict)]
        return []

    def get_normquery_stats_v0(
        self,
        pairs: list[tuple[int, int]],
        *,
        begin: date,
        end: date,
    ) -> list[dict[str, Any]]:
        items = [
            {"advert_id": int(advert_id), "nm_id": int(nm_id)}
            for advert_id, nm_id in pairs
            if int(advert_id) > 0 and int(nm_id) > 0
        ][:100]
        if not items:
            return []
        data = self._request(
            "POST",
            "/adv/v0/normquery/stats",
            body={"from": begin.isoformat(), "to": end.isoformat(), "items": items},
        )
        if isinstance(data, dict):
            stats = data.get("stats")
            if isinstance(stats, list):
                return [x for x in stats if isinstance(x, dict)]
        return []

    def get_normquery_stats_v1(
        self,
        pairs: list[tuple[int, int]],
        *,
        begin: date,
        end: date,
    ) -> list[dict[str, Any]]:
        items = [
            {"advertId": int(advert_id), "nmId": int(nm_id)}
            for advert_id, nm_id in pairs
            if int(advert_id) > 0 and int(nm_id) > 0
        ][:100]
        if not items:
            return []
        data = self._request(
            "POST",
            "/adv/v1/normquery/stats",
            body={"from": begin.isoformat(), "to": end.isoformat(), "items": items},
        )
        if isinstance(data, dict):
            rows = data.get("items")
            if isinstance(rows, list):
                return [x for x in rows if isinstance(x, dict)]
        return []

    def get_min_bids(
        self,
        *,
        advert_id: int,
        nm_ids: list[int],
        payment_type: str,
        placements: list[str],
    ) -> dict[int, dict[str, int]]:
        """Minimum bids in kopecks. Recommendations use WB type ``recommendation``."""
        ids = [int(nm_id) for nm_id in nm_ids if int(nm_id) > 0][:100]
        if not ids:
            return {}
        payment = str(payment_type or "").strip().lower()
        if payment not in ("cpm", "cpc"):
            raise ValueError("Для минимальной ставки нужен тип оплаты cpm или cpc")
        place_types: list[str] = []
        for placement in placements:
            raw = str(placement or "").strip().lower()
            mapped = "recommendation" if raw == "recommendations" else raw
            if mapped not in ("combined", "search", "recommendation"):
                raise ValueError(f"Некорректный placement: {placement}")
            if mapped not in place_types:
                place_types.append(mapped)
        data = self._request(
            "POST",
            "/api/advert/v1/bids/min",
            body={
                "advert_id": int(advert_id),
                "nm_ids": ids,
                "payment_type": payment,
                "placement_types": place_types,
            },
        )
        out: dict[int, dict[str, int]] = {}
        rows = data.get("bids") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return out
        for row in rows:
            if not isinstance(row, dict):
                continue
            nm_id = _int(row.get("nm_id") or row.get("nmId"))
            if nm_id <= 0:
                continue
            bucket: dict[str, int] = {}
            for bid in row.get("bids") or []:
                if not isinstance(bid, dict):
                    continue
                kind = str(bid.get("type") or "").strip().lower()
                if kind == "recommendation":
                    kind = "recommendations"
                if kind in ("combined", "search", "recommendations"):
                    bucket[kind] = _int(bid.get("value"))
            if bucket:
                out[nm_id] = bucket
        return out

    def set_nm_bids(
        self,
        advert_id: int,
        nm_bids: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Change listing bids. Requires allow_write=True. Never deposits."""
        if not self.allow_write:
            raise RuntimeError("WB Ads client forbids set_nm_bids (read-only)")
        clean: list[dict[str, Any]] = []
        for row in nm_bids[:100]:
            if not isinstance(row, dict):
                continue
            nm_id = int(row.get("nm_id") or 0)
            bid = int(row.get("bid_kopecks") or 0)
            placement = str(row.get("placement") or "search").strip() or "search"
            if nm_id <= 0 or bid <= 0:
                continue
            if placement not in ("search", "recommendations", "combined"):
                raise ValueError(f"Некорректный placement: {placement}")
            clean.append(
                {"nm_id": nm_id, "bid_kopecks": bid, "placement": placement}
            )
        if not clean:
            raise ValueError("Нет ставок для отправки")
        data = self._request(
            "PATCH",
            "/api/advert/v1/bids",
            body={"bids": [{"advert_id": int(advert_id), "nm_bids": clean}]},
        )
        return data if isinstance(data, dict) else {"raw": data}

    def pause_campaign(self, advert_id: int) -> Any:
        """Pause active campaign. Requires allow_write=True. Never starts/deposits."""
        if not self.allow_write:
            raise RuntimeError("WB Ads client forbids pause_campaign (read-only)")
        return self._request("GET", "/adv/v0/pause", params={"id": int(advert_id)})

    def set_minus_phrases(
        self,
        *,
        advert_id: int,
        nm_id: int,
        norm_queries: list[str],
    ) -> Any:
        """Set minus phrases for advert+nm. Empty list clears all. Needs allow_write."""
        if not self.allow_write:
            raise RuntimeError("WB Ads client forbids set_minus_phrases (read-only)")
        phrases = [str(x).strip() for x in norm_queries if str(x).strip()][:1000]
        return self._request(
            "POST",
            "/adv/v0/normquery/set-minus",
            body={
                "advert_id": int(advert_id),
                "nm_id": int(nm_id),
                "norm_queries": phrases,
            },
        )


def _extract_advert_ids_from_count(payload: dict[str, Any]) -> list[tuple[int, str | None]]:
    """Return [(advert_id, changeTime), ...] from /adv/v1/promotion/count."""
    out: list[tuple[int, str | None]] = []
    seen: set[int] = set()
    groups = payload.get("adverts")
    if not isinstance(groups, list):
        return out
    for group in groups:
        if not isinstance(group, dict):
            continue
        advert_list = group.get("advert_list") or group.get("advertList") or []
        if not isinstance(advert_list, list):
            continue
        for item in advert_list:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("advertId", item.get("advert_id", item.get("id")))
            try:
                advert_id = int(raw_id)
            except (TypeError, ValueError):
                continue
            if advert_id in seen:
                continue
            seen.add(advert_id)
            change = item.get("changeTime") or item.get("change_time")
            out.append((advert_id, str(change) if change else None))
    return out


def _chunks(items: list[int], size: int) -> list[list[int]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _parse_ts(value: object) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.startswith("2100-"):
        return None
    try:
        # Support +03:00 and Z
        normalized = text.replace("Z", "+00:00")
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def _num(value: object, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: object, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalize_placements(raw: object) -> dict[str, bool]:
    """v2 returns flags, v3 returns placement names such as combined or search."""
    if isinstance(raw, dict):
        return {
            "search": bool(raw.get("search")),
            "recommendations": bool(raw.get("recommendations")),
            "combined": bool(raw.get("combined")),
        }
    if isinstance(raw, list):
        names = {str(item).strip().lower() for item in raw}
        return {
            "search": "search" in names,
            "recommendations": "recommendations" in names or "recommendation" in names,
            "combined": "combined" in names,
        }
    return {}


def normalize_advert_payload(advert: dict[str, Any]) -> dict[str, Any]:
    """Map GET /api/advert/v3/adverts into the stored campaign shape."""
    out = dict(advert)
    advert_id = _int(advert.get("id") or advert.get("advertId") or advert.get("advert_id"))
    if advert_id > 0:
        out["id"] = advert_id
    settings = dict(advert["settings"]) if isinstance(advert.get("settings"), dict) else {}
    payment = (
        settings.get("payment_type")
        or settings.get("paymentType")
        or advert.get("payment_type")
        or ""
    )
    if payment:
        settings["payment_type"] = str(payment).strip().lower()
    placements = _normalize_placements(settings.get("placements"))
    if placements:
        settings["placements"] = placements
    out["settings"] = settings

    raw_nms = advert.get("nm_settings")
    if not isinstance(raw_nms, list):
        raw_nms = advert.get("nms") if isinstance(advert.get("nms"), list) else []
    nm_settings: list[dict[str, Any]] = []
    bid_kinds: set[str] = set()
    for item in raw_nms:
        if not isinstance(item, dict):
            continue
        nm_id = _int(item.get("nm_id") or item.get("nmId"))
        if nm_id <= 0:
            continue
        bids = (
            dict(item["bids_kopecks"])
            if isinstance(item.get("bids_kopecks"), dict)
            else {}
        )
        raw_bids = item.get("bids")
        if isinstance(raw_bids, list):
            for bid in raw_bids:
                if not isinstance(bid, dict):
                    continue
                kind = str(bid.get("type") or "").strip().lower()
                value = _int(bid.get("value"))
                if kind == "combined":
                    bids["search"] = value
                    bids["recommendations"] = value
                    bid_kinds.add("combined")
                elif kind in ("search", "recommendations"):
                    bids[kind] = value
                    bid_kinds.add(kind)
        subject = item.get("subject") if isinstance(item.get("subject"), dict) else {}
        nm_settings.append(
            {"nm_id": nm_id, "subject": subject, "bids_kopecks": bids}
        )
    if nm_settings or isinstance(advert.get("nms"), list):
        out["nm_settings"] = nm_settings

    bid_type = str(advert.get("bid_type") or advert.get("bidType") or "").strip().lower()
    if not bid_type:
        if placements.get("combined") or "combined" in bid_kinds:
            bid_type = "unified"
        elif (
            placements.get("search")
            or placements.get("recommendations")
            or bid_kinds
        ):
            bid_type = "manual"
    if bid_type:
        out["bid_type"] = bid_type

    timestamps = (
        dict(advert["timestamps"]) if isinstance(advert.get("timestamps"), dict) else {}
    )
    if timestamps.get("deleted") is None and "ended" in timestamps:
        timestamps["deleted"] = timestamps.get("ended")
    if timestamps:
        out["timestamps"] = timestamps
    return out


def upsert_campaign(
    repo: ReviewRepository,
    *,
    user_id: int,
    source_id: int,
    advert: dict[str, Any],
    change_time: str | None = None,
) -> None:
    ensure_ads_campaign_tables(repo)
    now = _utc_now()
    advert = normalize_advert_payload(advert)
    advert_id = _int(advert.get("id") or advert.get("advertId") or advert.get("advert_id"))
    if advert_id <= 0:
        return
    settings = advert.get("settings") if isinstance(advert.get("settings"), dict) else {}
    timestamps = advert.get("timestamps") if isinstance(advert.get("timestamps"), dict) else {}
    name = str(settings.get("name") or advert.get("name") or f"РК {advert_id}").strip()
    status = advert.get("status")
    try:
        status_i = int(status) if status is not None else None
    except (TypeError, ValueError):
        status_i = None
    bid_type = str(advert.get("bid_type") or advert.get("bidType") or "").strip().lower()
    payment_type = str(settings.get("payment_type") or advert.get("payment_type") or "").strip().lower()
    placements = settings.get("placements") if isinstance(settings.get("placements"), dict) else {}
    nm_settings = advert.get("nm_settings") if isinstance(advert.get("nm_settings"), list) else []
    with repo._connect() as conn:
        conn.execute(
            repo._sql(
                """
                INSERT INTO ads_campaigns (
                    user_id, source_id, marketplace, advert_id, name, status,
                    bid_type, payment_type, placements_json, nm_settings_json,
                    wb_created_at, wb_started_at, wb_updated_at, wb_deleted_at,
                    change_time, autopilot_enabled, last_synced_at, raw_json,
                    created_at, updated_at
                ) VALUES (
                    ?, ?, 'wb', ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, FALSE, ?, ?,
                    ?, ?
                )
                ON CONFLICT (user_id, source_id, advert_id) DO UPDATE SET
                    name = EXCLUDED.name,
                    status = EXCLUDED.status,
                    bid_type = EXCLUDED.bid_type,
                    payment_type = EXCLUDED.payment_type,
                    placements_json = EXCLUDED.placements_json,
                    nm_settings_json = EXCLUDED.nm_settings_json,
                    wb_created_at = EXCLUDED.wb_created_at,
                    wb_started_at = EXCLUDED.wb_started_at,
                    wb_updated_at = EXCLUDED.wb_updated_at,
                    wb_deleted_at = EXCLUDED.wb_deleted_at,
                    change_time = COALESCE(EXCLUDED.change_time, ads_campaigns.change_time),
                    last_synced_at = EXCLUDED.last_synced_at,
                    raw_json = EXCLUDED.raw_json,
                    updated_at = EXCLUDED.updated_at
                """
            ),
            (
                user_id,
                source_id,
                advert_id,
                name,
                status_i,
                bid_type,
                payment_type,
                repo._json_param(placements),
                repo._json_param(nm_settings),
                _parse_ts(timestamps.get("created")),
                _parse_ts(timestamps.get("started")),
                _parse_ts(timestamps.get("updated")),
                _parse_ts(timestamps.get("deleted")),
                _parse_ts(change_time),
                now,
                repo._json_param(advert),
                now,
                now,
            ),
        )


def upsert_stats_days(
    repo: ReviewRepository,
    *,
    user_id: int,
    source_id: int,
    advert_id: int,
    days: list[dict[str, Any]],
) -> int:
    """Upsert daily rows from fullstats days[]. Returns rows written."""
    ensure_ads_campaign_tables(repo)
    if not days:
        return 0
    now = _utc_now()
    written = 0
    with repo._connect() as conn:
        for day in days:
            if not isinstance(day, dict):
                continue
            # Day can be nested under "date" at top of day object.
            raw_date = day.get("date")
            if not raw_date:
                # Some payloads only have metrics at day level without date — skip.
                continue
            try:
                stat_date = date.fromisoformat(str(raw_date)[:10])
            except ValueError:
                continue
            views = _int(day.get("views"))
            clicks = _int(day.get("clicks"))
            atbs = _int(day.get("atbs"))
            orders = _int(day.get("orders"))
            canceled = _int(day.get("canceled"))
            shks = _int(day.get("shks"))
            spend = _num(day.get("sum"))
            sum_price = _num(day.get("sum_price") or day.get("sumPrice"))
            cpc = _num(day.get("cpc"))
            ctr = _num(day.get("ctr"))
            cr = _num(day.get("cr"))
            conn.execute(
                repo._sql(
                    """
                    INSERT INTO ads_stats_daily (
                        user_id, source_id, advert_id, stat_date,
                        views, clicks, atbs, orders, canceled, shks,
                        spend, sum_price, cpc, ctr, cr, updated_at
                    ) VALUES (
                        ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?
                    )
                    ON CONFLICT (user_id, source_id, advert_id, stat_date) DO UPDATE SET
                        views = EXCLUDED.views,
                        clicks = EXCLUDED.clicks,
                        atbs = EXCLUDED.atbs,
                        orders = EXCLUDED.orders,
                        canceled = EXCLUDED.canceled,
                        shks = EXCLUDED.shks,
                        spend = EXCLUDED.spend,
                        sum_price = EXCLUDED.sum_price,
                        cpc = EXCLUDED.cpc,
                        ctr = EXCLUDED.ctr,
                        cr = EXCLUDED.cr,
                        updated_at = EXCLUDED.updated_at
                    """
                ),
                (
                    user_id,
                    source_id,
                    advert_id,
                    stat_date.isoformat(),
                    views,
                    clicks,
                    atbs,
                    orders,
                    canceled,
                    shks,
                    spend,
                    sum_price,
                    cpc,
                    ctr,
                    cr,
                    now,
                ),
            )
            written += 1
    return written


def _normalize_placement(value: object) -> str:
    raw = str(value or "").strip().lower()
    if raw in ("recommendation", "recommendations"):
        return "recommendations"
    if raw == "search":
        return "search"
    if raw == "combined":
        return "combined"
    return ""


def aggregate_v4_fullstats(
    rows: list[dict[str, Any]],
) -> tuple[dict[int, list[dict[str, Any]]], dict[tuple[int, str, str], dict[str, Any]]]:
    """Split v4 rows into campaign-day totals and placement-day totals.

    Spend, views and clicks come from direct conversion rows.
    Order sum and orders include direct, multicard and associated rows of that zone.
    """
    zones: dict[tuple[int, str, str], dict[str, Any]] = {}
    for row in rows:
        advert_id = _int(row.get("advertId") or row.get("advert_id"))
        raw_date = str(row.get("date") or "")[:10]
        placement = _normalize_placement(row.get("placement"))
        if advert_id <= 0 or not raw_date or not placement:
            continue
        key = (advert_id, raw_date, placement)
        bucket = zones.setdefault(
            key,
            {
                "advert_id": advert_id,
                "date": raw_date,
                "placement": placement,
                "views": 0,
                "clicks": 0,
                "orders": 0,
                "spend": 0.0,
                "sum_price": 0.0,
            },
        )
        conversion = str(row.get("conversionType") or row.get("conversion_type") or "direct").strip().lower()
        bucket["orders"] += _int(row.get("orders"))
        bucket["sum_price"] += _num(row.get("sumPrice") or row.get("sum_price"))
        if conversion in ("", "direct"):
            bucket["views"] += _int(row.get("views"))
            bucket["clicks"] += _int(row.get("clicks"))
            bucket["spend"] += _num(row.get("sum"))

    totals: dict[int, dict[str, dict[str, Any]]] = {}
    for (advert_id, raw_date, _placement), bucket in zones.items():
        day = totals.setdefault(advert_id, {}).setdefault(
            raw_date,
            {
                "date": raw_date,
                "views": 0,
                "clicks": 0,
                "orders": 0,
                "sum": 0.0,
                "sum_price": 0.0,
            },
        )
        day["views"] += int(bucket["views"])
        day["clicks"] += int(bucket["clicks"])
        day["orders"] += int(bucket["orders"])
        day["sum"] += float(bucket["spend"])
        day["sum_price"] += float(bucket["sum_price"])
    days_by_advert = {
        advert_id: [days[key] for key in sorted(days)]
        for advert_id, days in totals.items()
    }
    return days_by_advert, zones


def replace_placement_stats(
    repo: ReviewRepository,
    *,
    user_id: int,
    source_id: int,
    advert_ids: list[int],
    date_from: date,
    date_to: date,
    zones: dict[tuple[int, str, str], dict[str, Any]],
) -> int:
    """Replace placement rows for these campaigns and dates with the latest WB answer."""
    ensure_ads_campaign_tables(repo)
    ids = [int(advert_id) for advert_id in advert_ids if int(advert_id) > 0]
    if ids:
        placeholders = ", ".join("?" for _ in ids)
        with repo._connect() as conn:
            conn.execute(
                repo._sql(
                    f"""
                    DELETE FROM ads_stats_placement_daily
                    WHERE user_id = ? AND source_id = ?
                      AND advert_id IN ({placeholders})
                      AND stat_date >= ? AND stat_date <= ?
                    """
                ),
                (
                    user_id,
                    source_id,
                    *ids,
                    date_from.isoformat(),
                    date_to.isoformat(),
                ),
            )
    return upsert_placement_stats(
        repo, user_id=user_id, source_id=source_id, zones=zones
    )


def upsert_placement_stats(
    repo: ReviewRepository,
    *,
    user_id: int,
    source_id: int,
    zones: dict[tuple[int, str, str], dict[str, Any]],
) -> int:
    ensure_ads_campaign_tables(repo)
    if not zones:
        return 0
    now = _utc_now()
    written = 0
    with repo._connect() as conn:
        for bucket in zones.values():
            conn.execute(
                repo._sql(
                    """
                    INSERT INTO ads_stats_placement_daily (
                        user_id, source_id, advert_id, stat_date, placement,
                        views, clicks, orders, spend, sum_price, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (user_id, source_id, advert_id, stat_date, placement) DO UPDATE SET
                        views = EXCLUDED.views,
                        clicks = EXCLUDED.clicks,
                        orders = EXCLUDED.orders,
                        spend = EXCLUDED.spend,
                        sum_price = EXCLUDED.sum_price,
                        updated_at = EXCLUDED.updated_at
                    """
                ),
                (
                    user_id,
                    source_id,
                    int(bucket["advert_id"]),
                    str(bucket["date"]),
                    str(bucket["placement"]),
                    int(bucket["views"]),
                    int(bucket["clicks"]),
                    int(bucket["orders"]),
                    float(bucket["spend"]),
                    float(bucket["sum_price"]),
                    now,
                ),
            )
            written += 1
    return written


def _day_metrics_from_fullstats_item(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize fullstats item into list of {date, views, clicks, ...}."""
    days = item.get("days")
    if isinstance(days, list) and days:
        out: list[dict[str, Any]] = []
        for day in days:
            if not isinstance(day, dict):
                continue
            # Prefer day-level totals; if missing, sum apps.
            if day.get("views") is None and isinstance(day.get("apps"), list):
                agg = {
                    "date": day.get("date"),
                    "views": 0,
                    "clicks": 0,
                    "atbs": 0,
                    "orders": 0,
                    "canceled": 0,
                    "shks": 0,
                    "sum": 0.0,
                    "sum_price": 0.0,
                    "cpc": 0.0,
                    "ctr": 0.0,
                    "cr": 0.0,
                }
                for app in day["apps"]:
                    if not isinstance(app, dict):
                        continue
                    agg["views"] += _int(app.get("views"))
                    agg["clicks"] += _int(app.get("clicks"))
                    agg["atbs"] += _int(app.get("atbs"))
                    agg["orders"] += _int(app.get("orders"))
                    agg["canceled"] += _int(app.get("canceled"))
                    agg["shks"] += _int(app.get("shks"))
                    agg["sum"] += _num(app.get("sum"))
                    agg["sum_price"] += _num(app.get("sum_price") or app.get("sumPrice"))
                out.append(agg)
            else:
                out.append(day)
        return out

    # Fallback: single aggregate row for "today" range without days — skip if no date.
    return []


def sync_wb_source(
    repo: ReviewRepository,
    *,
    user_id: int,
    source_id: int,
    date_from: date,
    date_to: date,
    sleep_between_fullstats: bool = True,
    progress: Callable[[str], None] | None = None,
    advert_id: int | None = None,
) -> dict[str, Any]:
    """Pull campaigns + stats for one WB ads source. Read-only against WB."""
    validate_period(date_from, date_to)
    ensure_ads_campaign_tables(repo)
    source = ads_sources.get_source(
        repo, user_id=user_id, source_id=source_id, include_secrets=True
    )
    if source is None:
        raise ValueError("Источник рекламы не найден")
    if str(source.get("marketplace") or "").lower() != "wb":
        raise ValueError("Синхронизация кампаний сейчас доступна только для WB")
    if not source.get("is_active"):
        raise ValueError("Источник отключён")
    api_key = str(source.get("api_key") or "").strip()
    if not api_key:
        raise ValueError("У источника нет API-ключа")

    def _progress(message: str) -> None:
        if progress is not None:
            progress(message)

    client = WbAdsClient(api_key, api_url=str(source.get("api_url") or "") or None)
    _progress("Читаем список кампаний из WB…")
    count_payload = client.get_campaign_count()
    id_pairs = _extract_advert_ids_from_count(count_payload)
    advert_ids = [aid for aid, _ in id_pairs]
    change_map = {aid: cts for aid, cts in id_pairs}
    only_advert = int(advert_id) if advert_id else 0
    if only_advert > 0:
        advert_ids = [only_advert]
        change_map = {only_advert: change_map.get(only_advert)}

    campaigns_upserted = 0
    advert_batches = _chunks(advert_ids, ADVERTS_BATCH)
    for batch_idx, batch in enumerate(advert_batches):
        if batch_idx > 0 and sleep_between_fullstats:
            time.sleep(ADVERTS_SLEEP_SEC)
        details = client.get_adverts(batch)
        found_ids = set()
        for advert in details:
            aid = _int(advert.get("id") or advert.get("advertId"))
            found_ids.add(aid)
            upsert_campaign(
                repo,
                user_id=user_id,
                source_id=source_id,
                advert=advert,
                change_time=change_map.get(aid),
            )
            campaigns_upserted += 1
        # Minimal stub rows for ids returned by count but missing from details.
        for aid in batch:
            if aid in found_ids:
                continue
            upsert_campaign(
                repo,
                user_id=user_id,
                source_id=source_id,
                advert={"id": aid, "settings": {"name": f"РК {aid}"}, "status": None},
                change_time=change_map.get(aid),
            )
            campaigns_upserted += 1

    # Stats only for campaigns that can have fullstats (or all known ids —
    # WB will return what it can; unknown/unsupported are skipped).
    stats_ids: list[int] = []
    with repo._connect() as conn:
        rows = conn.execute(
            repo._sql(
                """
                SELECT advert_id, status FROM ads_campaigns
                WHERE user_id = ? AND source_id = ?
                """
            ),
            (user_id, source_id),
        ).fetchall()
    for row in rows:
        d = repo._row_to_dict(row)
        aid = _int(d.get("advert_id"))
        st = d.get("status")
        try:
            st_i = int(st) if st is not None else None
        except (TypeError, ValueError):
            st_i = None
        if only_advert > 0 and aid != only_advert:
            continue
        if st_i is None or st_i in STATS_STATUSES:
            if aid > 0:
                stats_ids.append(aid)
    if only_advert > 0 and only_advert not in stats_ids:
        stats_ids.append(only_advert)

    stats_rows = 0
    batches = _chunks(stats_ids, FULLSTATS_BATCH)
    for idx, batch in enumerate(batches):
        if idx > 0 and sleep_between_fullstats:
            _progress(
                f"Пауза лимита WB перед статистикой {idx + 1} из {len(batches)}…"
            )
            time.sleep(FULLSTATS_SLEEP_SEC)
        _progress(
            f"Статистика WB: пачка {idx + 1} из {max(1, len(batches))}…"
            if batches
            else "Статистика WB: кампаний для выгрузки нет"
        )
        used_v4 = False
        v4_error: RuntimeError | None = None
        for attempt in range(2):
            try:
                v4_rows = client.get_fullstats_v4(batch, begin=date_from, end=date_to)
                days_by_advert, zones = aggregate_v4_fullstats(v4_rows)
                if v4_rows and not zones:
                    raise RuntimeError("WB v4 fullstats: строки без зон показов")
                replace_placement_stats(
                    repo,
                    user_id=user_id,
                    source_id=source_id,
                    advert_ids=batch,
                    date_from=date_from,
                    date_to=date_to,
                    zones=zones,
                )
                used_v4 = True
                v4_error = None
                break
            except RuntimeError as exc:
                v4_error = exc
                days_by_advert = {}
                rate_limited = "429" in str(exc)
                if attempt == 0 and rate_limited and sleep_between_fullstats:
                    _log.warning(
                        "WB v4 fullstats rate limited source=%s, retry after %.0fs: %s",
                        source_id,
                        FULLSTATS_SLEEP_SEC,
                        exc,
                    )
                    _progress("Пауза лимита WB, повтор статистики…")
                    time.sleep(FULLSTATS_SLEEP_SEC)
                    continue
                break
        if not used_v4 and v4_error is not None:
            _log.warning("WB v4 fullstats batch failed source=%s: %s", source_id, v4_error)
        if used_v4:
            for aid, day_rows in days_by_advert.items():
                stats_rows += upsert_stats_days(
                    repo,
                    user_id=user_id,
                    source_id=source_id,
                    advert_id=aid,
                    days=day_rows,
                )
            continue
        # v4 and v3 share the same fullstats limit: 3 requests/min, 20s apart.
        if sleep_between_fullstats:
            _progress("Пауза лимита WB перед запасной статистикой…")
            time.sleep(FULLSTATS_SLEEP_SEC)
        try:
            items = client.get_fullstats(batch, begin=date_from, end=date_to)
        except RuntimeError as exc:
            # Don't fail the whole sync if one batch of stats fails (e.g. empty).
            _log.warning("WB fullstats batch failed source=%s: %s", source_id, exc)
            continue
        for item in items:
            aid = _int(item.get("advertId") or item.get("advert_id") or item.get("id"))
            if aid <= 0:
                continue
            day_rows = _day_metrics_from_fullstats_item(item)
            # If no days but top-level metrics exist, synthesize one row for date_to.
            if not day_rows and (item.get("views") is not None or item.get("sum") is not None):
                day_rows = [
                    {
                        "date": date_to.isoformat(),
                        "views": item.get("views"),
                        "clicks": item.get("clicks"),
                        "atbs": item.get("atbs"),
                        "orders": item.get("orders"),
                        "canceled": item.get("canceled"),
                        "shks": item.get("shks"),
                        "sum": item.get("sum"),
                        "sum_price": item.get("sum_price") or item.get("sumPrice"),
                        "cpc": item.get("cpc"),
                        "ctr": item.get("ctr"),
                        "cr": item.get("cr"),
                    }
                ]
            stats_rows += upsert_stats_days(
                repo,
                user_id=user_id,
                source_id=source_id,
                advert_id=aid,
                days=day_rows,
            )

    return {
        "ok": True,
        "source_id": source_id,
        "marketplace": "wb",
        "campaigns": campaigns_upserted,
        "advert_ids": len(advert_ids),
        "stats_rows": stats_rows,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "write_enabled": False,
    }


def sync_wb_sources(
    repo: ReviewRepository,
    *,
    user_id: int,
    date_from: date,
    date_to: date,
    source_id: int | None = None,
    sleep_between_fullstats: bool = True,
    progress: Callable[[str], None] | None = None,
    advert_id: int | None = None,
) -> dict[str, Any]:
    validate_period(date_from, date_to)
    ensure_ads_campaign_tables(repo)
    sources = ads_sources.list_sources(repo, user_id=user_id, include_secrets=False)
    wb_sources = [
        s
        for s in sources
        if str(s.get("marketplace") or "").lower() == "wb" and bool(s.get("is_active"))
    ]
    if source_id is not None:
        wb_sources = [s for s in wb_sources if int(s["id"]) == int(source_id)]
        if not wb_sources:
            raise ValueError("Активный WB-источник не найден")
    if not wb_sources:
        raise ValueError("Нет активных WB-источников рекламы")

    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    with user_ads_sync_lock(user_id):
        for src in wb_sources:
            sid = int(src["id"])
            try:
                results.append(
                    sync_wb_source(
                        repo,
                        user_id=user_id,
                        source_id=sid,
                        date_from=date_from,
                        date_to=date_to,
                    sleep_between_fullstats=sleep_between_fullstats,
                    progress=progress,
                    advert_id=advert_id,
                )
                )
            except Exception as exc:  # noqa: BLE001 — collect per-source, don't abort others
                _log.exception("WB ads sync failed source=%s", sid)
                errors.append({"source_id": sid, "error": str(exc)})
                try:
                    from . import ads_alerts

                    ads_alerts.emit_alert(
                        repo,
                        user_id=user_id,
                        source_id=sid,
                        advert_id=None,
                        kind=ads_alerts.KIND_SYNC_ERROR,
                        severity="error",
                        title="Ошибка синка WB",
                        message=str(exc)[:500],
                    )
                except Exception:  # noqa: BLE001
                    pass

    return {
        "ok": not errors or bool(results),
        "results": results,
        "errors": errors,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "write_enabled": False,
        "sync_supported": True,
    }


def list_campaigns_with_stats(
    repo: ReviewRepository,
    *,
    user_id: int,
    date_from: date,
    date_to: date,
    source_id: int | None = None,
) -> dict[str, Any]:
    validate_period(date_from, date_to)
    ensure_ads_campaign_tables(repo)

    params: list[Any] = [user_id]
    where = ["c.user_id = ?", "c.marketplace = 'wb'"]
    if source_id is not None:
        where.append("c.source_id = ?")
        params.append(int(source_id))

    sql = f"""
        SELECT
            c.id,
            c.source_id,
            c.advert_id,
            c.name,
            c.status,
            c.bid_type,
            c.payment_type,
            c.autopilot_enabled,
            c.placements_json,
            c.nm_settings_json,
            c.last_synced_at,
            s.account_name AS source_name,
            COALESCE(st.spend, 0) AS spend,
            COALESCE(st.sum_price, 0) AS sum_price,
            COALESCE(st.orders, 0) AS orders,
            COALESCE(st.views, 0) AS views,
            COALESCE(st.clicks, 0) AS clicks
        FROM ads_campaigns c
        INNER JOIN ads_sources s
          ON s.id = c.source_id
         AND s.user_id = c.user_id
         AND s.deleted_at IS NULL
        LEFT JOIN (
            SELECT
                source_id,
                advert_id,
                SUM(spend) AS spend,
                SUM(sum_price) AS sum_price,
                SUM(orders) AS orders,
                SUM(views) AS views,
                SUM(clicks) AS clicks
            FROM ads_stats_daily
            WHERE user_id = ?
              AND stat_date >= ?
              AND stat_date <= ?
            GROUP BY source_id, advert_id
        ) st ON st.source_id = c.source_id AND st.advert_id = c.advert_id
        WHERE {" AND ".join(where)}
        ORDER BY COALESCE(st.spend, 0) DESC, c.advert_id DESC
    """
    # Bind order: subquery user/dates first, then outer where params.
    bind: list[Any] = [user_id, date_from.isoformat(), date_to.isoformat(), *params]

    with repo._connect() as conn:
        rows = conn.execute(repo._sql(sql), tuple(bind)).fetchall()

    # Autopilot flags live in ads_autopilot_rules (P3); keep list resilient if
    # the module/table is unavailable.
    rules_map: dict[tuple[int, int], dict[str, Any]] = {}
    try:
        from . import ads_autopilot as ads_autopilot_mod

        rules_map = ads_autopilot_mod.list_rules_map(repo, user_id=user_id)
    except Exception:  # noqa: BLE001
        rules_map = {}

    floor_alerts: set[tuple[int, int]] = set()
    try:
        from . import ads_autopilot as ads_autopilot_mod

        floor_alerts = ads_autopilot_mod.campaigns_blocked_at_min_bid(
            repo,
            user_id=user_id,
            campaigns=[repo._row_to_dict(row) for row in rows],
            rules_map=rules_map,
        )
    except Exception:  # noqa: BLE001
        floor_alerts = set()

    items: list[dict[str, Any]] = []
    total_spend = 0.0
    total_revenue = 0.0
    total_orders = 0
    total_views = 0
    total_clicks = 0
    for row in rows:
        d = repo._row_to_dict(row)
        spend = _num(d.get("spend"))
        revenue = _num(d.get("sum_price"))
        orders = _int(d.get("orders"))
        views = _int(d.get("views"))
        clicks = _int(d.get("clicks"))
        total_spend += spend
        total_revenue += revenue
        total_orders += orders
        total_views += views
        total_clicks += clicks
        st = d.get("status")
        try:
            st_i = int(st) if st is not None else None
        except (TypeError, ValueError):
            st_i = None
        sid = int(d.get("source_id") or 0)
        aid = int(d.get("advert_id") or 0)
        rule = rules_map.get((sid, aid)) or {}
        items.append(
            {
                "id": d.get("id"),
                "source_id": d.get("source_id"),
                "source_name": d.get("source_name"),
                "advert_id": d.get("advert_id"),
                "name": d.get("name"),
                "status": st_i,
                "status_label": status_label(st_i),
                "bid_type": d.get("bid_type") or "",
                "payment_type": d.get("payment_type") or "",
                "spend": round(spend, 2),
                "sum_price": round(revenue, 2),
                "orders": orders,
                "views": views,
                "clicks": clicks,
                "drr_pct": calc_drr_pct(spend, revenue),
                "roas": calc_roas(spend, revenue),
                "ctr_pct": calc_ctr_pct(clicks, views),
                "autopilot_enabled": bool(rule.get("enabled")),
                "drr_floor_alert": (sid, aid) in floor_alerts,
                "autopilot_dry_run": False,
                "autopilot_target_drr_pct": rule.get("target_drr_pct") if rule else None,
                "last_synced_at": d.get("last_synced_at"),
            }
        )

    return {
        "items": items,
        "count": len(items),
        "kpi": {
            "spend": round(total_spend, 2),
            "sum_price": round(total_revenue, 2),
            "orders": total_orders,
            "views": total_views,
            "clicks": total_clicks,
            "drr_pct": calc_drr_pct(total_spend, total_revenue),
            "roas": calc_roas(total_spend, total_revenue),
            "ctr_pct": calc_ctr_pct(total_clicks, total_views),
            "campaigns": len(items),
        },
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "sync_supported": True,
        "write_enabled": False,
        "live_writes_enabled": False,
    }


def _nm_ids_from_settings(nm_settings: object) -> list[int]:
    out: list[int] = []
    if not isinstance(nm_settings, list):
        return out
    for row in nm_settings:
        if not isinstance(row, dict):
            continue
        nm = _int(row.get("nm_id") or row.get("nmId"))
        if nm > 0 and nm not in out:
            out.append(nm)
    return out


def _normalize_nm_rows(nm_settings: object) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not isinstance(nm_settings, list):
        return rows
    for item in nm_settings:
        if not isinstance(item, dict):
            continue
        nm_id = _int(item.get("nm_id") or item.get("nmId"))
        if nm_id <= 0:
            continue
        bids = item.get("bids_kopecks") if isinstance(item.get("bids_kopecks"), dict) else {}
        subject = item.get("subject") if isinstance(item.get("subject"), dict) else {}
        rows.append(
            {
                "nm_id": nm_id,
                "subject_id": subject.get("id"),
                "subject_name": subject.get("name") or "",
                "bid_search_kopecks": _int(bids.get("search")),
                "bid_recommendations_kopecks": _int(bids.get("recommendations")),
            }
        )
    return rows


def _aggregate_v0_cluster_stats(payload_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten /adv/v0/normquery/stats into one row per phrase."""
    out: list[dict[str, Any]] = []
    for block in payload_rows:
        advert_id = _int(block.get("advert_id") or block.get("advertId"))
        nm_id = _int(block.get("nm_id") or block.get("nmId"))
        stats = block.get("stats")
        if not isinstance(stats, list):
            continue
        for st in stats:
            if not isinstance(st, dict):
                continue
            phrase = str(st.get("norm_query") or st.get("normQuery") or "").strip()
            if not phrase:
                continue
            views = _int(st.get("views"))
            clicks = _int(st.get("clicks"))
            orders = _int(st.get("orders"))
            # v0 sample has cpc as integer-like; spend may be absent — derive if possible.
            spend = _num(st.get("sum") or st.get("spend"))
            if spend <= 0 and clicks > 0 and st.get("cpc") is not None:
                spend = _num(st.get("cpc")) * clicks
            out.append(
                {
                    "advert_id": advert_id,
                    "nm_id": nm_id,
                    "norm_query": phrase,
                    "views": views,
                    "clicks": clicks,
                    "orders": orders,
                    "atbs": _int(st.get("atbs")),
                    "avg_pos": _num(st.get("avg_pos") or st.get("avgPos")),
                    "cpc": _num(st.get("cpc")),
                    "cpm": _num(st.get("cpm")),
                    "ctr": _num(st.get("ctr")),
                    "spend": round(spend, 2),
                    "drr_pct": None,
                }
            )
    out.sort(key=lambda r: (-float(r.get("spend") or 0), -int(r.get("orders") or 0)))
    return out


def _aggregate_v1_cluster_stats(payload_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate /adv/v1/normquery/stats daily rows by (nm, phrase)."""
    bucket: dict[tuple[int, int, str], dict[str, Any]] = {}
    for block in payload_rows:
        advert_id = _int(block.get("advertId") or block.get("advert_id"))
        daily = block.get("dailyStats") or block.get("daily_stats") or []
        if not isinstance(daily, list):
            continue
        for day in daily:
            if not isinstance(day, dict):
                continue
            st = day.get("stat") if isinstance(day.get("stat"), dict) else day
            phrase = str(st.get("normQuery") or st.get("norm_query") or "").strip()
            if not phrase:
                continue
            # nm may only be at block level in some payloads; try day too.
            nm_id = _int(block.get("nmId") or block.get("nm_id") or st.get("nmId") or st.get("nm_id"))
            key = (advert_id, nm_id, phrase)
            row = bucket.get(key)
            if row is None:
                row = {
                    "advert_id": advert_id,
                    "nm_id": nm_id,
                    "norm_query": phrase,
                    "views": 0,
                    "clicks": 0,
                    "orders": 0,
                    "atbs": 0,
                    "spend": 0.0,
                    "avg_pos_sum": 0.0,
                    "avg_pos_n": 0,
                    "cpc": 0.0,
                    "cpm": 0.0,
                    "ctr": 0.0,
                }
                bucket[key] = row
            views = _int(st.get("views"))
            clicks = _int(st.get("clicks"))
            orders = _int(st.get("orders"))
            spend = _num(st.get("spend") or st.get("sum"))
            row["views"] += views
            row["clicks"] += clicks
            row["orders"] += orders
            row["atbs"] += _int(st.get("atbs"))
            row["spend"] += spend
            avg_pos = st.get("avgPos", st.get("avg_pos"))
            if avg_pos is not None:
                row["avg_pos_sum"] += _num(avg_pos)
                row["avg_pos_n"] += 1
    out: list[dict[str, Any]] = []
    for row in bucket.values():
        views = int(row["views"])
        clicks = int(row["clicks"])
        spend = float(row["spend"])
        out.append(
            {
                "advert_id": row["advert_id"],
                "nm_id": row["nm_id"],
                "norm_query": row["norm_query"],
                "views": views,
                "clicks": clicks,
                "orders": int(row["orders"]),
                "atbs": int(row["atbs"]),
                "avg_pos": round(row["avg_pos_sum"] / row["avg_pos_n"], 2) if row["avg_pos_n"] else 0.0,
                "cpc": round(spend / clicks, 2) if clicks else 0.0,
                "cpm": round(spend / views * 1000, 2) if views else 0.0,
                "ctr": round(clicks / views * 100, 2) if views else 0.0,
                "spend": round(spend, 2),
                "drr_pct": None,
            }
        )
    out.sort(key=lambda r: (-float(r.get("spend") or 0), -int(r.get("orders") or 0)))
    return out


_PLACEMENT_ORDER_LABELS = {
    "search": "Поиск",
    "recommendations": "Рекомендации",
    "combined": "Поиск и рекомендации",
}


def _campaign_placement_orders(
    repo: ReviewRepository,
    *,
    user_id: int,
    source_id: int,
    advert_id: int,
    date_from: date,
    date_to: date,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, int]]]:
    """Orders by placement for one campaign and period."""
    ensure_ads_campaign_tables(repo)
    with repo._connect() as conn:
        rows = conn.execute(
            repo._sql(
                """
                SELECT stat_date, placement, orders, spend, sum_price
                FROM ads_stats_placement_daily
                WHERE user_id = ? AND source_id = ? AND advert_id = ?
                  AND stat_date >= ? AND stat_date <= ?
                ORDER BY stat_date ASC, placement ASC
                """
            ),
            (
                user_id,
                source_id,
                advert_id,
                date_from.isoformat(),
                date_to.isoformat(),
            ),
        ).fetchall()
    totals: dict[str, dict[str, Any]] = {}
    by_day: dict[str, dict[str, int]] = {}
    for raw in rows:
        row = repo._row_to_dict(raw)
        placement = _normalize_placement(row.get("placement"))
        if not placement:
            continue
        day = str(row.get("stat_date") or "")[:10]
        orders = _int(row.get("orders"))
        bucket = totals.setdefault(
            placement,
            {"placement": placement, "orders": 0, "spend": 0.0, "sum_price": 0.0},
        )
        bucket["orders"] += orders
        bucket["spend"] += _num(row.get("spend"))
        bucket["sum_price"] += _num(row.get("sum_price"))
        if day:
            by_day.setdefault(day, {})[placement] = (
                by_day.get(day, {}).get(placement, 0) + orders
            )
    order = ("search", "recommendations", "combined")
    summary = []
    for placement in order:
        bucket = totals.get(placement)
        if not bucket:
            continue
        summary.append(
            {
                "placement": placement,
                "label": _PLACEMENT_ORDER_LABELS[placement],
                "orders": int(bucket["orders"]),
                "spend": round(float(bucket["spend"]), 2),
                "sum_price": round(float(bucket["sum_price"]), 2),
            }
        )
    return summary, by_day


def get_campaign_detail(
    repo: ReviewRepository,
    *,
    user_id: int,
    source_id: int,
    advert_id: int,
    date_from: date,
    date_to: date,
    live: bool = True,
) -> dict[str, Any]:
    """Campaign card: DB metrics + optional live budget/clusters/minus (read-only)."""
    validate_period(date_from, date_to)
    ensure_ads_campaign_tables(repo)
    advert_id = int(advert_id)
    source_id = int(source_id)

    with repo._connect() as conn:
        row = conn.execute(
            repo._sql(
                """
                SELECT c.*, s.account_name AS source_name, s.is_active AS source_is_active
                FROM ads_campaigns c
                INNER JOIN ads_sources s
                  ON s.id = c.source_id AND s.user_id = c.user_id AND s.deleted_at IS NULL
                WHERE c.user_id = ? AND c.source_id = ? AND c.advert_id = ?
                  AND c.marketplace = 'wb'
                LIMIT 1
                """
            ),
            (user_id, source_id, advert_id),
        ).fetchone()
        if row is None:
            raise ValueError("Кампания не найдена")
        camp = repo._row_to_dict(row)
        day_rows = conn.execute(
            repo._sql(
                """
                SELECT stat_date, views, clicks, atbs, orders, spend, sum_price, cpc, ctr, cr
                FROM ads_stats_daily
                WHERE user_id = ? AND source_id = ? AND advert_id = ?
                  AND stat_date >= ? AND stat_date <= ?
                ORDER BY stat_date ASC
                """
            ),
            (user_id, source_id, advert_id, date_from.isoformat(), date_to.isoformat()),
        ).fetchall()

    daily = []
    spend = 0.0
    revenue = 0.0
    orders = 0
    views = 0
    clicks = 0
    for drow in day_rows:
        d = repo._row_to_dict(drow)
        day_spend = _num(d.get("spend"))
        day_rev = _num(d.get("sum_price"))
        day_orders = _int(d.get("orders"))
        day_views = _int(d.get("views"))
        day_clicks = _int(d.get("clicks"))
        spend += day_spend
        revenue += day_rev
        orders += day_orders
        views += day_views
        clicks += day_clicks
        daily.append(
            {
                "date": str(d.get("stat_date") or "")[:10],
                "views": day_views,
                "clicks": day_clicks,
                "orders": day_orders,
                "spend": round(day_spend, 2),
                "sum_price": round(day_rev, 2),
                "drr_pct": calc_drr_pct(day_spend, day_rev),
            }
        )

    st = camp.get("status")
    try:
        st_i = int(st) if st is not None else None
    except (TypeError, ValueError):
        st_i = None

    nm_settings = camp.get("nm_settings_json")
    if isinstance(camp.get("nm_settings"), list):
        nm_settings = camp.get("nm_settings")
    # _row_to_dict converts *_json → without suffix? Check - it converts extra_json to extra,
    # but nm_settings_json might stay as nm_settings_json unless there's special handling.
    if "nm_settings_json" in camp and not isinstance(nm_settings, list):
        raw = camp.get("nm_settings_json")
        if isinstance(raw, list):
            nm_settings = raw
        elif isinstance(raw, str):
            try:
                nm_settings = json.loads(raw)
            except json.JSONDecodeError:
                nm_settings = []
    nms = _normalize_nm_rows(nm_settings)
    nm_ids = [int(x["nm_id"]) for x in nms]

    campaign = {
        "source_id": source_id,
        "source_name": camp.get("source_name"),
        "advert_id": advert_id,
        "name": camp.get("name") or f"РК {advert_id}",
        "status": st_i,
        "status_label": status_label(st_i),
        "bid_type": camp.get("bid_type") or "",
        "payment_type": camp.get("payment_type") or "",
        "placements": camp.get("placements_json")
        if isinstance(camp.get("placements_json"), dict)
        else (camp.get("placements") if isinstance(camp.get("placements"), dict) else {}),
        "last_synced_at": camp.get("last_synced_at"),
        "autopilot_enabled": False,
        "spend": round(spend, 2),
        "sum_price": round(revenue, 2),
        "orders": orders,
        "views": views,
        "clicks": clicks,
        "drr_pct": calc_drr_pct(spend, revenue),
    }
    placement_orders, orders_by_day = _campaign_placement_orders(
        repo,
        user_id=user_id,
        source_id=source_id,
        advert_id=advert_id,
        date_from=date_from,
        date_to=date_to,
    )
    for day in daily:
        zone_orders = orders_by_day.get(str(day.get("date") or ""), {})
        day["orders_search"] = zone_orders.get("search")
        day["orders_recommendations"] = zone_orders.get("recommendations")
        day["orders_combined"] = zone_orders.get("combined")

    live_errors: list[str] = []
    budget: dict[str, Any] | None = None
    clusters: list[dict[str, Any]] = []
    minus: list[dict[str, Any]] = []
    cluster_bids: list[dict[str, Any]] = []

    if live:
        source = ads_sources.get_source(
            repo, user_id=user_id, source_id=source_id, include_secrets=True
        )
        if source is None or not source.get("is_active"):
            live_errors.append("Источник недоступен для live-запросов")
        else:
            api_key = str(source.get("api_key") or "").strip()
            if not api_key:
                live_errors.append("Нет API-ключа у источника")
            else:
                client = WbAdsClient(api_key, api_url=str(source.get("api_url") or "") or None)
                pairs = [(advert_id, nm_id) for nm_id in nm_ids] or [(advert_id, 0)]
                pairs = [(a, n) for a, n in pairs if n > 0]
                try:
                    budgets = client.get_budgets([advert_id])
                    if budgets:
                        b0 = budgets[0]
                        budget = {
                            "advert_id": _int(b0.get("advertId") or b0.get("advert_id") or advert_id),
                            "total": _num(b0.get("total")),
                            "currency": str(b0.get("currency") or "RUB"),
                        }
                except Exception as exc:  # noqa: BLE001
                    live_errors.append(f"Бюджет: {exc}")
                if pairs:
                    try:
                        cluster_bids = client.get_normquery_bids(pairs)
                    except Exception as exc:  # noqa: BLE001
                        live_errors.append(f"Ставки кластеров: {exc}")
                    try:
                        minus = client.get_minus_phrases(pairs)
                    except Exception as exc:  # noqa: BLE001
                        live_errors.append(f"Минус-фразы: {exc}")
                    # Prefer v0 aggregate; fall back to v1 for CPC campaigns.
                    try:
                        v0 = client.get_normquery_stats_v0(pairs, begin=date_from, end=date_to)
                        clusters = _aggregate_v0_cluster_stats(v0)
                    except Exception as exc:  # noqa: BLE001
                        live_errors.append(f"Кластеры v0: {exc}")
                        clusters = []
                    if not clusters:
                        try:
                            v1 = client.get_normquery_stats_v1(pairs, begin=date_from, end=date_to)
                            clusters = _aggregate_v1_cluster_stats(v1)
                        except Exception as exc:  # noqa: BLE001
                            live_errors.append(f"Кластеры v1: {exc}")

    return {
        "campaign": campaign,
        "nms": nms,
        "daily": daily,
        "placement_orders": placement_orders,
        "budget": budget,
        "clusters": clusters[:200],
        "cluster_bids": cluster_bids[:200],
        "minus_phrases": minus,
        "live": bool(live),
        "live_errors": live_errors,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "write_enabled": False,
    }


def build_campaigns_export_xlsx(
    repo: ReviewRepository,
    *,
    user_id: int,
    date_from: date,
    date_to: date,
    source_id: int | None = None,
) -> tuple[bytes, str]:
    """Excel export of campaign list for the period (from local cache)."""
    listing = list_campaigns_with_stats(
        repo,
        user_id=user_id,
        date_from=date_from,
        date_to=date_to,
        source_id=source_id,
    )
    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Для экспорта Excel нужен пакет openpyxl") from exc

    wb = Workbook()
    sheet = wb.active
    sheet.title = "Кампании"
    sheet.append(
        [
            "Источник",
            "ID РК",
            "Название",
            "Статус",
            "Тип ставки",
            "Оплата",
            "Расход",
            "Выручка рекламных заказов",
            "Заказы",
            "Показы",
            "Клики",
            "ДРР %",
            "Автопилот",
        ]
    )
    for item in listing.get("items") or []:
        sheet.append(
            [
                item.get("source_name") or "",
                item.get("advert_id"),
                item.get("name") or "",
                item.get("status_label") or "",
                item.get("bid_type") or "",
                item.get("payment_type") or "",
                item.get("spend") or 0,
                item.get("sum_price") or 0,
                item.get("orders") or 0,
                item.get("views") or 0,
                item.get("clicks") or 0,
                item.get("drr_pct") if item.get("drr_pct") is not None else "",
                "Выкл",
            ]
        )
    buf = io.BytesIO()
    wb.save(buf)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    name = f"ads-campaigns-{date_from.isoformat()}_{date_to.isoformat()}-{stamp}.xlsx"
    return buf.getvalue(), name


def default_period(today: date | None = None) -> tuple[date, date]:
    end = today or datetime.now(UTC).date()
    start = end - timedelta(days=6)
    return start, end


def _job_snapshot(job: dict[str, Any] | None) -> dict[str, Any]:
    if not job:
        return {
            "running": False,
            "done": False,
            "ok": False,
            "message": "",
            "error": "",
            "result": None,
        }
    return {
        "running": bool(job.get("running")),
        "done": bool(job.get("done")),
        "ok": bool(job.get("ok")),
        "message": str(job.get("message") or ""),
        "error": str(job.get("error") or ""),
        "result": job.get("result"),
        "date_from": job.get("date_from"),
        "date_to": job.get("date_to"),
        "source_id": job.get("source_id"),
    }


def get_sync_job(user_id: int) -> dict[str, Any]:
    with _SYNC_JOBS_GUARD:
        return _job_snapshot(_SYNC_JOBS.get(int(user_id)))


def _set_sync_job(user_id: int, **fields: Any) -> None:
    uid = int(user_id)
    with _SYNC_JOBS_GUARD:
        job = _SYNC_JOBS.get(uid)
        if job is None:
            job = {}
            _SYNC_JOBS[uid] = job
        job.update(fields)


def start_wb_sync_job(
    repo: ReviewRepository,
    *,
    user_id: int,
    date_from: date,
    date_to: date,
    source_id: int | None = None,
) -> bool:
    """Start WB ads sync in a background thread. Returns False if already running."""
    validate_period(date_from, date_to)
    uid = int(user_id)
    with _SYNC_JOBS_GUARD:
        current = _SYNC_JOBS.get(uid)
        if current and current.get("running"):
            return False
        _SYNC_JOBS[uid] = {
            "running": True,
            "done": False,
            "ok": False,
            "message": "Синхронизация запущена…",
            "error": "",
            "result": None,
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "source_id": source_id,
        }

    def _progress(message: str) -> None:
        _set_sync_job(uid, message=str(message or ""))

    def _run() -> None:
        try:
            result = sync_wb_sources(
                repo,
                user_id=uid,
                date_from=date_from,
                date_to=date_to,
                source_id=source_id,
                progress=_progress,
            )
            listing = list_campaigns_with_stats(
                repo,
                user_id=uid,
                date_from=date_from,
                date_to=date_to,
                source_id=source_id,
            )
            payload = {
                "ok": bool(result.get("ok")),
                "sync": result,
                "campaigns": listing,
                "write_enabled": False,
                "marketplace": "wb",
            }
            errors = result.get("errors") if isinstance(result.get("errors"), list) else []
            results = result.get("results") if isinstance(result.get("results"), list) else []
            if errors and not results:
                first = ""
                if errors and isinstance(errors[0], dict):
                    first = str(errors[0].get("error") or "")
                _set_sync_job(
                    uid,
                    running=False,
                    done=True,
                    ok=False,
                    error=first or "Синхронизация не удалась",
                    message=first or "Синхронизация не удалась",
                    result=payload,
                )
                return
            _set_sync_job(
                uid,
                running=False,
                done=True,
                ok=True,
                error="",
                message="Синхронизация завершена",
                result=payload,
            )
        except Exception as exc:  # noqa: BLE001
            _log.exception("WB ads background sync failed user=%s", uid)
            _set_sync_job(
                uid,
                running=False,
                done=True,
                ok=False,
                error=str(exc) or "Синхронизация не удалась",
                message=str(exc) or "Синхронизация не удалась",
                result=None,
            )

    threading.Thread(target=_run, name=f"ads-wb-sync-{uid}", daemon=True).start()
    return True
