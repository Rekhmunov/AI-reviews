"""P4 Реклама: алерты, минус-фразы, stub Ozon/ЯМ."""

from __future__ import annotations

from pathlib import Path

from review_processor import ads_minus, ads_wb
from review_processor.ads_marketplace_stubs import sync_stub_sources

ROOT = Path(__file__).resolve().parents[1]
WEB_PY = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")
ADS_WB = (ROOT / "review_processor" / "ads_wb.py").read_text(encoding="utf-8")
ADS_AP = (ROOT / "review_processor" / "ads_autopilot.py").read_text(encoding="utf-8")
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
REPO_PY = (ROOT / "review_processor" / "repository.py").read_text(encoding="utf-8")


def test_suggest_minus_heuristic() -> None:
    rows = ads_minus.suggest_minus_phrases(
        [
            {"norm_query": "плохо", "nm_id": 1, "clicks": 30, "orders": 0, "spend": 50},
            {"norm_query": "хорошо", "nm_id": 1, "clicks": 30, "orders": 2, "spend": 50},
            {"norm_query": "мало", "nm_id": 1, "clicks": 5, "orders": 0, "spend": 1},
        ]
    )
    assert len(rows) == 1
    assert rows[0]["norm_query"] == "плохо"


def test_merge_minus_keeps_existing() -> None:
    merged = ads_minus.merge_minus_items(
        existing={10: ["старая"]},
        suggestions=[
            {"nm_id": 10, "norm_query": "новая"},
            {"nm_id": 11, "norm_query": "ещё"},
        ],
    )
    by_nm = {row["nm_id"]: row["norm_queries"] for row in merged}
    assert by_nm[10] == ["старая", "новая"]
    assert by_nm[11] == ["ещё"]


def test_set_minus_in_write_paths() -> None:
    assert "/adv/v0/normquery/set-minus" in ads_wb.WRITE_POST_PATHS
    assert "/adv/v1/budget/deposit" not in ads_wb.WRITE_POST_PATHS
    ro = ads_wb.WbAdsClient("t")
    try:
        ro.set_minus_phrases(advert_id=1, nm_id=2, norm_queries=["x"])
        raise AssertionError("read-only must block set-minus")
    except RuntimeError as exc:
        assert "read-only" in str(exc)


def test_stub_sync_payload() -> None:
    class FakeRepo:
        pass

    # Without DB — only validate marketplace guard via ValueError path
    try:
        sync_stub_sources(
            FakeRepo(),  # type: ignore[arg-type]
            user_id=1,
            marketplace="wb",
            date_from=__import__("datetime").date(2026, 1, 1),
            date_to=__import__("datetime").date(2026, 1, 2),
        )
        raise AssertionError("wb must not use stub helper")
    except ValueError:
        pass


def test_p4_wiring() -> None:
    assert "ads_alerts" in (ROOT / "review_processor" / "ads_alerts.py").read_text(
        encoding="utf-8"
    )
    assert "def emit_alert(" in (
        ROOT / "review_processor" / "ads_alerts.py"
    ).read_text(encoding="utf-8")
    assert "ads_alerts.emit_alert" in ADS_AP
    assert "ads_alerts_mod" in WEB_PY
    assert "ads_stubs_mod" in WEB_PY
    assert '@app.get("/api/ads/alerts")' in WEB_PY
    assert '@app.get("/api/ads/campaigns/{advert_id}/minus/suggest")' not in WEB_PY
    assert '@app.post("/api/ads/campaigns/{advert_id}/minus")' not in WEB_PY
    assert "marketplace" in WEB_PY
    assert "loadAdsAlerts" in APP_JS
    assert "suggestAdsMinusFromDetail" not in APP_JS
    assert "applyAdsMinusSuggested" not in APP_JS
    assert "adsAlertsModal" in APP_HTML
    assert "adsDetailMinusList" in APP_HTML
    assert "Предложить минус" not in APP_HTML
    assert "Live set-minus" not in APP_HTML
    assert "from .ads_alerts" not in REPO_PY
    assert "ensure_alert_tables" not in REPO_PY
    assert "/adv/v0/start" not in ads_wb.WRITE_GET_PATHS
