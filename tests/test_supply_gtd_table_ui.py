"""UI: Поставки → ЭДО, маркировка → ГТД — columns, sort, resize, mass/release date, select, pager."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
STYLE_CSS = (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")


def _gtd_pane() -> str:
    return APP_HTML.split("supplies-marking-pane-gtd", 1)[1].split(
        "supplies-marking-pane-orders", 1
    )[0]


def _gtd_edit_modal() -> str:
    start = APP_HTML.find('id="supplyGtdEditModal"')
    end = APP_HTML.find('id="supplyGtdDeleteModal"')
    assert start > 0 and end > start
    return APP_HTML[start:end]


def test_gtd_table_has_release_and_mass_columns() -> None:
    pane = _gtd_pane()
    assert "Дата выпуска" in pane
    assert "Масса Нетто/Брутто" in pane
    assert "Загружено" not in pane
    assert 'id="supplyGtdTable"' in APP_HTML
    assert 'id="supplyGtdColgroup"' in APP_HTML
    assert "col-resize-handle" in APP_HTML.split("supplyGtdThead", 1)[1].split(
        "supplyGtdTbody", 1
    )[0]


def test_gtd_edit_modal_has_weight_fields() -> None:
    modal = _gtd_edit_modal()
    assert 'id="supplyGtdEditWeightNetInput"' in modal
    assert 'id="supplyGtdEditWeightGrossInput"' in modal
    assert "Масса нетто" in modal
    assert "Масса брутто" in modal


def test_gtd_selection_summary_and_pagination() -> None:
    pane = _gtd_pane()
    assert 'id="supplyGtdSelectionSummary"' in pane
    assert "Добавить ГТД" in pane
    assert pane.find("Добавить ГТД") < pane.find("supplyGtdSelectionSummary")
    assert 'id="supplyGtdPrevBtn"' in pane
    assert 'id="supplyGtdNextBtn"' in pane
    assert 'id="supplyGtdPageInfo"' in pane
    assert 'id="supplyGtdPageSizeSelect"' in pane
    assert "supplyGtdChangePage" in pane
    assert "changeSupplyGtdPageSize" in pane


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
    sst_block = APP_JS[APP_JS.find("const _SST_TABLES") : APP_JS.find("const _sstInited")]
    assert "supplyGtdThead" not in sst_block
    assert "sst_gtd" not in sst_block
    assert 'data-sort="num"' not in APP_HTML
    mass_fn = APP_JS[
        APP_JS.find("function _supplyGtdSortValue") : APP_JS.find("function _supplyGtdSortedItems")
    ]
    assert "weight_net != null" in mass_fn
    assert "Number(null)" not in mass_fn or "JSON null" in mass_fn


def test_gtd_js_selection_pagination_edit_weights() -> None:
    assert "initSupplyGtdRowSelection" in APP_JS
    assert "_supplyGtdUpdateSelectionSummary" in APP_JS
    assert "supplyGtdChangePage" in APP_JS
    assert "changeSupplyGtdPageSize" in APP_JS
    assert "SUPPLY_GTD_PAGE_SIZE_KEY" in APP_JS
    assert "ctrlKey || e.metaKey" in APP_JS
    assert "supplyGtdEditWeightNetInput" in APP_JS
    assert "supplyGtdEditWeightGrossInput" in APP_JS
    assert 'fd.append("weight_net"' in APP_JS
    assert 'fd.append("weight_gross"' in APP_JS


def test_gtd_table_css_horizontal_scroll() -> None:
    assert "supply-gtd-table-wrap" in STYLE_CSS
    assert "#supplies-marking-pane-gtd .supply-gtd-table-wrap" in STYLE_CSS
    assert "overflow-x: auto" in STYLE_CSS.split("supply-gtd-table-wrap", 1)[1][:400]
    assert "supply-gtd-row.is-selected" in STYLE_CSS


def test_app_js_cache_bump() -> None:
    assert "app.js?v=753" in APP_HTML
    assert "style.css?v=460" in APP_HTML
