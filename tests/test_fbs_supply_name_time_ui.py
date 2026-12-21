"""UI: FBS supply suggested name includes MSK time."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OZON_JS = (ROOT / "web_static" / "ozon_fbs.js").read_text(encoding="utf-8")
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")


def test_ozon_suggested_supply_name_uses_msk_time() -> None:
    fn = OZON_JS[
        OZON_JS.find("function _ozonFbsSuggestedLocalSupplyName") : OZON_JS.find(
            "function closeOzonFbsSupplyDetailNewSupplyModal"
        )
    ]
    assert 'timeZone: "Europe/Moscow"' in fn
    assert "hour: \"2-digit\"" in fn
    assert "minute: \"2-digit\"" in fn
    assert "от ${dd}.${mm}.${yyyy} ${hh}:${mi}" in fn


def test_ozon_list_enriches_date_only_supply_titles() -> None:
    assert "function _ozonFbsSupplyDisplayName" in OZON_JS
    assert "function _ozonFbsFmtTimeMsk" in OZON_JS
    assert r"/ от \d{2}\.\d{2}\.\d{4}$/" in OZON_JS
    assert "_ozonFbsSupplyDisplayName(s, sid)" in OZON_JS


def test_ozon_fbs_cache_bump() -> None:
    assert "ozon_fbs.js?v=236" in APP_HTML
