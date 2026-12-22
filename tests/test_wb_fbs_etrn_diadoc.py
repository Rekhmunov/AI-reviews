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
    assert "ЭДО — эТрН в Диадок" not in pane
    assert "Для каждого кабинета FBS свои ключи Диадока" not in pane
    assert "Выпуск токенов" not in pane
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
    assert "function _edoGroupByClientId" in JS
    assert "data-source-ids" in JS
    assert "propagate_supply_edo_refresh_token" in WEB
    assert "edoNewFromBox" not in JS
    assert "edoNewToBox" not in JS
    assert "Ящик отправителя" not in JS.split("function _edoSourceFormHtml", 1)[1].split("function openEdoSourceForm", 1)[0]
    assert 'id="newLegalDiadocBoxId"' in HTML
    assert "Ящик отправителя" in HTML
    assert 'id="newDriverCarrierBoxId"' not in HTML
    assert "Ящик перевозчика" not in HTML
    assert 'id="newDriverCarrierFnsId"' in HTML
    assert "_diadoc_sender_box_for_record" in WEB
    helper = WEB.split("def _diadoc_sender_box_for_record", 1)[1].split("@app.get", 1)[0]
    assert "diadoc_sender_box_for_record" in helper
    etrn = (ROOT / "review_processor" / "ttn_docs.py").read_text(encoding="utf-8")
    xml_builder = etrn.split("def build_ttn_etrn_xml", 1)[1]
    assert "diadoc_box_id" not in xml_builder
    assert "def build_ttn_etrn_xml" in etrn


def test_carrier_box_can_be_resolved_from_fns_id() -> None:
    assert KonturDiadocClient.normalize_fns_participant_id(
        "2beedde552c8618469998cf1783067f148f"
    ) == "2BE-edde552c8618469998cf1783067f148f"
    assert KonturDiadocClient.normalize_fns_participant_id(
        "2BE-edde552c8618469998cf1783067f148f"
    ) == "2BE-edde552c8618469998cf1783067f148f"
    assert KonturDiadocClient.normalize_fns_participant_id("2BM-1839264655-732644841") == (
        "2BM-1839264655-732644841"
    )
    box = KonturDiadocClient.organization_box_id(
        {"Boxes": [{"BoxId": "b2c3d4e5f6789012abcdef3456789012@diadoc.ru", "BoxIdGuid": "b2c3d4e5-f678-9012-abcd-ef3456789012"}]}
    )
    assert box == "b2c3d4e5-f678-9012-abcd-ef3456789012"
    assert KonturDiadocClient.normalize_box_guid("09ae254c5cd0408284de7ccb46d86f82") == (
        "09ae254c-5cd0-4082-84de-7ccb46d86f82"
    )
    assert KonturDiadocClient.normalize_box_guid("09ae254c5cd0408284de7ccb46d86f82@diadoc.ru") == (
        "09ae254c-5cd0-4082-84de-7ccb46d86f82"
    )
    assert "get_organization_by_fns_id" in WEB
    assert "GetOrCreateRoamingOrganizationByFnsParticipantId" in (
        ROOT / "review_processor" / "kontur_diadoc.py"
    ).read_text(encoding="utf-8")
    assert "save_supply_driver_carrier_box_id" in WEB
    xml_builder = (ROOT / "review_processor" / "ttn_docs.py").read_text(encoding="utf-8").split(
        "def build_ttn_etrn_xml", 1
    )[1]
    assert "get_organization_by_fns_id" not in xml_builder


def test_sender_box_ignores_contractor_id_collision() -> None:
    from review_processor.ttn_docs import diadoc_sender_box_for_record

    entities = [
        {"id": 7, "diadoc_box_id": "box-wrong", "fbs_sources": []},
        {"id": 3, "diadoc_box_id": "box-source", "fbs_sources": [{"source_id": 15}]},
    ]
    contractor_shipper = {
        "shipper_type": "contractor",
        "legal_entity_id": 7,
        "fbs_source_id": 15,
    }
    assert diadoc_sender_box_for_record(entities, contractor_shipper) == "box-source"
    legal_shipper = {
        "shipper_type": "le",
        "legal_entity_id": 7,
        "fbs_source_id": 15,
    }
    assert diadoc_sender_box_for_record(entities, legal_shipper) == "box-wrong"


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


def test_legal_entity_keeps_sender_diadoc_box() -> None:
    import os

    url = os.environ.get("APP_DB_URL") or "postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot"
    try:
        repo = ReviewRepository(url)
        repo._ensure_supply_tables()
    except Exception:
        return
    created = repo.create_supply_legal_entity(
        user_id=1,
        short_name="edo-box-le",
        full_name="edo-box-le",
        diadoc_box_id="box-sender-1",
        edo_id="2BM-TEST",
    )
    assert created.get("diadoc_box_id") == "box-sender-1"
    assert created.get("edo_id") == "2BM-TEST"
    listed = repo.list_supply_legal_entities(user_id=1)
    row = next(item for item in listed if int(item.get("id") or 0) == int(created["id"]))
    assert row.get("diadoc_box_id") == "box-sender-1"
    repo.update_supply_legal_entity(
        user_id=1,
        entity_id=int(created["id"]),
        short_name="edo-box-le",
        full_name="edo-box-le",
        diadoc_box_id="box-sender-2",
        edo_id="2BM-TEST",
    )
    listed = repo.list_supply_legal_entities(user_id=1)
    row = next(item for item in listed if int(item.get("id") or 0) == int(created["id"]))
    assert row.get("diadoc_box_id") == "box-sender-2"
    with repo._connect() as conn:
        conn.execute(
            repo._sql("DELETE FROM supply_legal_entities WHERE user_id = ? AND id = ?"),
            (1, int(created["id"])),
        )


def test_shared_client_id_refresh_rotates_for_every_cabinet() -> None:
    import os

    url = os.environ.get("APP_DB_URL") or "postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot"
    try:
        repo = ReviewRepository(url)
        repo._ensure_supply_tables()
    except Exception:
        return
    for source_id in (91011, 91012):
        repo.upsert_supply_edo_source_settings(
            user_id=1,
            source_id=source_id,
            is_enabled=True,
            diadoc_client_id="shared-client",
            diadoc_client_secret="secret-shared",
            diadoc_refresh_token="refresh-old",
            diadoc_from_box_id="box-a",
        )
    repo.upsert_supply_edo_source_settings(
        user_id=1,
        source_id=91013,
        is_enabled=True,
        diadoc_client_id="other-client",
        diadoc_client_secret="secret-other",
        diadoc_refresh_token="refresh-other",
    )
    repo.save_supply_edo_source_refresh_token(user_id=1, source_id=91011, refresh_token="refresh-new")
    repo.propagate_supply_edo_refresh_token(
        user_id=1,
        client_id="shared-client",
        previous_refresh="refresh-old",
        refresh_token="refresh-new",
    )
    first = repo.get_supply_edo_source_settings(user_id=1, source_id=91011, include_secrets=True)
    second = repo.get_supply_edo_source_settings(user_id=1, source_id=91012, include_secrets=True)
    other = repo.get_supply_edo_source_settings(user_id=1, source_id=91013, include_secrets=True)
    assert first["diadoc_refresh_token"] == "refresh-new"
    assert second["diadoc_refresh_token"] == "refresh-new"
    assert other["diadoc_refresh_token"] == "refresh-other"
    with repo._connect() as conn:
        conn.execute(
            repo._sql("DELETE FROM supply_edo_source_settings WHERE user_id = ? AND source_id IN (?, ?, ?)"),
            (1, 91011, 91012, 91013),
        )
