"""Chats section: owner-only when sync flag is on; hidden/skipped when off."""

from pathlib import Path

from review_processor.config import sync_chats_enabled

ROOT = Path(__file__).resolve().parents[1]


def test_chats_visibility_is_owner_only_when_enabled() -> None:
    web = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")
    js = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
    assert "def user_is_tenant_owner(" in web
    assert "can_view_chats = bool(chats_sync_on) and bool(is_tenant_owner)" in web
    assert "owner_sees_chats = bool(chats_on) and user_is_tenant_owner(user)" in web
    assert "Чаты доступны только основному пользователю" in web
    assert "Чаты временно отключены" in web
    assert "perms.sync_chats_enabled" in js
    assert "isChatSyncEnabled()" in js
    assert 'id="nav-chats"' in html
    assert 'id="section-chats"' in html
    assert "app.js?v=791" in html


def test_chat_sync_defaults_off(monkeypatch) -> None:
    monkeypatch.delenv("FEEDPILOT_SYNC_CHATS_ENABLED", raising=False)
    assert sync_chats_enabled() is False
    monkeypatch.setenv("FEEDPILOT_SYNC_CHATS_ENABLED", "0")
    assert sync_chats_enabled() is False
    monkeypatch.setenv("FEEDPILOT_SYNC_CHATS_ENABLED", "1")
    assert sync_chats_enabled() is True


def test_sync_chats_skips_when_disabled(monkeypatch) -> None:
    from review_processor.service import ReviewAutomationService

    monkeypatch.setenv("FEEDPILOT_SYNC_CHATS_ENABLED", "0")

    class _Repo:
        pass

    class _Client:
        marketplace = "wb"

    svc = ReviewAutomationService(repository=_Repo())  # type: ignore[arg-type]
    loaded = svc.sync_chats(
        user_id=1,
        source="wb",
        account_id=1,
        client=_Client(),  # type: ignore[arg-type]
    )
    assert loaded == 0
