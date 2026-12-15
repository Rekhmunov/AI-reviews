"""Supply detail modal: download Excel with order numbers (WB FBS + Ozon FBS)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
OZON_JS = (ROOT / "web_static" / "ozon_fbs.js").read_text(encoding="utf-8")


def test_wb_supply_detail_has_orders_xlsx_btn_before_close() -> None:
    # Title row: rename → download → close (same order as Ozon).
    chunk = APP_HTML.split('id="wbFbsSupplyDetailModal"', 1)[1].split(
        'id="wbFbsMoveDeliveryModal"', 1
    )[0]
    assert 'id="wbFbsSupplyDetailRenameBtn"' in chunk
    assert 'id="wbFbsSupplyDetailOrdersXlsxBtn"' in chunk
    assert "downloadWbFbsSupplyOrdersXlsx()" in chunk
    assert chunk.index("wbFbsSupplyDetailRenameBtn") < chunk.index(
        "wbFbsSupplyDetailOrdersXlsxBtn"
    )
    assert chunk.index("wbFbsSupplyDetailOrdersXlsxBtn") < chunk.index("wb-fbs-sd-close")


def test_ozon_supply_detail_xlsx_between_rename_and_close() -> None:
    chunk = APP_HTML.split('id="ozonFbsSupplyDetailModal"', 1)[1].split(
        'id="ozonFbsSupplyDetailNewSupplyModal"', 1
    )[0]
    assert 'id="ozonFbsSupplyDetailRenameBtn"' in chunk
    assert 'id="ozonFbsSupplyDetailOrdersXlsxBtn"' in chunk
    assert "downloadOzonFbsSupplyOrdersXlsx()" in chunk
    rename_i = chunk.index("ozonFbsSupplyDetailRenameBtn")
    xlsx_i = chunk.index("ozonFbsSupplyDetailOrdersXlsxBtn")
    close_i = chunk.index("closeOzonFbsSupplyDetailModal()")
    assert rename_i < xlsx_i < close_i


def test_download_helpers_use_one_column_order_numbers() -> None:
    assert "function _fbsDownloadOrderNumbersXlsx" in APP_JS
    assert "function downloadWbFbsSupplyOrdersXlsx" in APP_JS
    assert "o?.order_id" in APP_JS or "o.order_id" in APP_JS
    assert "downloadOzonFbsSupplyOrdersXlsx" in OZON_JS
    assert "posting_number" in OZON_JS.split("downloadOzonFbsSupplyOrdersXlsx", 1)[1][:800]
    # Reuse existing simple xlsx builder (string cells → one column).
    assert "_sbBuildSimpleXlsxBlob" in APP_JS
    assert "ids.map((id) => [id])" in APP_JS
