"""Daily ads autopilot: lagged DRR window, % bid step, once/day MSK schedule."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from review_processor import ads_autopilot as ap

ROOT = Path(__file__).resolve().parents[1]
WEB_PY = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")
ADS_AP = (ROOT / "review_processor" / "ads_autopilot.py").read_text(encoding="utf-8")
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")

MSK = ZoneInfo("Europe/Moscow")


def _rule(**kwargs):
    base = {
        "target_drr_pct": 10.0,
        "deadband_pct": 2.0,
        "max_bid_kopecks": 5000,
        "min_bid_kopecks": 50,
        "daily_spend_cap": 1000.0,
        "allow_raise": True,
        "allow_pause": True,
        "step_kopecks": 50,
        "step_pct": 5,
        "cooldown_minutes": 30,
        "max_actions_per_day": 12,
    }
    base.update(kwargs)
    return base


def test_drr_eval_window_excludes_today() -> None:
    start, end = ap.drr_eval_window(today=date(2026, 12, 14), lag_days=1, window_days=7)
    assert end == date(2026, 12, 13)
    assert start == date(2026, 12, 7)
    assert (end - start).days == 6


def test_resolve_bid_step_requires_percent() -> None:
    assert ap.resolve_bid_step_kopecks({"step_kopecks": 50, "step_pct": 0}, 2000) == 0


def test_resolve_bid_step_pct_of_current_bid() -> None:
    assert ap.resolve_bid_step_kopecks({"step_kopecks": 50, "step_pct": 10}, 2000) == 200
    assert ap.resolve_bid_step_kopecks({"step_kopecks": 50, "step_pct": 1}, 2000) == 20


def test_decide_uses_pct_step_on_lower() -> None:
    d = ap.decide_action(
        rule=_rule(step_kopecks=50, step_pct=10, allow_raise=False),
        metrics={"spend": 200, "sum_price": 1000, "orders": 5, "clicks": 50},
        today_spend=10,
        bid_type="manual",
        current_bid_kopecks=2000,
        actions_today=0,
        last_action_at=None,
    )
    assert d["action"] == "lower"
    assert d["new_bid_kopecks"] == 1800  # 2000 - 200


def test_decide_raise_uses_pct_step() -> None:
    d = ap.decide_action(
        rule=_rule(step_kopecks=50, step_pct=10, allow_raise=True),
        metrics={"spend": 50, "sum_price": 1000, "orders": 5, "clicks": 50},
        today_spend=10,
        bid_type="manual",
        current_bid_kopecks=2000,
        actions_today=0,
        last_action_at=None,
    )
    assert d["action"] == "raise"
    assert d["new_bid_kopecks"] == 2200


def test_is_daily_due_respects_hour_and_once_per_day() -> None:
    settings = {
        "daily_enabled": True,
        "global_autopilot_enabled": True,
        "daily_hour_msk": 23,
        "last_daily_run_date": None,
    }
    before = datetime(2026, 12, 14, 22, 30, tzinfo=MSK)
    after = datetime(2026, 12, 14, 23, 5, tzinfo=MSK)
    assert ap.is_daily_due(settings, now=before) is False
    assert ap.is_daily_due(settings, now=after) is True
    settings["last_daily_run_date"] = date(2026, 12, 14)
    assert ap.is_daily_due(settings, now=after) is False


def test_is_daily_due_requires_global_and_daily_flags() -> None:
    now = datetime(2026, 12, 14, 23, 10, tzinfo=MSK)
    assert (
        ap.is_daily_due(
            {
                "daily_enabled": False,
                "global_autopilot_enabled": True,
                "daily_hour_msk": 23,
            },
            now=now,
        )
        is False
    )
    assert (
        ap.is_daily_due(
            {
                "daily_enabled": True,
                "global_autopilot_enabled": False,
                "daily_hour_msk": 23,
            },
            now=now,
        )
        is False
    )


def test_daily_wiring() -> None:
    assert "def run_daily_cycle(" in ADS_AP
    assert "class AdsAutopilotDailyScheduler" in ADS_AP
    assert "drr_eval_window" in ADS_AP
    assert "step_pct" in ADS_AP
    assert "daily_enabled" in ADS_AP
    assert '@app.post("/api/ads/autopilot/daily/run")' in WEB_PY
    assert "ads_autopilot_daily_scheduler" in WEB_PY
    assert "adsDailyAutopilotToggle" not in APP_HTML
    assert "adsApDailyEnabled" in APP_HTML
    assert "adsApStepPct" in APP_HTML
    assert "runAdsAutopilotForCampaign" in APP_JS
    assert '@app.post("/api/ads/campaigns/{advert_id}/autopilot/daily/run")' in WEB_PY
    # Manual run endpoint must remain (no regression).
    assert '@app.post("/api/ads/autopilot/run")' in WEB_PY


def test_setting_int_keeps_zero() -> None:
    assert ap._setting_int(0, 23) == 0
    assert ap._setting_int(None, 1) == 1
    start, end = ap.drr_eval_window(today=date(2026, 12, 20), lag_days=0, window_days=7)
    assert end == date(2026, 12, 20)
    assert start == date(2026, 12, 14)


def _daily_rule(**kwargs):
    base = {
        "user_id": 1,
        "source_id": 2,
        "advert_id": 10,
        "enabled": True,
        "daily_enabled": True,
        "daily_hour_msk": 10,
        "daily_lag_days": 1,
        "daily_window_days": 7,
        "last_daily_run_date": None,
    }
    base.update(kwargs)
    return base


def test_due_campaigns_sync_whole_source_once(monkeypatch) -> None:
    rules = [
        _daily_rule(advert_id=10, daily_window_days=7),
        _daily_rule(advert_id=11, daily_window_days=14),
        _daily_rule(advert_id=12, daily_hour_msk=23),
    ]
    syncs: list[dict] = []
    runs: list[dict] = []

    monkeypatch.setattr(ap, "list_daily_enabled_rules", lambda repo: rules)
    monkeypatch.setattr(
        ap.ads_wb,
        "sync_wb_sources",
        lambda repo, **kwargs: syncs.append(kwargs) or {"ok": True},
    )
    monkeypatch.setattr(
        ap,
        "run_campaign_daily_cycle",
        lambda repo, **kwargs: runs.append(kwargs) or {"ok": True, "skipped": False},
    )

    now = datetime(2026, 12, 20, 10, 5, tzinfo=MSK)
    summary = ap.run_due_daily_cycles(object(), now=now)

    assert summary["due_count"] == 2
    assert summary["synced_sources"] == 1
    assert len(syncs) == 1
    assert syncs[0]["source_id"] == 2
    assert syncs[0].get("advert_id") is None
    assert syncs[0]["date_from"] == date(2026, 12, 6)
    assert syncs[0]["date_to"] == date(2026, 12, 20)
    assert [item["advert_id"] for item in runs] == [10, 11]
    assert all(item["sync"] is False for item in runs)


def test_later_hour_syncs_source_again(monkeypatch) -> None:
    rules = [_daily_rule(advert_id=12, daily_hour_msk=23)]
    syncs: list[dict] = []
    monkeypatch.setattr(ap, "list_daily_enabled_rules", lambda repo: rules)
    monkeypatch.setattr(
        ap.ads_wb,
        "sync_wb_sources",
        lambda repo, **kwargs: syncs.append(kwargs) or {"ok": True},
    )
    monkeypatch.setattr(
        ap,
        "run_campaign_daily_cycle",
        lambda repo, **kwargs: {"ok": True, "skipped": False},
    )

    morning = ap.run_due_daily_cycles(
        object(), now=datetime(2026, 12, 20, 10, 5, tzinfo=MSK)
    )
    evening = ap.run_due_daily_cycles(
        object(), now=datetime(2026, 12, 20, 23, 5, tzinfo=MSK)
    )
    assert morning["due_count"] == 0
    assert morning["synced_sources"] == 0
    assert evening["due_count"] == 1
    assert len(syncs) == 1


def test_msk_now_converts_utc() -> None:
    utc_dt = datetime(2026, 12, 14, 20, 0, tzinfo=UTC)
    local = ap.msk_now(utc_dt)
    assert local.tzinfo is not None
    assert local.hour == 23
