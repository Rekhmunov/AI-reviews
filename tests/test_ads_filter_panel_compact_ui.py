"""Ads campaigns filter popover: compact row spacing."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STYLE = (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")
HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")

CHUNK = STYLE.split(".ads-campaigns-filter-check {", 1)[1].split(
    ".ads-campaigns-filter-check:hover", 1
)[0]


def test_filter_check_rows_are_compact() -> None:
    assert "padding: 4px 8px" in CHUNK
    assert "padding: 8px 10px" not in CHUNK
    assert "font-size: 13px" in CHUNK


def test_filter_panel_gaps_tightened() -> None:
    panel = STYLE.split(".ads-campaigns-filter-panel {", 1)[1].split(
        ".ads-campaigns-filter-panel[hidden]", 1
    )[0]
    assert "padding: 12px" in panel
    assert "gap: 12px" in panel
    checks = STYLE.split(".ads-campaigns-filter-checks {", 1)[1].split("}", 1)[0]
    assert "gap: 0" in checks


def test_style_cache_bump() -> None:
    assert 'href="/static/style.css?v=463"' in HTML
