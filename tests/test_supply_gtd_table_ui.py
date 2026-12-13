"""UI: Маркировка и ГТД — columns, sort, resize, mass/release date."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
STYLE_CSS = (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")


def test_gtd_table_has_release_and_mass_columns() -> None:
    assert "Дата выпуска" in APP_HTML
    assert "Масса Нетто/Брутто" in APP_HTML
    assert "Загружено" not in APP_HTML.split("supplies-settings-pane-gtd", 1)[1].split(
        "supplyGtdImportModal", 1
    )[0]
    assert 'id="supplyGtdTable"' in APP_HTML
    assert 'id="supplyGtdColgroup"' in APP_HTML
    assert "col-resize-handle" in APP_HTML.split("supplyGtdThead", 1)[1].split(
        "supplyGtdTbody", 1
    )[0]


def test_gtd_table_js_sort_and_resize() -> None:
    assert "initSupplyGtdColumnResizer" in APP_JS
    assert "initSupplyGtdSortHeaders" in APP_JS
    assert "_supplyGtdFmtReleaseDate" in APP_JS
    assert "_supplyGtdFmtMass" in APP_JS
    assert "SUPPLY_GTD_COL_WIDTHS_KEY" in APP_JS
    assert "supply_gtd_col_widths_v1" in APP_JS
    assert "release_date" in APP_JS
    assert "weight_net" in APP_JS
    assert "weight_gross" in APP_JS
    # Must not share the % SST resizer (it forces width:100% and kills h-scroll).
    sst_block = APP_JS[APP_JS.find("const _SST_TABLES") : APP_JS.find("const _sstInited")]
    assert "supplyGtdThead" not in sst_block
    assert 'sst_gtd' not in sst_block
    # № is display index only — not sortable.
    assert 'data-sort="num"' not in APP_HTML
    # Missing mass must sort as null, not Number(null)===0.
    mass_fn = APP_JS[
        APP_JS.find("function _supplyGtdSortValue") : APP_JS.find("function _supplyGtdSortedItems")
    ]
    assert "weight_net != null" in mass_fn
    assert "Number(null)" not in mass_fn or "JSON null" in mass_fn


def test_gtd_table_css_horizontal_scroll() -> None:
    assert "supply-gtd-table-wrap" in STYLE_CSS
    assert "#supplies-settings-pane-gtd .supply-gtd-table-wrap" in STYLE_CSS
    assert "overflow-x: auto" in STYLE_CSS.split("supply-gtd-table-wrap", 1)[1][:400]


def test_app_js_cache_bump() -> None:
    assert "app.js?v=752" in APP_HTML
    assert "style.css?v=459" in APP_HTML
