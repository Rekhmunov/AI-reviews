"""Logistics PoA + TTN pagination matches WB/Ozon FBS footer pattern."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")


def test_poa_pagination_footer_and_js() -> None:
    assert 'id="poaPrevBtn"' in HTML
    assert 'id="poaNextBtn"' in HTML
    assert 'id="poaPageInfo"' in HTML
    assert 'id="poaInfo"' in HTML
    assert 'id="poaPageSizeSelect"' in HTML
    assert "poaChangePage(-1)" in HTML
    assert "changePoaPageSize(this.value)" in HTML
    assert "30 / стр." in HTML.split('id="poaPageSizeSelect"', 1)[1].split("</select>", 1)[0]
    assert "50 / стр." in HTML.split('id="poaPageSizeSelect"', 1)[1].split("</select>", 1)[0]
    assert "100 / стр." in HTML.split('id="poaPageSizeSelect"', 1)[1].split("</select>", 1)[0]

    assert "function poaChangePage" in JS
    assert "function changePoaPageSize" in JS
    assert "function _poaOnFilterChange" in JS
    assert "POA_PAGE_SIZES" in JS
    assert "_poaPageSize" in JS
    assert "_poaPageSlice" in JS
    filter_fn = JS.split("function _poaOnFilterChange", 1)[1].split("\nfunction ", 1)[0]
    assert "_poaPage = 1" in filter_fn
    render = JS.split("function renderPoATable", 1)[1].split("\nfunction ", 1)[0]
    assert "_poaPageSlice" in render
    assert "_poaSyncPagination" in render


def test_ttn_page_size_select_like_fbs() -> None:
    assert 'id="ttnPageSizeSelect"' in HTML
    assert "changeTtnPageSize(this.value)" in HTML
    sel = HTML.split('id="ttnPageSizeSelect"', 1)[1].split("</select>", 1)[0]
    assert "30 / стр." in sel
    assert "50 / стр." in sel
    assert "100 / стр." in sel
    assert "function changeTtnPageSize" in JS
    assert "TTN_PAGE_SIZES" in JS
    assert "_ttnPageSize" in JS
    # Default / legacy constant still present for callers/tests.
    assert "TTN_PAGE_SIZE = 50" in JS
    size_fn = JS.split("function changeTtnPageSize", 1)[1].split("\nfunction ", 1)[0]
    assert "_ttnPage = 1" in size_fn


def test_cache_bump() -> None:
    assert "app.js?v=771" in HTML
