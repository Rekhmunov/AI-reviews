"""WB FBS: send eTrN title 1 to Diadoc and per-cabinet EDO settings."""

from __future__ import annotations

from pathlib import Path

from review_processor.kontur_diadoc import KonturDiadocClient
from review_processor.repository import ReviewRepository

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
WEB = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")


def test_wb_menu_sends_etrn_below_download() -> None:
    menu = JS[JS.find("function _wbFbsSupplyRowActionsHtml") : JS.find("function openWbFbsEtrnDiadocSend")]
    assert "Отправить в ЭДО эТрН" in menu
    assert menu.find("${xmlItems}") < menu.find("Отправить в ЭДО эТрН")
    assert "openWbFbsEtrnDiadocSend" in menu
    assert 'channel: _ozonEdoSource === "wb-diadoc" ? "diadoc" : ""' in JS
    # Ozon download helper stays a download, without the new send action.
    helper = JS.split("function ttnLogisticsXmlMenuItemsHtml", 1)[1].split("\nfunction ", 1)[0]
    assert "Отправить в ЭДО эТрН" not in helper


def test_edo_settings_pane_is_per_cabinet() -> None:
    pane = HTML.split('id="supplies-settings-pane-edo"', 1)[1].split('id="supplies-settings-pane-chz"', 1)[0]
    assert "edoSourceSettingsList" in pane
    assert "Добавить источник" in pane
    assert "openEdoSourceForm" in JS
    assert "edo-new-source-cb" in JS
    assert "edoNewSourceId" not in JS
    assert "edoNewCert" not in JS
    assert "Отпечаток сертификата КриптоПро" not in JS
    assert "edoApiKey" not in pane
    assert "edoDiadocLogin" not in pane
    assert "/api/supply-edo-source-settings" in JS
    assert "channel == \"diadoc\"" in WEB or 'send_channel == "diadoc"' in WEB
    assert "send_waybill_diadoc" in WEB


def test_diadoc_oidc_uses_bearer() -> None:
    client = KonturDiadocClient(client_id="cid", token="access", client_secret="sec", refresh_token="ref")
    client.auth_scheme = "bearer"
    headers = client._auth_headers()
    assert headers["Authorization"] == "Bearer access"


def test_source_edo_settings_are_isolated_and_masked() -> None:
    import os

    url = os.environ.get("APP_DB_URL") or "postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot"
    try:
        repo = ReviewRepository(url)
        repo._ensure_supply_tables()
    except Exception:
        return
    saved = repo.upsert_supply_edo_source_settings(
        user_id=1,
        source_id=91001,
        is_enabled=True,
        diadoc_client_id="client-a",
        diadoc_client_secret="secret-a",
        diadoc_refresh_token="refresh-a",
        diadoc_from_box_id="box-a",
        diadoc_to_box_id="box-carrier",
        cert_thumbprint="AABB",
    )
    assert saved["diadoc_client_id"] == "client-a"
    assert saved["has_client_secret"] is True
    assert "secret-a" not in str(saved)
    assert "refresh-a" not in str(saved)
    other = repo.get_supply_edo_source_settings(user_id=1, source_id=91002)
    assert other["diadoc_client_id"] == ""
    assert other["has_client_secret"] is False
    kept = repo.upsert_supply_edo_source_settings(
        user_id=1,
        source_id=91001,
        is_enabled=True,
        diadoc_client_id="client-a",
        diadoc_from_box_id="box-a",
        diadoc_to_box_id="box-carrier",
    )
    secret = repo.get_supply_edo_source_settings(user_id=1, source_id=91001, include_secrets=True)
    assert secret["diadoc_client_secret"] == "secret-a"
    assert secret["diadoc_refresh_token"] == "refresh-a"
    assert kept["has_refresh_token"] is True
    with repo._connect() as conn:
        conn.execute(
            repo._sql("DELETE FROM supply_edo_source_settings WHERE user_id = ? AND source_id IN (?, ?)"),
            (1, 91001, 91002),
        )
