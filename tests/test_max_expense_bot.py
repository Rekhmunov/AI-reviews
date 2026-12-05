"""Бот затрат (MAX): парсинг сообщений и UI для основного пользователя."""

from decimal import Decimal
from pathlib import Path

from review_processor.max_expense_bot import (
    build_category_keyboard,
    parse_expense_message,
)

ROOT = Path(__file__).resolve().parents[1]


def test_parse_expense_message_basic() -> None:
    parsed = parse_expense_message("1500 канцтовары офис")
    assert parsed is not None
    amount, comment = parsed
    assert amount == Decimal("1500")
    assert comment == "канцтовары офис"


def test_parse_expense_message_decimal_and_spaces() -> None:
    parsed = parse_expense_message("1 250,50 такси до склада")
    assert parsed is not None
    amount, comment = parsed
    assert amount == Decimal("1250.50")
    assert comment == "такси до склада"


def test_parse_expense_message_amount_only() -> None:
    parsed = parse_expense_message("999")
    assert parsed is not None
    amount, comment = parsed
    assert amount == Decimal("999")
    assert comment == ""


def test_parse_expense_message_no_amount() -> None:
    assert parse_expense_message("просто текст без суммы") is None
    assert parse_expense_message("") is None


def test_build_category_keyboard_callback_payload() -> None:
    keyboard = build_category_keyboard(
        42,
        [{"id": 7, "name": "Логистика"}, {"id": 8, "name": "Реклама"}],
    )
    assert keyboard[0]["type"] == "inline_keyboard"
    buttons = keyboard[0]["payload"]["buttons"]
    assert buttons[0][0]["type"] == "callback"
    assert buttons[0][0]["payload"] == "exp:42:7"
    assert buttons[1][0]["payload"] == "exp:42:8"


def test_bots_expense_nav_owner_only_ui() -> None:
    html = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
    js = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
    web = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")

    assert 'id="nav-group-bots-header"' in html
    assert 'id="nav-bots-expense"' in html
    assert 'id="section-bots-expense"' in html
    assert "Бот затрат" in html
    assert "expenseBotExportModal" in html
    assert "expenseBotSettingsModal" in html
    assert "app.js?v=730" in html
    assert "style.css?v=449" in html

    assert '"bots-expense"' in js
    assert 'if (section === "bots-expense") return isTenantOwner();' in js
    assert "nav-group-bots-header" in js
    assert "loadExpenseBotSection" in js
    assert "downloadExpenseBotExcel" in js

    assert 'from . import max_expense_bot as expense_bot_mod' in web
    assert '/api/bots/expense/max/webhook/{webhook_path}' in web
    assert '/api/bots/expense/entries/export' in web
    assert "_require_tenant_owner(request)" in web
