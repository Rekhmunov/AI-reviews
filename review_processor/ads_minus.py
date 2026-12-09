"""Реклама P4 — предложения и применение минус-фраз (money-safe).

Suggest — чистая аналитика по кластерам.
Apply — dry-run по умолчанию; live только при source.write_enabled + confirm.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

from . import ads_alerts, ads_sources, ads_wb

_log = logging.getLogger(__name__)

# Heuristic: noisy cluster with no orders.
MIN_CLICKS_FOR_MINUS = 20
MAX_SUGGESTIONS = 40


def suggest_minus_phrases(clusters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Suggest minus candidates from cluster stats rows."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for row in clusters:
        if not isinstance(row, dict):
            continue
        phrase = str(row.get("norm_query") or "").strip()
        if not phrase:
            continue
        clicks = int(row.get("clicks") or 0)
        orders = int(row.get("orders") or 0)
        nm_id = int(row.get("nm_id") or 0)
        if clicks < MIN_CLICKS_FOR_MINUS or orders > 0:
            continue
        key = (nm_id, phrase.lower())
        if key in seen:
            continue
        seen.add(key)
        spend = float(row.get("spend") or 0)
        out.append(
            {
                "nm_id": nm_id,
                "norm_query": phrase,
                "clicks": clicks,
                "orders": orders,
                "spend": spend,
                "reason": f"≥{MIN_CLICKS_FOR_MINUS} кликов без заказов",
            }
        )
    out.sort(key=lambda r: (-float(r.get("spend") or 0), -int(r.get("clicks") or 0)))
    return out[:MAX_SUGGESTIONS]


def apply_minus_phrases(
    repo: Any,
    *,
    user_id: int,
    source_id: int,
    advert_id: int,
    items: list[dict[str, Any]],
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """
    items: [{nm_id, norm_queries: [str, ...]}] — full replacement list per nm
    (WB API semantics: empty clears all for that nm).
    """
    source = ads_sources.get_source(
        repo, user_id=user_id, source_id=source_id, include_secrets=True
    )
    if source is None:
        raise ValueError("Источник не найден")
    if str(source.get("marketplace") or "").lower() != "wb":
        raise ValueError("Минус-фразы пока только для WB")

    cleaned: list[dict[str, Any]] = []
    for block in items:
        if not isinstance(block, dict):
            continue
        nm_id = int(block.get("nm_id") or 0)
        if nm_id <= 0:
            continue
        phrases_raw = block.get("norm_queries") or block.get("phrases") or []
        if not isinstance(phrases_raw, list):
            continue
        phrases = [str(x).strip() for x in phrases_raw if str(x).strip()][:1000]
        cleaned.append({"nm_id": nm_id, "norm_queries": phrases})
    if not cleaned:
        raise ValueError("Нет минус-фраз для применения")

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "applied": False,
            "would_apply": cleaned,
            "write_enabled": bool(source.get("write_enabled")),
            "detail": "Dry-run: в WB ничего не отправлено",
        }

    if not confirm:
        raise ValueError("Для live set-minus нужен confirm=true")
    if not source.get("write_enabled"):
        raise ValueError("У источника выключен write_enabled")

    api_key = str(source.get("api_key") or "").strip()
    if not api_key:
        raise ValueError("Нет API-ключа")

    client = ads_wb.WbAdsClient(
        api_key,
        api_url=str(source.get("api_url") or "") or None,
        allow_write=True,
    )
    results = []
    errors = []
    for block in cleaned:
        try:
            client.set_minus_phrases(
                advert_id=int(advert_id),
                nm_id=int(block["nm_id"]),
                norm_queries=list(block["norm_queries"]),
            )
            results.append({"nm_id": block["nm_id"], "ok": True, "count": len(block["norm_queries"])})
        except Exception as exc:  # noqa: BLE001
            _log.exception("set-minus failed advert=%s nm=%s", advert_id, block["nm_id"])
            errors.append({"nm_id": block["nm_id"], "error": str(exc)})
            ads_alerts.emit_alert(
                repo,
                user_id=user_id,
                source_id=source_id,
                advert_id=advert_id,
                kind=ads_alerts.KIND_APPLY_ERROR,
                severity="error",
                title="Ошибка set-minus",
                message=str(exc)[:500],
                details={"nm_id": block["nm_id"]},
            )

    return {
        "ok": not errors or bool(results),
        "dry_run": False,
        "applied": bool(results) and not errors,
        "results": results,
        "errors": errors,
        "write_enabled": True,
    }


def _existing_minus_map(minus_blocks: object) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    if not isinstance(minus_blocks, list):
        return out
    for block in minus_blocks:
        if not isinstance(block, dict):
            continue
        nm_id = int(block.get("nm_id") or block.get("nmId") or 0)
        if nm_id <= 0:
            continue
        phrases = block.get("norm_queries") or block.get("normQueries") or []
        if not isinstance(phrases, list):
            continue
        cleaned = [str(x).strip() for x in phrases if str(x).strip()]
        if not cleaned:
            continue
        bucket = out.setdefault(nm_id, [])
        for p in cleaned:
            if p not in bucket:
                bucket.append(p)
    return out


def merge_minus_items(
    *,
    existing: dict[int, list[str]],
    suggestions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Union existing minus phrases with suggestions (never drop current minuses)."""
    merged: dict[int, list[str]] = {nm: list(phrases) for nm, phrases in existing.items()}
    for row in suggestions:
        if not isinstance(row, dict):
            continue
        nm_id = int(row.get("nm_id") or 0)
        phrase = str(row.get("norm_query") or "").strip()
        if nm_id <= 0 or not phrase:
            continue
        bucket = merged.setdefault(nm_id, [])
        if phrase not in bucket:
            bucket.append(phrase)
    return [
        {"nm_id": nm_id, "norm_queries": phrases}
        for nm_id, phrases in sorted(merged.items())
        if phrases
    ]


def suggest_for_campaign(
    repo: Any,
    *,
    user_id: int,
    source_id: int,
    advert_id: int,
    date_from: date,
    date_to: date,
) -> dict[str, Any]:
    """Load live cluster stats (read-only) and return minus suggestions."""
    detail = ads_wb.get_campaign_detail(
        repo,
        user_id=user_id,
        source_id=source_id,
        advert_id=advert_id,
        date_from=date_from,
        date_to=date_to,
        live=True,
    )
    clusters = list(detail.get("clusters") or [])
    suggestions = suggest_minus_phrases(clusters)
    existing = _existing_minus_map(detail.get("minus_phrases"))
    merged_items = merge_minus_items(existing=existing, suggestions=suggestions)
    return {
        "suggestions": suggestions,
        "count": len(suggestions),
        "existing_minus": existing,
        "merged_items": merged_items,
        "campaign": detail.get("campaign"),
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "write_enabled": False,
        "dry_run_default": True,
        "detail": (
            "Apply использует merged_items = текущие минус-фразы ∪ suggestions, "
            "чтобы не стереть уже заданные."
        ),
    }
