"""P3 Реклама: автопилот ДРР — money-safe + dry-run."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from review_processor import ads_autopilot as ap

ROOT = Path(__file__).resolve().parents[1]
WEB_PY = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")
ADS_AP = (ROOT / "review_processor" / "ads_autopilot.py").read_text(encoding="utf-8")
ADS_WB = (ROOT / "review_processor" / "ads_wb.py").read_text(encoding="utf-8")
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
STYLE_CSS = (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")
REPO_PY = (ROOT / "review_processor" / "repository.py").read_text(encoding="utf-8")


def _rule(**kwargs):
    base = {
        "target_drr_pct": 10.0,
        "deadband_pct": 2.0,
        "max_bid_kopecks": 5000,
        "min_bid_kopecks": 50,
        "daily_spend_cap": 1000.0,
        "allow_raise": False,
        "allow_pause": True,
        "step_kopecks": 50,
        "step_pct": 5,
        "cooldown_minutes": 30,
        "max_actions_per_day": 12,
    }
    base.update(kwargs)
    return base


def test_decide_hold_when_drr_matches_target() -> None:
    d = ap.decide_action(
        rule=_rule(),
        metrics={"spend": 100, "sum_price": 1000, "orders": 5, "clicks": 50},
        today_spend=10,
        bid_type="manual",
        current_bid_kopecks=1000,
        actions_today=0,
        last_action_at=None,
    )
    assert d["action"] == "hold"
    assert d["drr_pct"] == 10.0


def test_decide_ignores_removed_deadband() -> None:
    d = ap.decide_action(
        rule=_rule(deadband_pct=2.0, allow_raise=True),
        metrics={"spend": 110, "sum_price": 1000, "orders": 5, "clicks": 50},
        today_spend=10,
        bid_type="manual",
        current_bid_kopecks=1000,
        actions_today=0,
        last_action_at=None,
    )
    assert d["drr_pct"] == 11.0
    assert d["action"] == "lower"


def test_decide_lower_when_drr_high() -> None:
    d = ap.decide_action(
        rule=_rule(),
        metrics={"spend": 200, "sum_price": 1000, "orders": 5, "clicks": 50},
        today_spend=10,
        bid_type="manual",
        current_bid_kopecks=1000,
        actions_today=0,
        last_action_at=None,
    )
    assert d["action"] == "lower"
    assert d["new_bid_kopecks"] == 950


def test_decide_hold_when_drr_below_target() -> None:
    d = ap.decide_action(
        rule=_rule(allow_raise=False),
        metrics={"spend": 50, "sum_price": 1000, "orders": 5, "clicks": 50},
        today_spend=10,
        bid_type="manual",
        current_bid_kopecks=1000,
        actions_today=0,
        last_action_at=None,
    )
    assert d["action"] == "hold"
    assert "не повышаем" in d["reason"]


def test_decide_raise_when_drr_below_target_and_allowed() -> None:
    d = ap.decide_action(
        rule=_rule(allow_raise=True, step_pct=5),
        metrics={"spend": 90, "sum_price": 1000, "orders": 5, "clicks": 50},
        today_spend=10,
        bid_type="manual",
        current_bid_kopecks=1000,
        actions_today=0,
        last_action_at=None,
    )
    assert d["drr_pct"] == 9.0
    assert d["action"] == "raise"
    assert d["new_bid_kopecks"] == 1050


def test_decide_hold_without_revenue() -> None:
    d = ap.decide_action(
        rule=_rule(allow_raise=True),
        metrics={"spend": 10, "sum_price": 0, "orders": 0, "clicks": 2},
        today_spend=10,
        bid_type="manual",
        current_bid_kopecks=1000,
        actions_today=0,
        last_action_at=None,
    )
    assert d["action"] == "hold"
    assert "нет данных" in d["reason"]


def test_decide_ignores_removed_daily_cap() -> None:
    d = ap.decide_action(
        rule=_rule(daily_spend_cap=100),
        metrics={"spend": 200, "sum_price": 1000, "orders": 2, "clicks": 20},
        today_spend=120,
        bid_type="manual",
        current_bid_kopecks=1000,
        actions_today=0,
        last_action_at=None,
    )
    assert d["action"] == "lower"


def test_decide_once_per_moscow_day() -> None:
    d = ap.decide_action(
        rule=_rule(),
        metrics={"spend": 200, "sum_price": 1000, "orders": 5, "clicks": 50},
        today_spend=10,
        bid_type="manual",
        current_bid_kopecks=1000,
        actions_today=1,
        last_action_at=datetime.now(UTC),
    )
    assert d["action"] == "hold"
    assert "сегодня" in d["reason"]


def test_decide_unified_no_bid_change() -> None:
    d = ap.decide_action(
        rule=_rule(),
        metrics={"spend": 200, "sum_price": 1000, "orders": 5, "clicks": 50},
        today_spend=10,
        bid_type="unified",
        current_bid_kopecks=1000,
        actions_today=0,
        last_action_at=None,
    )
    assert d["action"] == "hold"
    assert "ставки не меняем" in d["reason"]


def test_decide_cooldown() -> None:
    d = ap.decide_action(
        rule=_rule(cooldown_minutes=60),
        metrics={"spend": 200, "sum_price": 1000, "orders": 5, "clicks": 50},
        today_spend=10,
        bid_type="manual",
        current_bid_kopecks=1000,
        actions_today=0,
        last_action_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    assert d["action"] == "hold"
    assert "сегодня" in d["reason"]


def test_force_preview_must_not_update_last_action_in_source() -> None:
    """Guard: evaluate_campaign source must skip last_action_at on force=True."""
    src = Path("review_processor/ads_autopilot.py").read_text(encoding="utf-8")
    assert "not force" in src
    assert "last_action_at" in src
    # The cooldown update block must gate on force.
    assert "force preview must not burn" in src or "not force" in src


def test_live_bid_write_requires_allowed_campaign_status() -> None:
    applied, error = ap.apply_live_decision(
        None,  # type: ignore[arg-type]
        user_id=1,
        source={"id": 1, "api_key": "token"},
        camp={
            "advert_id": 15,
            "status": 7,
            "bid_type": "manual",
            "payment_type": "cpm",
            "nm_settings_json": [{"nm_id": 3, "bids_kopecks": {"search": 1000}}],
        },
        decision={"action": "lower", "new_bid_kopecks": 900, "placement": "search"},
    )
    assert applied is False
    assert error is not None and "статусе" in error


def test_build_nm_bid_payload() -> None:
    camp = {
        "placements": {"search": True, "recommendations": False},
        "nm_settings_json": [
            {"nm_id": 11, "bids_kopecks": {"search": 100, "recommendations": 0}},
            {"nm_id": 22, "bids_kopecks": {"search": 200, "recommendations": 0}},
        ],
    }
    rows = ap._build_nm_bid_payload(camp, new_bid_kopecks=150)
    assert rows == [
        {"nm_id": 11, "bid_kopecks": 150, "placement": "search"},
        {"nm_id": 22, "bid_kopecks": 150, "placement": "search"},
    ]


def test_campaign_placements_reads_recommendation_bid_when_flags_missing() -> None:
    places = ap.campaign_placements(
        {
            "bid_type": "manual",
            "placements_json": {},
            "nm_settings_json": [
                {"nm_id": 1, "bids_kopecks": {"search": 0, "recommendations": 1500}}
            ],
        }
    )
    assert places == {"search": False, "recommendations": True, "combined": False}


def test_bid_changes_stay_inside_their_placement() -> None:
    changes = [
        {"details": {"placement": "search"}, "old_bid_kopecks": 1000},
        {"details": {"placement": "recommendations"}, "old_bid_kopecks": 800},
        {"details": {}, "old_bid_kopecks": 1200},
    ]
    search = ap.bid_changes_for_placement(changes, "search")
    reco = ap.bid_changes_for_placement(changes, "recommendations")
    assert [row["old_bid_kopecks"] for row in search] == [1000, 1200]
    assert [row["old_bid_kopecks"] for row in reco] == [800, 1200]


def test_bid_on_day_walks_applied_changes_backward() -> None:
    changes = [
        {
            "created_at": "2026-12-18T20:10:00+00:00",
            "old_bid_kopecks": 1000,
            "new_bid_kopecks": 950,
        },
        {
            "created_at": "2026-12-19T20:10:00+00:00",
            "old_bid_kopecks": 950,
            "new_bid_kopecks": 900,
        },
    ]
    assert ap.bid_kopecks_on_day(
        date(2026, 12, 17), current_bid_kopecks=900, changes=changes
    ) == 1000
    assert ap.bid_kopecks_on_day(
        date(2026, 12, 18), current_bid_kopecks=900, changes=changes
    ) == 950
    assert ap.bid_kopecks_on_day(
        date(2026, 12, 19), current_bid_kopecks=900, changes=changes
    ) == 900


def test_zone_blocked_by_min_bid_only_while_drr_stays_high() -> None:
    assert ap.zone_blocked_by_min_bid(
        drr_pct=16.2, target_drr_pct=10, bid_kopecks=450, floor_kopecks=450
    )
    assert not ap.zone_blocked_by_min_bid(
        drr_pct=8.0, target_drr_pct=10, bid_kopecks=450, floor_kopecks=450
    )
    assert not ap.zone_blocked_by_min_bid(
        drr_pct=16.2, target_drr_pct=10, bid_kopecks=500, floor_kopecks=450
    )


def test_p3_wiring_money_safe() -> None:
    assert "ads_autopilot_rules" in ADS_AP
    assert "ads_autopilot_log" in ADS_AP
    assert "live_writes_enabled" in ADS_AP
    assert "def apply_live_decision(" in ADS_AP
    assert "budget/deposit" not in ADS_AP
    assert "from .ads_autopilot" not in REPO_PY
    assert "ensure_ads_tables" not in REPO_PY or "lazily" in REPO_PY

    assert '@app.get("/api/ads/autopilot/settings")' in WEB_PY
    assert '@app.put("/api/ads/campaigns/{advert_id}/autopilot")' in WEB_PY
    assert '@app.post("/api/ads/autopilot/run")' in WEB_PY
    assert '@app.post("/api/ads/sources/{source_id}/write")' in WEB_PY
    assert "ads_autopilot_mod" in WEB_PY

    assert "openAdsAutopilotModal" in APP_JS
    assert "toggleAdsSourceWrite" in APP_JS
    assert "adsGlobalAutopilotToggle" not in APP_HTML
    assert "adsAutopilotModal" in APP_HTML
    assert ">Deadband" not in APP_HTML
    assert "Dry-run" not in APP_HTML
    assert "Пробный режим" not in APP_HTML
    assert "adsApDryRun" not in APP_HTML
    assert "adsApDryRun" not in APP_JS
    assert "Допустимое отклонение от цели" not in APP_HTML
    assert "Минимальная ставка" not in APP_HTML
    assert "Максимальная ставка" not in APP_HTML
    assert "Дневной лимит расхода" not in APP_HTML
    assert "Ставить кампанию на паузу при лимите расхода" not in APP_HTML
    assert "adsApAllowPause" not in APP_HTML
    assert "ставить кампании на паузу" not in APP_JS
    assert "Запись ставок/паузы" not in APP_JS
    assert "Шаг изменения ставки, ₽" not in APP_HTML
    assert "adsApDeadband" not in APP_HTML
    assert "adsApMaxBid" not in APP_HTML
    assert "adsApMinBid" not in APP_HTML
    assert "adsApDailyCap" not in APP_HTML
    assert "adsApStepPct" in APP_HTML
    assert "ads-ap-check" in APP_HTML
    assert "Целевая доля расходов в поиске" in APP_HTML
    assert "Целевая доля расходов в рекомендациях" in APP_HTML
    assert "adsApTargetDrrSearch" in APP_HTML
    assert "adsApSearchNow" in APP_HTML
    assert "adsApRecoNow" in APP_HTML
    assert "adsApDailyHint" not in APP_HTML
    assert "Поиск и рекомендации считаются отдельно" not in APP_HTML
    assert "заказов нет, посчитать не можем" in APP_JS
    assert 'lines.join("\\n")' in APP_JS
    assert "_adsStatsBidText(row.old_bid_kopecks)" in APP_JS
    assert "drr_floor_alert" in APP_JS
    assert "is-floor" in APP_JS
    assert "Минимальная ставка" in APP_JS
    assert "def campaigns_blocked_at_min_bid(" in ADS_AP
    assert ".ads-ap-modal {\n  width: min(860px, 96vw);" in STYLE_CSS
    assert ".ads-stats-modal {\n  width: min(860px, 96vw);" in STYLE_CSS
    assert 'tr.classList.add("is-ap-on")' in APP_JS
    assert ".ads-campaigns-table tbody tr.is-ap-on" in STYLE_CSS
    assert "zone_drr" in APP_JS
    assert "def campaign_zone_drr(" in ADS_AP
    assert "KIND_HIGH_DRR" in ADS_AP
    assert "replace_placement_stats(" in ADS_WB
    assert "bid_search_kopecks" in APP_JS
    assert "adsCampaignStatsDailyHead" in APP_HTML
    assert 'd.get("details")' in ADS_AP
    assert 'data.get("details")' in ADS_AP
    assert "adsApTargetDrrReco" in APP_HTML
    assert "Шаг изменения ставки в поиске" in APP_HTML
    assert 'id="adsApAllowRaise"' in APP_HTML
    assert "Повышать ставку, если доля расходов ниже цели" in APP_HTML
    assert "Журнал автопилота" in APP_HTML

    assert "WRITE_POST_PATHS" in ADS_WB
    assert "MUTATING_GET_PATHS" in ADS_WB
    assert "/adv/v0/start" not in __import__(
        "review_processor.ads_wb", fromlist=["WRITE_GET_PATHS"]
    ).WRITE_GET_PATHS
