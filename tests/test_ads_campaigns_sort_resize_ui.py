"""Ads campaigns table: per-column sort + resizable widths with horizontal scroll."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
STYLE_CSS = (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")

CHUNK = APP_HTML.split('id="adsCampaignsTable"', 1)[1].split(
    'id="adsCampaignDetailModal"', 1
)[0]


def test_ads_campaigns_table_has_sortable_headers_and_resize() -> None:
    cols = [
        "name",
        "status",
        "bid",
        "views",
        "spend",
        "sum_price",
        "orders",
        "drr",
        "autopilot",
    ]
    for col in cols:
        assert f'data-col="{col}"' in CHUNK
        assert f'data-sort="{col}"' in CHUNK
    assert "ads-campaigns-sortable" in CHUNK
    assert "ads-campaigns-sort-icon" in CHUNK
    assert "col-resize-handle" in CHUNK
    assert 'id="adsCampaignsColgroup"' in CHUNK
    assert 'id="adsCampaignsThead"' in CHUNK
    assert "Показы" in CHUNK


def test_ads_campaigns_sort_and_resize_js() -> None:
    assert "function initAdsCampaignsTableChrome" in APP_JS
    assert "function initAdsCampaignsColumnResizer" in APP_JS
    assert "function initAdsCampaignsSortHeaders" in APP_JS
    assert "function _adsSortedCampaigns" in APP_JS
    assert "ADS_CAMPAIGNS_SORT_KEY" in APP_JS
    assert "ADS_CAMPAIGNS_COL_WIDTHS_KEY" in APP_JS
    assert "feedpilot.ads.campaignsSort.v1" in APP_JS
    assert "feedpilot.ads.campaignsColWidths.v1" in APP_JS
    assert "initAdsCampaignsTableChrome()" in APP_JS
    # Numeric columns start desc; text (campaign name) starts asc.
    assert 'ADS_CAMPAIGNS_TEXT_SORT.has(key) ? "asc" : "desc"' in APP_JS


def test_ads_campaigns_table_css_overflow_and_sort() -> None:
    assert ".ads-campaigns-table-wrap" in STYLE_CSS
    assert "overflow-x: auto" in STYLE_CSS.split(".ads-campaigns-table-wrap", 1)[1][:400]
    assert ".ads-campaigns-sort-icon" in STYLE_CSS
    assert ".ads-campaigns-sortable" in STYLE_CSS


def test_cache_bumps() -> None:
    assert 'href="/static/style.css?v=462"' in APP_HTML
    assert 'src="/static/app.js?v=761"' in APP_HTML
