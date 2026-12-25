"""P1 Реклама WB: read-only sync wiring + money-safe helpers."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from review_processor import ads_wb

ROOT = Path(__file__).resolve().parents[1]
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
WEB_PY = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")
ADS_WB = (ROOT / "review_processor" / "ads_wb.py").read_text(encoding="utf-8")
SCHEMA_SQL = (ROOT / "deploy" / "postgres" / "schema_v1.sql").read_text(encoding="utf-8")
REPO_PY = (ROOT / "review_processor" / "repository.py").read_text(encoding="utf-8")


def test_calc_drr_and_period_guards() -> None:
    assert ads_wb.calc_drr_pct(100, 1000) == 10.0
    assert ads_wb.calc_drr_pct(0, 1000) == 0.0
    assert ads_wb.calc_drr_pct(50, 0) is None
    assert ads_wb.calc_roas(951919.28, 12772902) == 13.42
    assert ads_wb.calc_roas(0, 1000) is None
    assert ads_wb.calc_ctr_pct(382, 10000) == 3.82
    assert ads_wb.calc_ctr_pct(10, 0) is None
    assert ads_wb.status_label(9) == "Активна"
    assert ads_wb.status_label(11) == "Пауза"

    ads_wb.validate_period(date(2025, 1, 1), date(2025, 1, 31))
    with pytest.raises(ValueError):
        ads_wb.validate_period(date(2025, 2, 1), date(2025, 1, 1))
    with pytest.raises(ValueError):
        ads_wb.validate_period(date(2025, 1, 1), date(2025, 2, 5))  # >31 days


def test_client_money_safe_methods() -> None:
    client = ads_wb.WbAdsClient("token-test", api_url="https://advert-api.wildberries.ru")
    with pytest.raises(RuntimeError, match="read-only"):
        client._request("POST", "/adv/v0/start")
    with pytest.raises(RuntimeError, match="read-only"):
        client._request("POST", "/adv/v1/budget/deposit")
    with pytest.raises(RuntimeError, match="read-only"):
        client._request("POST", "/adv/v0/normquery/set-minus")
    with pytest.raises(RuntimeError, match="read-only"):
        client._request("PATCH", "/adv/v0/bids")
    with pytest.raises(RuntimeError, match="read-only"):
        client._request("GET", "/adv/v0/pause", params={"id": 1})
    with pytest.raises(RuntimeError, match="read-only"):
        client._request("GET", "/adv/v0/start", params={"id": 1})
    with pytest.raises(RuntimeError, match="read-only"):
        client._request("PATCH", "/api/advert/v1/bids", body={"bids": []})
    with pytest.raises(RuntimeError, match="read-only"):
        client._request("POST", "/api/advert/v1/bids", body={"bids": []})
    # Whitelisted read POST is allowed past the method guard (network not called here
    # because we only assert forbidden paths). Deposit must stay out of whitelist.
    assert "/api/advert/v2/budget" in ads_wb.READ_ONLY_POST_PATHS
    assert "/adv/v1/budget/deposit" not in ads_wb.READ_ONLY_POST_PATHS
    assert "/adv/v0/normquery/get-bids" in ads_wb.READ_ONLY_POST_PATHS
    assert "/api/advert/v1/bids" in ads_wb.WRITE_PATCH_PATHS
    assert "/api/advert/v1/bids" not in ads_wb.WRITE_POST_PATHS
    assert "/adv/v0/pause" in ads_wb.WRITE_GET_PATHS
    assert "/adv/v0/start" not in ads_wb.WRITE_GET_PATHS
    writer = ads_wb.WbAdsClient("token-test", allow_write=True)
    # start still forbidden even with allow_write
    with pytest.raises(RuntimeError, match="read-only"):
        writer._request("GET", "/adv/v0/start", params={"id": 1})
    with pytest.raises(RuntimeError, match="read-only"):
        writer._request("POST", "/adv/v1/budget/deposit", body={})
    with pytest.raises(RuntimeError, match="read-only"):
        writer._request("POST", "/api/advert/v1/bids", body={"bids": []})


def test_extract_advert_ids() -> None:
    payload = {
        "adverts": [
            {
                "type": 9,
                "status": 9,
                "advert_list": [
                    {"advertId": 11, "changeTime": "2025-01-01T00:00:00+03:00"},
                    {"advertId": 22, "changeTime": "2025-01-02T00:00:00+03:00"},
                ],
            },
            {
                "type": 9,
                "status": 11,
                "advert_list": [
                    {"advertId": 11, "changeTime": "dup"},
                    {"advertId": 33},
                ],
            },
        ]
    }
    pairs = ads_wb._extract_advert_ids_from_count(payload)
    assert [a for a, _ in pairs] == [11, 22, 33]


def test_fullstats_v4_rejects_unexpected_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    client = ads_wb.WbAdsClient("token-test")
    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {})
    with pytest.raises(RuntimeError, match="неожиданный ответ"):
        client.get_fullstats_v4([7], begin=date(2026, 12, 1), end=date(2026, 12, 7))
    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {"rows": []})
    assert client.get_fullstats_v4([7], begin=date(2026, 12, 1), end=date(2026, 12, 7)) == []


def test_aggregate_v4_fullstats_splits_placements() -> None:
    days, zones = ads_wb.aggregate_v4_fullstats(
        [
            {
                "advertId": 7,
                "date": "2026-12-18",
                "placement": "search",
                "conversionType": "direct",
                "views": 100,
                "clicks": 10,
                "orders": 1,
                "sum": 50,
                "sumPrice": 500,
            },
            {
                "advertId": 7,
                "date": "2026-12-18",
                "placement": "recommendation",
                "conversionType": "direct",
                "views": 40,
                "clicks": 4,
                "orders": 2,
                "sum": 20,
                "sumPrice": 400,
            },
            {
                "advertId": 7,
                "date": "2026-12-18",
                "placement": "search",
                "conversionType": "associated",
                "views": 0,
                "clicks": 0,
                "orders": 1,
                "sum": 0,
                "sumPrice": 100,
            },
        ]
    )
    assert days[7][0]["sum"] == 70
    assert days[7][0]["sum_price"] == 1000
    assert zones[(7, "2026-12-18", "search")]["spend"] == 50
    assert zones[(7, "2026-12-18", "search")]["sum_price"] == 600
    assert zones[(7, "2026-12-18", "recommendations")]["spend"] == 20


def test_day_metrics_aggregate_apps() -> None:
    item = {
        "advertId": 1,
        "days": [
            {
                "date": "2025-09-07",
                "apps": [
                    {"views": 10, "clicks": 2, "orders": 0, "sum": 5.5, "sum_price": 0},
                    {"views": 5, "clicks": 1, "orders": 1, "sum": 2.0, "sum_price": 100},
                ],
            }
        ],
    }
    days = ads_wb._day_metrics_from_fullstats_item(item)
    assert len(days) == 1
    assert days[0]["views"] == 15
    assert days[0]["clicks"] == 3
    assert days[0]["orders"] == 1
    assert days[0]["sum"] == 7.5
    assert days[0]["sum_price"] == 100


def test_background_sync_job_reports_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    ads_wb._SYNC_JOBS.clear()

    def fake_sync(*_args, **kwargs):
        progress = kwargs.get("progress")
        if progress:
            progress("Статистика WB: пачка 1 из 1…")
        return {
            "ok": True,
            "results": [{"source_id": 1}],
            "errors": [],
            "date_from": "2026-12-13",
            "date_to": "2026-12-19",
        }

    monkeypatch.setattr(ads_wb, "sync_wb_sources", fake_sync)
    monkeypatch.setattr(
        ads_wb,
        "list_campaigns_with_stats",
        lambda *_a, **_k: {"items": [{"advert_id": 1}], "count": 1},
    )
    started = ads_wb.start_wb_sync_job(
        object(),
        user_id=42,
        date_from=date(2026, 12, 13),
        date_to=date(2026, 12, 19),
    )
    assert started is True
    for _ in range(50):
        status = ads_wb.get_sync_job(42)
        if status["done"]:
            break
        import time

        time.sleep(0.02)
    status = ads_wb.get_sync_job(42)
    assert status["done"] is True
    assert status["ok"] is True
    assert status["running"] is False
    assert status["result"]["campaigns"]["count"] == 1


def test_p1_wiring_money_safe() -> None:
    assert "from . import ads_wb as ads_wb_mod" in WEB_PY
    assert '@app.post("/api/ads/sync")' in WEB_PY
    assert "class AdsSyncRequest" in WEB_PY
    assert "write_enabled\": False" in WEB_PY or '"write_enabled": False' in WEB_PY
    assert "forbids" in ADS_WB or "read-only" in ADS_WB
    assert "CREATE TABLE IF NOT EXISTS ads_campaigns" in ADS_WB
    assert "CREATE TABLE IF NOT EXISTS ads_stats_daily" in ADS_WB
    assert "CREATE TABLE IF NOT EXISTS ads_campaigns" in SCHEMA_SQL
    assert "CREATE TABLE IF NOT EXISTS ads_stats_daily" in SCHEMA_SQL
    # Still out of shared migrate.
    assert "from .ads_wb import" not in REPO_PY
    assert "from .ads_sources import ensure_ads_tables" not in REPO_PY

    assert "syncAdsCampaigns" in APP_JS
    assert "loadAdsCampaignsFromCache" in APP_JS
    assert "/api/ads/sync" in APP_JS
    assert '@app.get("/api/ads/sync/status")' in WEB_PY
    assert "def start_wb_sync_job(" in ADS_WB
    assert "/api/ads/sync/status" in APP_JS
    assert "async function _adsWaitSyncJob" in APP_JS
    assert "Не удалось запустить синхронизацию" in APP_JS
    assert 'id="adsCampaignsSourceFilter"' in APP_HTML
    assert "Обновить из WB" in APP_HTML
    assert "autopilot_enabled" in ADS_WB
    assert "False,  # P1: never on" in ADS_WB or "autopilot_enabled\": False" in ADS_WB


def test_v3_advert_payload_keeps_manual_and_unified_bids() -> None:
    unified = ads_wb.normalize_advert_payload(
        {
            "advertId": 11,
            "status": 9,
            "settings": {
                "name": "Единая",
                "paymentType": "cpm",
                "placements": ["combined"],
            },
            "nms": [
                {
                    "nmId": 100,
                    "subject": {"id": 1, "name": "Товар"},
                    "bids": [{"type": "combined", "value": 65000}],
                }
            ],
            "timestamps": {"ended": "2026-12-01T00:00:00+03:00"},
        }
    )
    assert unified["id"] == 11
    assert unified["bid_type"] == "unified"
    assert unified["settings"]["payment_type"] == "cpm"
    assert unified["settings"]["placements"]["combined"] is True
    assert unified["nm_settings"][0]["bids_kopecks"]["search"] == 65000
    assert unified["timestamps"]["deleted"] == "2026-12-01T00:00:00+03:00"

    manual = ads_wb.normalize_advert_payload(
        {
            "advertId": 22,
            "settings": {
                "name": "Ручная",
                "paymentType": "cpc",
                "placements": ["search", "recommendations"],
            },
            "nms": [
                {
                    "nmId": 200,
                    "bids": [
                        {"type": "search", "value": 1200},
                        {"type": "recommendations", "value": 800},
                    ],
                }
            ],
        }
    )
    assert manual["bid_type"] == "manual"
    assert manual["settings"]["placements"] == {
        "search": True,
        "recommendations": True,
        "combined": False,
    }
    assert manual["nm_settings"][0]["bids_kopecks"] == {
        "search": 1200,
        "recommendations": 800,
    }


def test_get_adverts_uses_v3_and_set_bids_uses_patch(monkeypatch: pytest.MonkeyPatch) -> None:
    client = ads_wb.WbAdsClient("token-test", allow_write=True)
    calls: list[tuple[str, str, dict[str, object]]] = []

    def fake_request(method: str, path: str, **kwargs: object) -> object:
        calls.append((method, path, kwargs))
        if path == "/api/advert/v3/adverts":
            return {
                "adverts": [
                    {
                        "advertId": 7,
                        "settings": {"name": "РК", "paymentType": "cpm", "placements": ["search"]},
                        "nms": [{"nmId": 3, "bids": [{"type": "search", "value": 1500}]}],
                    }
                ]
            }
        return {"bids": []}

    monkeypatch.setattr(client, "_request", fake_request)
    rows = client.get_adverts([7])
    assert rows[0]["bid_type"] == "manual"
    assert rows[0]["nm_settings"][0]["nm_id"] == 3
    client.set_nm_bids(7, [{"nm_id": 3, "bid_kopecks": 1600, "placement": "search"}])
    assert calls[0][0] == "GET"
    assert calls[0][1] == "/api/advert/v3/adverts"
    assert calls[0][2]["params"] == {"advertIds": "7"}
    assert calls[1][0] == "PATCH"
    assert calls[1][1] == "/api/advert/v1/bids"


def _jwt(payload: dict) -> str:
    import base64
    import json

    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"aaa.{body}.sig"


def test_token_rules_block_wrong_or_readonly_promotion_key() -> None:
    expired = ads_wb.WbAdsClient(_jwt({"exp": 1, "s": 1 << 6}))
    with pytest.raises(RuntimeError, match="просрочен"):
        expired.get_campaign_count()

    no_promo = ads_wb.WbAdsClient(_jwt({"s": 1 << 1}))
    with pytest.raises(RuntimeError, match="Продвижение"):
        no_promo.get_campaign_count()

    readonly = ads_wb.WbAdsClient(_jwt({"s": (1 << 6) | (1 << 30)}), allow_write=True)
    with pytest.raises(RuntimeError, match="только на чтение"):
        readonly.set_nm_bids(1, [{"nm_id": 2, "bid_kopecks": 100, "placement": "search"}])


def test_rate_limit_waits_documented_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    from urllib.error import HTTPError

    ads_wb._RATE_NEXT_AT.clear()
    sleeps: list[float] = []
    monkeypatch.setattr(ads_wb.time, "sleep", lambda sec: sleeps.append(sec))
    calls = {"n": 0}

    class _Resp:
        def read(self) -> bytes:
            return b'{"adverts":[]}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=0):
        calls["n"] += 1
        if calls["n"] == 1:
            raise HTTPError(
                req.full_url,
                429,
                "Too Many Requests",
                {"X-Ratelimit-Retry": "2"},
                None,
            )
        return _Resp()

    monkeypatch.setattr(ads_wb, "urlopen", fake_urlopen)
    client = ads_wb.WbAdsClient("token-rate")
    assert client.get_campaign_count() == {"adverts": []}
    assert calls["n"] == 2
    assert 2.0 in sleeps
    assert all(item <= 2.0 for item in sleeps)


def test_min_bids_map_recommendation_placement(monkeypatch: pytest.MonkeyPatch) -> None:
    client = ads_wb.WbAdsClient("token-test")
    seen: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs: object) -> object:
        seen["method"] = method
        seen["path"] = path
        seen["body"] = kwargs.get("body")
        return {
            "bids": [
                {
                    "nm_id": 9,
                    "bids": [{"type": "recommendation", "value": 250}],
                }
            ]
        }

    monkeypatch.setattr(client, "_request", fake_request)
    mins = client.get_min_bids(
        advert_id=5,
        nm_ids=[9],
        payment_type="cpm",
        placements=["recommendations"],
    )
    assert seen["method"] == "POST"
    assert seen["path"] == "/api/advert/v1/bids/min"
    assert seen["body"]["placement_types"] == ["recommendation"]
    assert mins == {9: {"recommendations": 250}}
