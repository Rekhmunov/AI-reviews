"""Поставки → ЭДО, маркировка → Работа с ЧЗ заказами.

КИЗ, отсканированные в ВБ ФБС и Озон ФБС. Статусы и вывод/ввод — те же
операции дистанционной продажи, что в маркировке ГТД.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .chz_true_api import (
    ChzTrueApiClient,
    ChzTrueApiError,
    build_lk_receipt_document,
    build_lp_return_document,
)
from .repository import ReviewRepository
from . import ozon_fbs_supplies
from . import supply_gtd as gtd_mod
from . import supply_gtd_chz as gtd_chz
from . import wb_fbs
from . import wb_kiz_circulation as kiz_circ

_log = logging.getLogger(__name__)
MSK = ZoneInfo("Europe/Moscow")
CIS_CHUNK = 100
DOC_LIMIT = 100

KIND_IN = gtd_chz.KIND_IN
KIND_OUT = gtd_chz.KIND_OUT
KIND_TRANSFERRED = gtd_chz.KIND_TRANSFERRED
KIND_EMPTY = gtd_chz.KIND_EMPTY
KIND_ERROR = gtd_chz.KIND_ERROR


def _moscow_today() -> date:
    return datetime.now(MSK).date()


def parse_day(raw: object, *, default: date) -> date:
    text = str(raw or "").strip()
    if not text:
        return default
    return date.fromisoformat(text)


def _day_bounds(date_from: date, date_to: date) -> tuple[datetime, datetime]:
    if date_from > date_to:
        raise ValueError("Дата «с» не может быть позже даты «по»")
    start = datetime.combine(date_from, time.min, tzinfo=MSK)
    end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=MSK)
    return start, end


def _iso(value: object) -> str:
    if isinstance(value, datetime):
        stamp = value if value.tzinfo else value.replace(tzinfo=MSK)
        return stamp.isoformat()
    return str(value or "")


def _state_stamp(state: dict[str, Any]) -> datetime:
    raw = state.get("cis_checked_at") or state.get("updated_at")
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=MSK)
    text = str(raw or "").strip()
    if not text:
        return datetime.min.replace(tzinfo=MSK)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=MSK)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=MSK)


def _newer_state(left: dict[str, Any] | None, right: dict[str, Any] | None) -> dict[str, Any]:
    if not left:
        return right or {}
    if not right:
        return left
    return left if _state_stamp(left) >= _state_stamp(right) else right


def ensure_tables(repo: ReviewRepository) -> None:
    gtd_chz.ensure_supply_gtd_chz_tables(repo)
    wb_fbs.ensure_wb_fbs_tables(repo)
    ozon_fbs_supplies.ensure_ozon_fbs_supply_schema(repo)
    with repo._connect() as conn:
        conn.execute(
            repo._sql(
                """
                CREATE TABLE IF NOT EXISTS supply_order_chz_state (
                    user_id BIGINT NOT NULL,
                    kiz_short TEXT NOT NULL,
                    cis_status TEXT NOT NULL DEFAULT '',
                    cis_status_kind TEXT NOT NULL DEFAULT '',
                    cis_status_label TEXT NOT NULL DEFAULT '',
                    cis_owner_inn TEXT NOT NULL DEFAULT '',
                    cis_owner_name TEXT NOT NULL DEFAULT '',
                    cis_status_error TEXT NOT NULL DEFAULT '',
                    cis_checked_at TIMESTAMPTZ,
                    last_op TEXT NOT NULL DEFAULT '',
                    last_doc_id TEXT NOT NULL DEFAULT '',
                    last_doc_type TEXT NOT NULL DEFAULT '',
                    last_op_status TEXT NOT NULL DEFAULT '',
                    last_op_error TEXT NOT NULL DEFAULT '',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (user_id, kiz_short)
                )
                """
            )
        )


def _codes_from_json(raw: object) -> list[str]:
    try:
        parsed = json.loads(str(raw or "[]"))
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in parsed:
        short = gtd_mod.kiz_short_from_raw(item)
        if short and short not in seen:
            seen.add(short)
            out.append(short)
    return out


def _source_names(repo: ReviewRepository, *, user_id: int) -> dict[int, str]:
    names: dict[int, str] = {}
    try:
        rows = repo.list_supply_sources(user_id=user_id) or []
    except Exception:
        rows = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            sid = int(row.get("id") or 0)
        except (TypeError, ValueError):
            sid = 0
        if sid > 0:
            names[sid] = str(row.get("name") or "").strip() or f"Кабинет {sid}"
    return names


def _gtd_states(repo: ReviewRepository, *, user_id: int, codes: list[str]) -> dict[str, dict[str, Any]]:
    if not codes:
        return {}
    out: dict[str, dict[str, Any]] = {}
    with repo._connect() as conn:
        for start in range(0, len(codes), 400):
            part = codes[start : start + 400]
            placeholders = ", ".join("?" for _ in part)
            rows = conn.execute(
                repo._sql(
                    f"""
                    SELECT * FROM supply_gtd_chz_kiz_state
                    WHERE user_id = ? AND kiz_short IN ({placeholders})
                    """
                ),
                (user_id, *part),
            ).fetchall()
            for row in rows:
                d = repo._row_to_dict(row)
                code = str(d.get("kiz_short") or "")
                out[code] = _newer_state(out.get(code), d)
    return out


def _gtd_by_kiz(repo: ReviewRepository, *, user_id: int, codes: list[str]) -> dict[str, str]:
    if not codes:
        return {}
    found: dict[str, str] = {}
    with repo._connect() as conn:
        for start in range(0, len(codes), 400):
            part = codes[start : start + 400]
            placeholders = ", ".join("?" for _ in part)
            rows = conn.execute(
                repo._sql(
                    f"""
                    SELECT kiz_short, gtd_number
                    FROM supply_gtd_kiz
                    WHERE user_id = ? AND kiz_short IN ({placeholders})
                    """
                ),
                (user_id, *part),
            ).fetchall()
            for row in rows:
                d = repo._row_to_dict(row)
                found[str(d.get("kiz_short") or "")] = str(d.get("gtd_number") or "")
    return found


def _states(repo: ReviewRepository, *, user_id: int, codes: list[str]) -> dict[str, dict[str, Any]]:
    if not codes:
        return {}
    out: dict[str, dict[str, Any]] = {}
    with repo._connect() as conn:
        for start in range(0, len(codes), 400):
            part = codes[start : start + 400]
            placeholders = ", ".join("?" for _ in part)
            rows = conn.execute(
                repo._sql(
                    f"""
                    SELECT * FROM supply_order_chz_state
                    WHERE user_id = ? AND kiz_short IN ({placeholders})
                    """
                ),
                (user_id, *part),
            ).fetchall()
            for row in rows:
                d = repo._row_to_dict(row)
                out[str(d.get("kiz_short") or "")] = d
    return out


def list_order_kiz(
    repo: ReviewRepository,
    *,
    user_id: int,
    date_from: str = "",
    date_to: str = "",
    marketplace: str = "",
    status_kind: str = "",
    query: str = "",
    owner_inn: str = "",
) -> dict[str, Any]:
    ensure_tables(repo)
    today = _moscow_today()
    start_day = parse_day(date_from, default=today)
    end_day = parse_day(date_to, default=today)
    start, end = _day_bounds(start_day, end_day)
    market = str(marketplace or "").strip().lower()
    names = _source_names(repo, user_id=user_id)
    name_by_gtin = gtd_chz._load_product_name_by_gtin(repo, user_id=user_id)
    rows_out: list[dict[str, Any]] = []

    with repo._connect() as conn:
        if market in ("", "wb"):
            wb_rows = conn.execute(
                repo._sql(
                    """
                    SELECT source_id, order_id, supply_id, article, wb_status,
                           supplier_status, kiz_codes_json, kiz_saved_at
                    FROM wb_fbs_orders
                    WHERE user_id = ? AND kiz_saved_at >= ? AND kiz_saved_at < ?
                      AND kiz_codes_json IS NOT NULL AND kiz_codes_json <> '[]'
                    """
                ),
                (user_id, start, end),
            ).fetchall()
            for row in wb_rows:
                d = repo._row_to_dict(row)
                for code in _codes_from_json(d.get("kiz_codes_json")):
                    rows_out.append(
                        {
                            "marketplace": "wb",
                            "marketplace_label": "ВБ ФБС",
                            "source_id": int(d.get("source_id") or 0),
                            "order_ref": str(d.get("order_id") or ""),
                            "supply_ref": str(d.get("supply_id") or ""),
                            "order_status": str(d.get("wb_status") or d.get("supplier_status") or ""),
                            "article": str(d.get("article") or ""),
                            "kiz_short": code,
                            "scanned_at": _iso(d.get("kiz_saved_at")),
                        }
                    )
        if market in ("", "ozon"):
            oz_rows = conn.execute(
                repo._sql(
                    """
                    SELECT source_id, posting_number, order_number, status, product_name,
                           offer_id, supply_id, marking_codes_json, marking_saved_at
                    FROM ozon_fbs_postings
                    WHERE user_id = ? AND marking_saved_at >= ? AND marking_saved_at < ?
                      AND marking_codes_json IS NOT NULL AND marking_codes_json <> '[]'
                    """
                ),
                (user_id, start, end),
            ).fetchall()
            for row in oz_rows:
                d = repo._row_to_dict(row)
                for code in _codes_from_json(d.get("marking_codes_json")):
                    rows_out.append(
                        {
                            "marketplace": "ozon",
                            "marketplace_label": "Озон ФБС",
                            "source_id": int(d.get("source_id") or 0),
                            "order_ref": str(d.get("posting_number") or d.get("order_number") or ""),
                            "supply_ref": str(d.get("supply_id") or ""),
                            "order_status": str(d.get("status") or ""),
                            "article": str(d.get("offer_id") or ""),
                            "product_name_src": str(d.get("product_name") or ""),
                            "kiz_short": code,
                            "scanned_at": _iso(d.get("marking_saved_at")),
                        }
                    )

    codes = [str(item["kiz_short"]) for item in rows_out]
    states = _states(repo, user_id=user_id, codes=codes)
    gtd_states = _gtd_states(repo, user_id=user_id, codes=codes)
    gtd_map = _gtd_by_kiz(repo, user_id=user_id, codes=codes)
    kind_filter = str(status_kind or "").strip()
    needle = str(query or "").strip().lower()
    items: list[dict[str, Any]] = []
    for item in rows_out:
        code = str(item["kiz_short"])
        gtin = code[2:16] if len(code) >= 16 else ""
        state = _newer_state(states.get(code), gtd_states.get(code))
        kind = str(state.get("cis_status_kind") or "").strip() or KIND_EMPTY
        product_name = gtd_chz._resolve_product_name(name_by_gtin, gtin=gtin, kiz_short=code)
        if not product_name:
            product_name = str(item.get("product_name_src") or item.get("article") or "")
        row = {
            **item,
            "source_name": names.get(int(item["source_id"]), f"Кабинет {item['source_id']}"),
            "gtin": gtin,
            "product_name": product_name,
            "gtd_number": gtd_map.get(code, ""),
            "cis_status_kind": kind,
            "cis_status_label": str(state.get("cis_status_label") or "") or (
                "Не проверен" if kind == KIND_EMPTY else ""
            ),
            "cis_owner_name": str(state.get("cis_owner_name") or ""),
            "cis_owner_inn": str(state.get("cis_owner_inn") or ""),
            "last_doc_id": str(state.get("last_doc_id") or ""),
            "cis_status_error": str(state.get("cis_status_error") or state.get("last_op_error") or ""),
            "row_key": f"{item['marketplace']}:{item['source_id']}:{item['order_ref']}:{code}",
        }
        if kind_filter and kind != kind_filter:
            continue
        owner_digits = "".join(ch for ch in str(owner_inn or "") if ch.isdigit())
        if owner_digits:
            row_owner = "".join(
                ch for ch in str(row.get("cis_owner_inn") or "") if ch.isdigit()
            )
            if row_owner != owner_digits:
                continue
        if needle:
            blob = " ".join(
                str(row.get(key) or "")
                for key in (
                    "kiz_short",
                    "gtin",
                    "product_name",
                    "order_ref",
                    "supply_ref",
                    "gtd_number",
                    "source_name",
                )
            ).lower()
            if needle not in blob:
                continue
        items.append(row)
    items.sort(key=lambda row: str(row.get("scanned_at") or ""), reverse=True)
    return {
        "ok": True,
        "date_from": start_day.isoformat(),
        "date_to": end_day.isoformat(),
        "total": len(items),
        "items": items[:20000],
    }


def _upsert_state(
    repo: ReviewRepository,
    *,
    user_id: int,
    kiz_short: str,
    **fields: Any,
) -> None:
    current = _newer_state(
        _states(repo, user_id=user_id, codes=[kiz_short]).get(kiz_short),
        _gtd_states(repo, user_id=user_id, codes=[kiz_short]).get(kiz_short),
    )
    merged = {**current, **fields, "kiz_short": kiz_short}
    with repo._connect() as conn:
        conn.execute(
            repo._sql(
                """
                INSERT INTO supply_order_chz_state (
                    user_id, kiz_short, cis_status, cis_status_kind, cis_status_label,
                    cis_owner_inn, cis_owner_name, cis_status_error, cis_checked_at,
                    last_op, last_doc_id, last_doc_type, last_op_status, last_op_error, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NOW())
                ON CONFLICT (user_id, kiz_short) DO UPDATE SET
                    cis_status = EXCLUDED.cis_status,
                    cis_status_kind = EXCLUDED.cis_status_kind,
                    cis_status_label = EXCLUDED.cis_status_label,
                    cis_owner_inn = EXCLUDED.cis_owner_inn,
                    cis_owner_name = EXCLUDED.cis_owner_name,
                    cis_status_error = EXCLUDED.cis_status_error,
                    cis_checked_at = EXCLUDED.cis_checked_at,
                    last_op = EXCLUDED.last_op,
                    last_doc_id = EXCLUDED.last_doc_id,
                    last_doc_type = EXCLUDED.last_doc_type,
                    last_op_status = EXCLUDED.last_op_status,
                    last_op_error = EXCLUDED.last_op_error,
                    updated_at = NOW()
                """
            ),
            (
                user_id,
                kiz_short,
                str(merged.get("cis_status") or ""),
                str(merged.get("cis_status_kind") or ""),
                str(merged.get("cis_status_label") or ""),
                str(merged.get("cis_owner_inn") or ""),
                str(merged.get("cis_owner_name") or ""),
                str(merged.get("cis_status_error") or ""),
                merged.get("cis_checked_at"),
                str(merged.get("last_op") or ""),
                str(merged.get("last_doc_id") or ""),
                str(merged.get("last_doc_type") or ""),
                str(merged.get("last_op_status") or ""),
                str(merged.get("last_op_error") or ""),
            ),
        )
        # Тот же статус должен быть виден в «Работа с ЧЗ» у ГТД, если код есть в документе.
        conn.execute(
            repo._sql(
                """
                INSERT INTO supply_gtd_chz_kiz_state (
                    user_id, gtd_id, kiz_short, cis_status, cis_status_kind,
                    cis_status_label, cis_owner_inn, cis_owner_name, cis_status_error,
                    cis_checked_at, last_op, last_doc_id, last_doc_type,
                    last_op_status, last_op_error, updated_at
                )
                SELECT ?, k.gtd_id, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NOW()
                FROM supply_gtd_kiz k
                WHERE k.user_id = ? AND k.kiz_short = ?
                ON CONFLICT (user_id, gtd_id, kiz_short) DO UPDATE SET
                    cis_status = EXCLUDED.cis_status,
                    cis_status_kind = EXCLUDED.cis_status_kind,
                    cis_status_label = EXCLUDED.cis_status_label,
                    cis_owner_inn = EXCLUDED.cis_owner_inn,
                    cis_owner_name = EXCLUDED.cis_owner_name,
                    cis_status_error = EXCLUDED.cis_status_error,
                    cis_checked_at = COALESCE(EXCLUDED.cis_checked_at, supply_gtd_chz_kiz_state.cis_checked_at),
                    last_op = CASE WHEN EXCLUDED.last_op <> '' THEN EXCLUDED.last_op ELSE supply_gtd_chz_kiz_state.last_op END,
                    last_doc_id = CASE WHEN EXCLUDED.last_doc_id <> '' THEN EXCLUDED.last_doc_id ELSE supply_gtd_chz_kiz_state.last_doc_id END,
                    last_doc_type = CASE WHEN EXCLUDED.last_doc_type <> '' THEN EXCLUDED.last_doc_type ELSE supply_gtd_chz_kiz_state.last_doc_type END,
                    last_op_status = CASE WHEN EXCLUDED.last_op_status <> '' THEN EXCLUDED.last_op_status ELSE supply_gtd_chz_kiz_state.last_op_status END,
                    last_op_error = CASE WHEN EXCLUDED.last_op_error <> '' THEN EXCLUDED.last_op_error ELSE supply_gtd_chz_kiz_state.last_op_error END,
                    updated_at = NOW()
                """
            ),
            (
                user_id,
                kiz_short,
                str(merged.get("cis_status") or ""),
                str(merged.get("cis_status_kind") or ""),
                str(merged.get("cis_status_label") or ""),
                str(merged.get("cis_owner_inn") or ""),
                str(merged.get("cis_owner_name") or ""),
                str(merged.get("cis_status_error") or ""),
                merged.get("cis_checked_at"),
                str(merged.get("last_op") or ""),
                str(merged.get("last_doc_id") or ""),
                str(merged.get("last_doc_type") or ""),
                str(merged.get("last_op_status") or ""),
                str(merged.get("last_op_error") or ""),
                user_id,
                kiz_short,
            ),
        )


def refresh_statuses(
    repo: ReviewRepository,
    *,
    user_id: int,
    token: str,
    kiz_shorts: list[str],
    source_id: int = 0,
) -> dict[str, Any]:
    ensure_tables(repo)
    settings = gtd_chz._chz_settings_ready(repo, user_id=user_id, source_id=source_id)
    token_s = str(token or "").strip()
    if not token_s:
        raise ValueError("Нужен токен ЧЗ (подпишите УКЭП)")
    codes = []
    seen: set[str] = set()
    for raw in kiz_shorts:
        short = gtd_mod.kiz_short_from_raw(raw) or str(raw or "").strip()
        if short and short not in seen:
            seen.add(short)
            codes.append(short)
    if not codes:
        raise ValueError("Выберите КИЗ")
    client = kiz_circ.chz_client_from_settings(settings)
    client.set_token(token_s)
    pg = str(settings.get("product_group") or "").strip()
    inn = str(settings.get("participant_inn") or "").strip()
    updated = 0
    errors = 0
    log: list[str] = []
    for start in range(0, len(codes), CIS_CHUNK):
        part = codes[start : start + CIS_CHUNK]
        try:
            payload = client.cises_info(part, product_group=pg)
            parsed_rows = [
                kiz_circ.parse_cises_info_item(item if isinstance(item, dict) else None)
                for item in payload
            ]
            missing_all = parsed_rows and all(
                "не найден" in str(row.get("error") or "").lower()
                or str(row.get("error_code") or "") == "404"
                for row in parsed_rows
            )
            if pg and missing_all and len(parsed_rows) == len(part):
                log.append(f"pg={pg}: все «не найден» — повтор без pg")
                payload = client.cises_info(part, product_group="")
                parsed_rows = [
                    kiz_circ.parse_cises_info_item(item if isinstance(item, dict) else None)
                    for item in payload
                ]
        except ChzTrueApiError as exc:
            errors += len(part)
            log.append(f"Ошибка API: {exc}")
            for code in part:
                label, kind = gtd_chz._display_kind(
                    status="", owner_inn="", participant_inn=inn, error=str(exc)[:500]
                )
                _upsert_state(
                    repo,
                    user_id=user_id,
                    kiz_short=code,
                    cis_status_kind=kind,
                    cis_status_label=label,
                    cis_status_error=str(exc)[:500],
                    cis_checked_at=datetime.now(MSK),
                )
            continue
        by_cis: dict[str, dict[str, Any]] = {}
        for idx, parsed in enumerate(parsed_rows):
            keys = {part[idx] if idx < len(part) else "", str(parsed.get("cis") or "").strip()}
            for key in list(keys):
                if key:
                    keys.add(key.split("\x1d", 1)[0])
            for key in keys:
                if key and key not in by_cis:
                    by_cis[key] = parsed
        for code in part:
            hit = by_cis.get(code)
            if not hit:
                for key, parsed in by_cis.items():
                    if key.startswith(code) or code.startswith(key):
                        hit = parsed
                        break
            if not hit:
                errors += 1
                _upsert_state(
                    repo,
                    user_id=user_id,
                    kiz_short=code,
                    cis_status_kind=KIND_ERROR,
                    cis_status_label="Ошибка",
                    cis_status_error="КИ не найден",
                    cis_checked_at=datetime.now(MSK),
                )
                continue
            status = str(hit.get("status") or "")
            owner = str(hit.get("owner_inn") or "")
            err = str(hit.get("error") or "")
            label, kind = gtd_chz._display_kind(
                status=status, owner_inn=owner, participant_inn=inn, error=err
            )
            _upsert_state(
                repo,
                user_id=user_id,
                kiz_short=code,
                cis_status=status,
                cis_status_kind=kind,
                cis_status_label=label,
                cis_owner_inn=owner,
                cis_owner_name=str(hit.get("owner_name") or ""),
                cis_status_error=err,
                cis_checked_at=datetime.now(MSK),
            )
            updated += 1
    return {
        "ok": True,
        "updated": updated,
        "errors": errors,
        "requested": len(codes),
        "log_text": "\n".join(log),
    }


def prepare_documents(
    repo: ReviewRepository,
    *,
    user_id: int,
    op: str,
    kiz_shorts: list[str],
    source_id: int = 0,
) -> dict[str, Any]:
    ensure_tables(repo)
    settings = gtd_chz._chz_settings_ready(repo, user_id=user_id, source_id=source_id)
    op_s = str(op or "").strip().lower()
    if op_s not in {"withdraw", "return"}:
        raise ValueError("op: withdraw или return")
    codes = []
    seen: set[str] = set()
    for raw in kiz_shorts:
        short = gtd_mod.kiz_short_from_raw(raw) or str(raw or "").strip()
        if short and short not in seen:
            seen.add(short)
            codes.append(short)
    if not codes:
        raise ValueError("Выберите КИЗ")
    order_states = _states(repo, user_id=user_id, codes=codes)
    gtd_states = _gtd_states(repo, user_id=user_id, codes=codes)
    states = {
        code: _newer_state(order_states.get(code), gtd_states.get(code))
        for code in codes
    }
    eligible: list[str] = []
    skipped: list[dict[str, str]] = []
    for code in codes:
        state = states.get(code) or {}
        kind = str(state.get("cis_status_kind") or "").strip() or KIND_EMPTY
        if str(state.get("last_op_status") or "") == "submitted" and str(state.get("last_op") or "") == op_s:
            skipped.append({"kiz_short": code, "reason": "Уже отправлено в ЧЗ — сначала выгрузите статусы"})
            continue
        if op_s == "withdraw":
            if kind != KIND_IN:
                skipped.append({"kiz_short": code, "reason": "Вывод доступен только для статуса «В обороте»"})
                continue
        else:
            if kind == KIND_TRANSFERRED:
                skipped.append({"kiz_short": code, "reason": "Код передан другому ИНН — ввод недоступен"})
                continue
            if kind != KIND_OUT:
                skipped.append({"kiz_short": code, "reason": "Ввод доступен для статуса «Выведен»"})
                continue
        eligible.append(code)
    if not eligible:
        raise ValueError("Нет подходящих КИЗ для операции. Сначала выгрузите статусы из ЧЗ.")

    inn = str(settings.get("participant_inn") or "").strip()
    pg = str(settings.get("product_group") or "").strip()
    kpp = str(settings.get("kpp") or "").strip()
    fias_id = str(settings.get("fias_id") or "").strip()
    if not kpp or not fias_id:
        place = kiz_circ.resolve_chz_place_details(repo, user_id=user_id, participant_inn=inn)
        kpp = kpp or str(place.get("kpp") or "").strip()
        fias_id = fias_id or str(place.get("fias_id") or "").strip()
    if len("".join(ch for ch in inn if ch.isdigit())) == 12:
        kpp = ""
    if op_s == "withdraw" and (not fias_id or (len("".join(ch for ch in inn if ch.isdigit())) == 10 and not kpp)):
        raise ValueError("Для вывода DISTANCE укажите КПП (ООО) и ФИАС МОД в Настройки → ЧЗ")

    doc_date = _moscow_today().isoformat()
    documents: list[dict[str, Any]] = []
    for part_idx, start in enumerate(range(0, len(eligible), DOC_LIMIT), start=1):
        part = eligible[start : start + DOC_LIMIT]
        if op_s == "withdraw":
            body = build_lk_receipt_document(
                inn=inn,
                action="DISTANCE",
                document_number=f"FBS-{doc_date.replace('-', '')}-{part_idx}",
                document_date=doc_date,
                primary_document_type="OTHER",
                primary_document_custom_name="Заказы FBS",
                products=[{"cis": code, "product_cost": 0} for code in part],
                kpp=kpp,
                fias_id=fias_id,
            )
            documents.append(
                {
                    "doc_type": "LK_RECEIPT",
                    "product_group": pg,
                    "title": f"Вывод · заказы · часть {part_idx}",
                    "kiz_shorts": part,
                    "sign_payload_b64": gtd_chz._b64_json(body),
                }
            )
        else:
            body = build_lp_return_document(
                inn=inn,
                return_type="REMOTE_SALE_RETURN",
                products=[{"ki": code} for code in part],
                paid=False,
            )
            documents.append(
                {
                    "doc_type": "LP_RETURN",
                    "product_group": pg,
                    "title": f"Ввод · заказы · часть {part_idx}",
                    "kiz_shorts": part,
                    "sign_payload_b64": gtd_chz._b64_json(body),
                }
            )
    return {
        "ok": True,
        "op": op_s,
        "documents": documents,
        "eligible": len(eligible),
        "skipped": skipped,
        "settings": {
            "cert_thumbprint": str(settings.get("cert_thumbprint") or ""),
            "participant_inn": inn,
            "product_group": pg,
        },
    }


def submit_documents(
    repo: ReviewRepository,
    *,
    user_id: int,
    token: str,
    op: str,
    documents: list[dict[str, Any]],
    source_id: int = 0,
) -> dict[str, Any]:
    ensure_tables(repo)
    settings = gtd_chz._chz_settings_ready(repo, user_id=user_id, source_id=source_id)
    op_s = str(op or "").strip().lower()
    if op_s not in {"withdraw", "return"}:
        raise ValueError("op: withdraw или return")
    token_s = str(token or "").strip()
    if not token_s:
        raise ValueError("Нужен токен ЧЗ (подпишите УКЭП)")
    client: ChzTrueApiClient = kiz_circ.chz_client_from_settings(settings)
    client.set_token(token_s)
    pg_default = str(settings.get("product_group") or "").strip()
    submitted = failed = 0
    log: list[str] = []
    for doc in documents or []:
        if not isinstance(doc, dict):
            continue
        title = str(doc.get("title") or doc.get("doc_type") or "")
        codes = [str(x).strip() for x in (doc.get("kiz_shorts") or []) if str(x or "").strip()]
        sig = str(doc.get("signature_base64") or "").strip()
        payload = str(doc.get("product_document_b64") or doc.get("sign_payload_b64") or "").strip()
        doc_type = str(doc.get("doc_type") or "").strip()
        pg = str(doc.get("product_group") or pg_default).strip()
        if not doc_type or not sig or not payload:
            failed += 1
            log.append(f"{title}: нет подписи")
            for code in codes:
                _upsert_state(
                    repo, user_id=user_id, kiz_short=code,
                    last_op=op_s, last_doc_type=doc_type, last_op_status="error",
                    last_op_error="Нет подписи или payload",
                )
            continue
        try:
            doc_id = client.create_document(
                doc_type=doc_type,
                product_group=pg,
                signature_b64=sig,
                product_document_b64=payload,
            )
            submitted += 1
            log.append(f"{title}: OK id={doc_id}")
            for code in codes:
                _upsert_state(
                    repo, user_id=user_id, kiz_short=code,
                    last_op=op_s, last_doc_id=str(doc_id), last_doc_type=doc_type,
                    last_op_status="submitted", last_op_error="",
                )
        except ChzTrueApiError as exc:
            failed += 1
            log.append(f"{title}: {exc}")
            for code in codes:
                _upsert_state(
                    repo, user_id=user_id, kiz_short=code,
                    last_op=op_s, last_doc_type=doc_type, last_op_status="error",
                    last_op_error=str(exc)[:2000],
                )
    return {
        "ok": failed == 0,
        "submitted": submitted,
        "failed": failed,
        "log_text": "\n".join(log),
    }
