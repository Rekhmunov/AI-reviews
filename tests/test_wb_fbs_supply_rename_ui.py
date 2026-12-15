"""WB FBS supply detail: rename pencil left of Excel download (like Ozon)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")


def test_wb_supply_detail_rename_left_of_xlsx_and_close() -> None:
    chunk = APP_HTML.split('id="wbFbsSupplyDetailModal"', 1)[1].split(
        'id="wbFbsMoveDeliveryModal"', 1
    )[0]
    assert 'id="wbFbsSupplyDetailRenameBtn"' in chunk
    assert 'id="wbFbsSupplyDetailOrdersXlsxBtn"' in chunk
    rename_i = chunk.index("wbFbsSupplyDetailRenameBtn")
    xlsx_i = chunk.index("wbFbsSupplyDetailOrdersXlsxBtn")
    close_i = chunk.index("wb-fbs-sd-close")
    assert rename_i < xlsx_i < close_i


def test_wb_rename_modal_and_handlers() -> None:
    assert 'id="wbFbsRenameSupplyModal"' in APP_HTML
    assert "openWbFbsRenameSupplyModal()" in APP_HTML
    assert "function openWbFbsRenameSupplyModal" in APP_JS
    assert "function submitWbFbsRenameSupply" in APP_JS
    assert "function _wbFbsSyncSupplyDetailRenameBtn" in APP_JS
    assert 'method: "PATCH"' in APP_JS
    assert "/api/wb-fbs/supplies/" in APP_JS
    assert "name_custom" in APP_JS


def test_app_js_cache_bumped() -> None:
    assert 'src="/static/app.js?v=761"' in APP_HTML
