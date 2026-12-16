"""Зарплата: feature flag hides section for everyone when off."""

from pathlib import Path

from review_processor.config import salary_enabled

ROOT = Path(__file__).resolve().parents[1]


def test_salary_defaults_off(monkeypatch) -> None:
    monkeypatch.delenv("FEEDPILOT_SALARY_ENABLED", raising=False)
    assert salary_enabled() is False
    monkeypatch.setenv("FEEDPILOT_SALARY_ENABLED", "0")
    assert salary_enabled() is False
    monkeypatch.setenv("FEEDPILOT_SALARY_ENABLED", "1")
    assert salary_enabled() is True


def test_salary_gated_in_app_shell() -> None:
    web = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")
    js = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
    cfg = (ROOT / "review_processor" / "config.py").read_text(encoding="utf-8")
    assert "def salary_enabled(" in cfg
    assert "FEEDPILOT_SALARY_ENABLED" in cfg
    assert "Зарплата временно отключена" in web
    assert '"SALARY_ENABLED"' in web or "SALARY_ENABLED" in web
    assert "salary_enabled" in js
    assert "permissions.salary_enabled" in js
    assert 'id="nav-group-salary-header"' in html
    assert 'id="section-salary"' in html
    assert "salary_enabled: {{SALARY_ENABLED}}" in html
    assert "app.js?v=774" in html
