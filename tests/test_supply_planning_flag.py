"""Поставки → Планирование: feature flag hides UI for everyone when off."""

from pathlib import Path

from review_processor.config import supply_planning_enabled

ROOT = Path(__file__).resolve().parents[1]


def test_supply_planning_defaults_off(monkeypatch) -> None:
    monkeypatch.delenv("FEEDPILOT_SUPPLY_PLANNING_ENABLED", raising=False)
    assert supply_planning_enabled() is False
    monkeypatch.setenv("FEEDPILOT_SUPPLY_PLANNING_ENABLED", "0")
    assert supply_planning_enabled() is False
    monkeypatch.setenv("FEEDPILOT_SUPPLY_PLANNING_ENABLED", "1")
    assert supply_planning_enabled() is True


def test_supply_planning_gated_in_app_shell() -> None:
    web = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")
    js = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
    cfg = (ROOT / "review_processor" / "config.py").read_text(encoding="utf-8")
    assert "def supply_planning_enabled(" in cfg
    assert 'FEEDPILOT_SUPPLY_PLANNING_ENABLED"' in cfg or "FEEDPILOT_SUPPLY_PLANNING_ENABLED" in cfg
    assert "fp-feature-planning-off" in web
    assert "NAV_SUPPLIES_PLANNING" in web
    assert "planning_on and can_supply_planning" in web
    assert "SUPPLY_PLANNING_ENABLED" in web
    assert "supply_planning_enabled" in js
    assert "permissions.supply_planning_enabled" in js
    assert "fp-feature-planning-off" in js
    assert 'id="section-supply-planning"' in html
    assert "supply_planning_enabled: {{SUPPLY_PLANNING_ENABLED}}" in html
    assert "BODY_FEATURE_CLASSES" in html
    assert "app.js?v=769" in html
    assert "style.css?v=472" in html
    css = (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")
    assert "body.fp-feature-planning-off #nav-supply-planning" in css
