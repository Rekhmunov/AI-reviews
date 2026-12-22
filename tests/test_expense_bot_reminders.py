"""Recurring MAX group reminders for the expense bot."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from review_processor import expense_bot_reminders as rem
from review_processor import max_expense_bot as bot
from review_processor.repository import ReviewRepository

MSK = ZoneInfo("Europe/Moscow")


def test_monthly_reminder_is_due_on_that_day_after_the_hour() -> None:
    row = {
        "is_enabled": True,
        "kind": "monthly",
        "month_day": 20,
        "hour": 10,
        "minute": 0,
        "last_sent_key": "",
    }
    before = datetime(2026, 12, 20, 9, 59, tzinfo=MSK)
    due = datetime(2026, 12, 20, 10, 0, tzinfo=MSK)
    other_day = datetime(2026, 12, 21, 10, 5, tzinfo=MSK)
    assert rem.reminder_is_due(row, before) is False
    assert rem.reminder_is_due(row, due) is True
    assert rem.reminder_is_due(row, other_day) is False
    row["last_sent_key"] = "2026-12-20"
    assert rem.reminder_is_due(row, due) is False


def test_once_reminder_is_due_after_its_datetime_only_until_sent() -> None:
    row = {
        "is_enabled": True,
        "kind": "once",
        "once_date": "2026-12-23",
        "hour": 15,
        "minute": 30,
        "last_sent_key": "",
    }
    before = datetime(2026, 12, 23, 15, 29, tzinfo=MSK)
    due = datetime(2026, 12, 23, 15, 30, tzinfo=MSK)
    later = datetime(2026, 12, 24, 9, 0, tzinfo=MSK)
    assert rem.reminder_is_due(row, before) is False
    assert rem.reminder_is_due(row, due) is True
    assert rem.reminder_is_due(row, later) is True
    row["last_sent_key"] = "2026-12-23"
    assert rem.reminder_is_due(row, later) is False
    assert rem.schedule_label(row) == "один раз, 23.12.2026, в 15:30"


def test_weekly_and_daily_labels() -> None:
    assert rem.schedule_label({"kind": "daily", "hour": 9, "minute": 5}) == "каждый день в 09:05"
    assert "понедельник" in rem.schedule_label(
        {"kind": "weekly", "weekday": 0, "hour": 10, "minute": 0}
    )
    assert rem.schedule_label({"kind": "monthly", "month_day": 20, "hour": 10, "minute": 0}) == (
        "каждое 20-е число в 10:00"
    )


def test_group_message_does_not_enter_expense_flow(monkeypatch) -> None:
    called = {"expense": 0}

    def _boom(*_a, **_k):
        called["expense"] += 1
        raise AssertionError("expense handler should stay idle for a group message")

    monkeypatch.setattr(bot, "get_token", lambda *_a, **_k: "token")
    monkeypatch.setattr(bot, "_handle_message_created", _boom)
    monkeypatch.setattr(bot, "_remember_group_from_message", lambda *_a, **_k: None)
    bot.handle_max_update(
        object(),
        owner_user_id=1,
        update={
            "update_type": "message_created",
            "message": {
                "sender": {"user_id": 15, "is_bot": False},
                "recipient": {"chat_id": -100, "chat_type": "chat"},
                "body": {"text": "1500 такси"},
            },
        },
    )
    assert called["expense"] == 0


def test_dialog_message_still_reaches_expense_handler(monkeypatch) -> None:
    called = {"expense": 0}
    monkeypatch.setattr(bot, "get_token", lambda *_a, **_k: "token")
    monkeypatch.setattr(bot, "is_max_user_allowed", lambda *_a, **_k: True)
    monkeypatch.setattr(
        bot,
        "_handle_message_created",
        lambda *_a, **_k: called.__setitem__("expense", called["expense"] + 1),
    )
    bot.handle_max_update(
        object(),
        owner_user_id=1,
        update={
            "update_type": "message_created",
            "message": {
                "sender": {"user_id": 15, "is_bot": False},
                "recipient": {"chat_id": 15, "chat_type": "dialog", "user_id": 15},
                "body": {"text": "1500 такси"},
            },
        },
    )
    assert called["expense"] == 1


def test_reminder_body_keeps_line_breaks_and_emoji() -> None:
    text = "Напоминание ✅\n\nВторая строка\n😊 **как на сайте**"
    assert rem.normalize_body(f"  {text}  ") == text


def test_due_reminder_sends_the_saved_text(monkeypatch) -> None:
    repo = ReviewRepository("postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot")
    owner = 1
    chat_id = -424247
    body = "Напоминание ✅\n\nВторая строка\n😊"
    rem.ensure_reminder_tables(repo)
    with repo._connect() as conn:
        conn.execute(
            repo._sql("DELETE FROM expense_bot_reminders WHERE owner_user_id = ? AND chat_id = ?"),
            (owner, chat_id),
        )
        conn.execute(
            repo._sql("DELETE FROM expense_bot_groups WHERE owner_user_id = ? AND chat_id = ?"),
            (owner, chat_id),
        )
    group = rem.upsert_group(
        repo,
        owner_user_id=owner,
        chat_id=chat_id,
        title="Текст",
        bot_present=True,
        is_admin=True,
    )
    rem.set_group_allowed(repo, owner_user_id=owner, group_id=int(group["id"]), is_allowed=True)
    item = rem.create_reminder(
        repo,
        owner_user_id=owner,
        chat_id=chat_id,
        body=body,
        kind="daily",
        hour=10,
        minute=0,
    )
    sent = []

    monkeypatch.setattr(bot, "get_token", lambda *_a, **_k: "token")
    monkeypatch.setattr(rem, "refresh_group_admin_status", lambda *_a, **_k: None)

    def _send(*, token, chat_id, text):
        sent.append((chat_id, text))
        return {"ok": True}

    monkeypatch.setattr(bot, "max_send_message", _send)
    rem.send_due_reminders(repo, now=datetime(2026, 12, 22, 10, 0, tzinfo=MSK))
    assert (chat_id, body) in sent
    rem.delete_reminder(repo, owner_user_id=owner, reminder_id=int(item["id"]))
    with repo._connect() as conn:
        conn.execute(
            repo._sql("DELETE FROM expense_bot_groups WHERE owner_user_id = ? AND chat_id = ?"),
            (owner, chat_id),
        )


def test_once_reminder_is_saved_for_a_future_datetime() -> None:
    repo = ReviewRepository("postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot")
    owner = 1
    chat_id = -424248
    rem.ensure_reminder_tables(repo)
    with repo._connect() as conn:
        conn.execute(
            repo._sql("DELETE FROM expense_bot_reminders WHERE owner_user_id = ? AND chat_id = ?"),
            (owner, chat_id),
        )
        conn.execute(
            repo._sql("DELETE FROM expense_bot_groups WHERE owner_user_id = ? AND chat_id = ?"),
            (owner, chat_id),
        )
    group = rem.upsert_group(
        repo,
        owner_user_id=owner,
        chat_id=chat_id,
        title="Разово",
        bot_present=True,
        is_admin=True,
    )
    rem.set_group_allowed(repo, owner_user_id=owner, group_id=int(group["id"]), is_allowed=True)
    try:
        rem.create_reminder(
            repo,
            owner_user_id=owner,
            chat_id=chat_id,
            body="Один раз",
            kind="once",
            hour=10,
            minute=0,
            once_date="2020-01-01",
        )
        raise AssertionError("past one-time reminder must be rejected")
    except ValueError as exc:
        assert "будущие" in str(exc)
    item = rem.create_reminder(
        repo,
        owner_user_id=owner,
        chat_id=chat_id,
        body="Один раз\nвторая строка",
        kind="once",
        hour=18,
        minute=15,
        once_date="2026-12-30",
    )
    assert item["kind"] == "once"
    assert item["once_date"] == "2026-12-30"
    assert item["schedule_label"] == "один раз, 30.12.2026, в 18:15"
    listed = rem.list_reminders(repo, owner_user_id=owner, kind="once")
    assert any(int(x["id"]) == int(item["id"]) for x in listed)
    rem.delete_reminder(repo, owner_user_id=owner, reminder_id=int(item["id"]))
    with repo._connect() as conn:
        conn.execute(
            repo._sql("DELETE FROM expense_bot_groups WHERE owner_user_id = ? AND chat_id = ?"),
            (owner, chat_id),
        )


def test_reminder_crud_requires_allowed_group() -> None:
    repo = ReviewRepository("postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot")
    owner = 1
    rem.ensure_reminder_tables(repo)
    chat_id = -424242
    with repo._connect() as conn:
        conn.execute(
            repo._sql("DELETE FROM expense_bot_reminders WHERE owner_user_id = ? AND chat_id = ?"),
            (owner, chat_id),
        )
        conn.execute(
            repo._sql("DELETE FROM expense_bot_groups WHERE owner_user_id = ? AND chat_id = ?"),
            (owner, chat_id),
        )
    group = rem.upsert_group(
        repo,
        owner_user_id=owner,
        chat_id=chat_id,
        title="Склад",
        bot_present=True,
        is_admin=True,
    )
    try:
        rem.create_reminder(
            repo,
            owner_user_id=owner,
            chat_id=chat_id,
            body="Сдать отчёт",
            kind="monthly",
            hour=10,
            minute=0,
            month_day=20,
        )
        raise AssertionError("reminder must wait until the group is allowed")
    except ValueError as exc:
        assert "не разрешена" in str(exc)
    rem.set_group_allowed(
        repo, owner_user_id=owner, group_id=int(group["id"]), is_allowed=True
    )
    item = rem.create_reminder(
        repo,
        owner_user_id=owner,
        chat_id=chat_id,
        body="Сдать отчёт",
        kind="monthly",
        hour=10,
        minute=0,
        month_day=20,
    )
    assert item["schedule_label"] == "каждое 20-е число в 10:00"
    listed = rem.list_reminders(repo, owner_user_id=owner, kind="monthly")
    assert any(int(x["id"]) == int(item["id"]) for x in listed)
    rem.delete_reminder(repo, owner_user_id=owner, reminder_id=int(item["id"]))
    with repo._connect() as conn:
        conn.execute(
            repo._sql("DELETE FROM expense_bot_groups WHERE owner_user_id = ? AND chat_id = ?"),
            (owner, chat_id),
        )


def test_settings_list_keeps_only_real_admin_groups(monkeypatch) -> None:
    repo = ReviewRepository("postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot")
    owner = 1
    rem.ensure_reminder_tables(repo)
    admin_chat = -424243
    member_chat = -424244
    manual_chat = -424245
    gone_chat = -424246
    with repo._connect() as conn:
        for chat_id in (admin_chat, member_chat, manual_chat, gone_chat):
            conn.execute(
                repo._sql("DELETE FROM expense_bot_groups WHERE owner_user_id = ? AND chat_id = ?"),
                (owner, chat_id),
            )
    rem.upsert_group(
        repo, owner_user_id=owner, chat_id=admin_chat, title="Админ", bot_present=True, is_admin=False
    )
    rem.upsert_group(
        repo, owner_user_id=owner, chat_id=member_chat, title="Участник", bot_present=True
    )
    rem.upsert_group(
        repo,
        owner_user_id=owner,
        chat_id=manual_chat,
        title="Вручную",
        bot_present=True,
        allow_if_new=True,
    )

    def _membership(*, token, chat_id):
        if int(chat_id) == admin_chat:
            return {"is_admin": True, "permissions": ["read_all_messages", "write"]}
        if int(chat_id) == member_chat:
            return {"is_admin": False}
        raise RuntimeError("MAX API GET /chats/-424245/members/me: HTTP 404 not found")

    monkeypatch.setattr(bot, "max_get_membership", _membership)
    monkeypatch.setattr(bot, "max_get_chat", lambda **_k: {"title": "Админ"})
    for chat_id in (admin_chat, member_chat, manual_chat):
        rem.refresh_group_admin_status(
            repo, owner_user_id=owner, token="token", chat_id=chat_id
        )
    rem.upsert_group(
        repo,
        owner_user_id=owner,
        chat_id=gone_chat,
        title="Новости Glosix",
        bot_present=False,
        is_admin=True,
    )
    visible = rem.list_groups(repo, owner_user_id=owner, admin_only=True)
    visible_ids = {int(item["chat_id"]) for item in visible}
    assert admin_chat in visible_ids
    assert member_chat not in visible_ids
    assert manual_chat not in visible_ids
    assert gone_chat not in visible_ids
    admin = rem.get_group_by_chat(repo, owner_user_id=owner, chat_id=admin_chat)
    assert admin and admin["is_admin"] is True
    member = rem.get_group_by_chat(repo, owner_user_id=owner, chat_id=member_chat)
    assert member and member["is_admin"] is False
    try:
        rem.set_group_allowed(
            repo, owner_user_id=owner, group_id=int(member["id"]), is_allowed=True
        )
        raise AssertionError("a non-admin group must stay unavailable")
    except ValueError as exc:
        assert "не администратор" in str(exc)
    with repo._connect() as conn:
        for chat_id in (admin_chat, member_chat, manual_chat, gone_chat):
            conn.execute(
                repo._sql("DELETE FROM expense_bot_groups WHERE owner_user_id = ? AND chat_id = ?"),
                (owner, chat_id),
            )
