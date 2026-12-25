"""UI: one GTD add button also accepts UPD XML and reports marking counts."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")


def test_add_button_stays_and_file_input_accepts_xml() -> None:
    pane = APP_HTML.split("supplies-settings-pane-gtd", 1)[1].split("supplyGtdImportModal", 1)[0]
    assert "Добавить ГТД" in pane
    assert "Добавить УПД" not in pane
    modal = APP_HTML.split('id="supplyGtdImportModal"', 1)[1].split('id="supplyGtdEditModal"', 1)[0]
    assert ".xml" in modal
    assert "XML УПД" in modal
    assert 'id="supplyGtdPdfInput"' in modal


def test_import_result_reports_loaded_marking_codes() -> None:
    assert "Выгружено кодов маркировки" in APP_JS
    assert "GTIN единиц товара" in APP_JS
    assert "needsChzToken" in APP_JS
    assert "doc_kind" in APP_JS
    assert 'xmlFiles.forEach' in APP_JS
    assert "/api/supply-gtd/import" in APP_JS
