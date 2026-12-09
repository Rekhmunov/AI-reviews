"""Реклама P4 — заглушки sync для Ozon / Яндекс Маркет.

Не вызывают внешних API. Нужны, чтобы UI/источники не ломались
и было явно видно: sync_supported=false до отдельного релиза.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from . import ads_sources
from .repository import ReviewRepository

SUPPORTED_STUBS = frozenset({"ozon", "yandex"})


def sync_stub_sources(
    repo: ReviewRepository,
    *,
    user_id: int,
    marketplace: str,
    date_from: date,
    date_to: date,
    source_id: int | None = None,
) -> dict[str, Any]:
    mp = str(marketplace or "").strip().lower()
    if mp not in SUPPORTED_STUBS:
        raise ValueError(f"Нет stub-sync для маркетплейса {marketplace}")

    sources = ads_sources.list_sources(repo, user_id=user_id, include_secrets=False)
    selected = [
        s
        for s in sources
        if str(s.get("marketplace") or "").lower() == mp and bool(s.get("is_active"))
    ]
    if source_id is not None:
        selected = [s for s in selected if int(s.get("id") or 0) == int(source_id)]

    label = "Ozon" if mp == "ozon" else "Яндекс Маркет"
    results = []
    for src in selected:
        results.append(
            {
                "source_id": src.get("id"),
                "account_name": src.get("account_name"),
                "marketplace": mp,
                "campaigns": 0,
                "stats_days": 0,
                "stub": True,
                "detail": f"Синхронизация {label} ещё не подключена (P4 stub)",
            }
        )

    return {
        "ok": True,
        "stub": True,
        "sync_supported": False,
        "marketplace": mp,
        "results": results,
        "errors": [],
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "write_enabled": False,
        "detail": (
            f"{label}: источники сохранены, выгрузка кампаний появится позже. "
            "Сейчас доступны только WB."
        ),
    }
