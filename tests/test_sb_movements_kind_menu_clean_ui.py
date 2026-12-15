"""Stock movements journal: kind dropdown without global button chrome."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STYLE = (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")
HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")

BTN = STYLE.split(".sb-movements-kind-btn,", 1)[1].split(
    ".sb-movements-kind-btn {", 1
)[0]
MENU = STYLE.split(".sb-movements-kind-menu {", 1)[1].split(
    ".sb-movements-kind-option {", 1
)[0]


def test_kind_trigger_and_options_reset_global_button_border() -> None:
    assert "border: 0 !important" in BTN
    assert "box-shadow: none !important" in BTN
    assert "min-height: 0" in BTN
    assert "background-image: none !important" in BTN
    assert "transform: none !important" in BTN


def test_kind_menu_has_no_hard_border() -> None:
    assert "border: 0" in MENU
    assert "box-shadow:" in MENU


def test_style_cache_bump() -> None:
    assert 'href="/static/style.css?v=464"' in HTML
