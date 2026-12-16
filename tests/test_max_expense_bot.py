"""Бот затрат (MAX): парсинг сообщений и UI для основного пользователя."""

from decimal import Decimal
from pathlib import Path

from review_processor.max_expense_bot import (
    MAX_KEYBOARD_ROWS,
    build_category_keyboard,
    build_entry_actions_keyboard,
    build_entry_category_keyboard,
    category_button_label,
    format_entry_saved_text,
    parse_allowed_max_user_ids,
    parse_expense_message,
    resolve_message_target,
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


def test_category_button_label_prefers_short_name() -> None:
    assert category_button_label({"name": "Логистика и доставка", "short_name": "Логистика"}) == "Логистика"
    assert category_button_label({"name": "Реклама", "short_name": "  "}) == "Реклама"
    assert category_button_label({"name": "Аренда", "short_name": ""}) == "Аренда"
    assert category_button_label({"name": "", "short_name": ""}) == ""
    assert category_button_label(None) == ""


def test_build_category_keyboard_callback_payload() -> None:
    keyboard = build_category_keyboard(
        42,
        [
            {"id": 7, "name": "Логистика и доставка", "short_name": "Логистика"},
            {"id": 8, "name": "Реклама", "short_name": ""},
            {"id": 9, "name": "Аренда"},
        ],
    )
    assert keyboard[0]["type"] == "inline_keyboard"
    buttons = keyboard[0]["payload"]["buttons"]
    # Two categories per row; odd last category alone; cancel full-width below.
    assert len(buttons[0]) == 2
    assert buttons[0][0]["type"] == "callback"
    assert buttons[0][0]["text"] == "Логистика"
    assert buttons[0][0]["payload"] == "exp:42:7"
    assert buttons[0][1]["text"] == "Реклама"
    assert buttons[0][1]["payload"] == "exp:42:8"
    assert len(buttons[1]) == 1
    assert buttons[1][0]["text"] == "Аренда"
    assert buttons[1][0]["payload"] == "exp:42:9"
    assert len(buttons[-1]) == 1
    assert buttons[-1][0]["text"] == "❌ Отмена"
    assert buttons[-1][0]["payload"] == "exp:42:cancel"
    assert buttons[-1][0].get("intent") == "negative"


def test_build_category_keyboard_respects_max_rows() -> None:
    cats = [{"id": i, "name": f"Cat {i}"} for i in range(1, MAX_KEYBOARD_ROWS * 3)]
    buttons = build_category_keyboard(1, cats)[0]["payload"]["buttons"]
    # One row reserved for cancel; category rows pack 2 buttons each.
    assert len(buttons) == MAX_KEYBOARD_ROWS
    assert buttons[-1][0]["payload"] == "exp:1:cancel"
    assert len(buttons[-1]) == 1
    cat_rows = buttons[:-1]
    assert all(1 <= len(row) <= 2 for row in cat_rows)
    assert sum(len(row) for row in cat_rows) == (MAX_KEYBOARD_ROWS - 1) * 2


def test_build_entry_actions_keyboard_side_by_side() -> None:
    buttons = build_entry_actions_keyboard(15)[0]["payload"]["buttons"]
    assert len(buttons) == 1
    assert len(buttons[0]) == 2
    assert buttons[0][0]["text"] == "✏️ Изменить"
    assert buttons[0][0]["payload"] == "exp:chg:15"
    assert buttons[0][0].get("intent") == "default"
    assert buttons[0][1]["text"] == "❌ Отменить"
    assert buttons[0][1]["payload"] == "exp:del:15"
    assert buttons[0][1].get("intent") == "negative"


def test_build_entry_category_keyboard_and_saved_text() -> None:
    buttons = build_entry_category_keyboard(
        15,
        [
            {"id": 3, "name": "Логистика и доставка", "short_name": "Лог"},
            {"id": 4, "name": "Реклама"},
            {"id": 5, "name": "Аренда", "short_name": "Аренда"},
        ],
    )[0]["payload"]["buttons"]
    assert len(buttons[0]) == 2
    assert buttons[0][0]["text"] == "Лог"
    assert buttons[0][0]["payload"] == "exp:set:15:3"
    assert buttons[0][1]["text"] == "Реклама"
    assert buttons[0][1]["payload"] == "exp:set:15:4"
    assert len(buttons[1]) == 1
    assert buttons[1][0]["text"] == "Аренда"
    assert buttons[1][0]["payload"] == "exp:set:15:5"
    text = format_entry_saved_text(
        {"category_name": "Расходники", "amount": "700", "comment_text": "рот"}
    )
    assert "Записано." in text
    assert "Категория: Расходники" in text
    assert "700" in text
    assert "рот" in text


def test_resolve_message_target_dialog_uses_user_id() -> None:
    assert resolve_message_target(user_id=11, chat_id=99, chat_type="dialog") == {"user_id": 11}
    # Missing chat_type but user present → still user_id (safe for personal bots).
    assert resolve_message_target(user_id=11, chat_id=99, chat_type=None) == {"user_id": 11}


def test_resolve_message_target_group_uses_chat_id() -> None:
    assert resolve_message_target(user_id=11, chat_id=99, chat_type="chat") == {"chat_id": 99}
    assert resolve_message_target(user_id=11, chat_id=99, chat_type="channel") == {"chat_id": 99}


def test_parse_allowed_max_user_ids() -> None:
    assert parse_allowed_max_user_ids("") == []
    assert parse_allowed_max_user_ids("42, 7\n7 99") == [7, 42, 99]
    assert parse_allowed_max_user_ids([10, "10", 3, "x", -1, 0]) == [3, 10]
    assert parse_allowed_max_user_ids("[5, 1]") == [1, 5]


def test_bots_expense_nav_owner_only_ui() -> None:
    html = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
    js = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
    web = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")

    assert 'id="nav-group-bots-header"' in html
    assert 'id="nav-bots-expense"' in html
    assert 'id="section-bots-expense"' in html
    assert "В MAX: сумма и комментарий" not in html
    assert "bots-expense-lead" not in html
    assert "Бот затрат" in html
    assert "expenseBotAnalysisModal" not in html
    assert "expenseBotSettingsModal" in html
    assert 'id="expenseBotAnalysisBtn"' not in html
    assert 'id="expenseBotAnalysisPanel"' in html
    assert 'id="expenseBotAnalysisBody"' in html
    assert "Анализ" in html
    assert 'id="expenseBotExcelDownloadBtn"' in html
    assert 'id="expenseBotAnCategoryChart"' in html
    assert 'id="expenseBotAllowedIds"' in html
    assert "Белый список Max user_id" in html
    assert 'id="expenseBotCategoriesToggleBtn"' in html
    assert 'id="expenseBotCategoriesCount"' in html
    assert "bots-expense-panel-count" in html
    assert 'id="expenseBotCategoriesPanel"' in html
    assert 'id="expenseBotEntriesPanel"' in html
    assert 'id="expenseBotCategoriesBody"' in html
    assert 'id="expenseBotEntriesBody"' in html
    assert 'class="panel bots-expense-panel is-collapsed"' in html
    assert "Порядок" in html
    assert "Название категории" in html
    assert 'id="expenseBotAddCategoryShortName"' in html
    assert 'id="expenseBotAddCategoryModal"' in html
    assert "Добавить категорию" in html
    assert 'src="/static/app.js?v=' in html
    assert 'href="/static/style.css?v=' in html
    # Cache busters change often; pin only that assets are still wired.
    assert '["Дата", "Категория затрат", "Сумма затрат", "Комментарий"]' in web
    assert 'id="expenseBotEntriesPageSizeSelect"' in html
    assert 'id="expenseBotEntriesPrevBtn"' in html
    assert ">10 / стр.</option>" in html
    assert ">50 / стр.</option>" in html
    assert ">100 / стр.</option>" in html

    assert '"bots-expense"' in js
    assert 'if (section === "bots-expense") return isTenantOwner();' in js
    assert "nav-group-bots-header" in js
    assert "loadExpenseBotSection" in js
    assert "_expenseBotSyncCategoriesCount" in js
    assert "function toggleExpenseBotPanel" in js
    assert 'setExpenseBotPanelOpen("categories", false)' in js
    assert 'setExpenseBotPanelOpen("entries", false)' in js
    assert "`Категорий: ${items.length}`" not in js
    assert "openExpenseBotAnalysisModal" not in js
    assert "closeExpenseBotAnalysisModal" not in js
    assert 'setExpenseBotPanelOpen("analysis", true)' in js
    assert "loadExpenseBotAnalysis" in js
    assert "toggleExpenseBotAnalysisCategory" in js
    assert "bots-expense-an-caret" in js
    assert "bots-expense-an-entry-date" in js
    assert "openExpenseBotAddEntryModal" in js
    assert "Добавить запись" in html
    assert 'id="expenseBotAddEntryModal"' in html
    assert '@app.post("/api/bots/expense/entries")' in web
    assert "changeExpenseBotEntriesPage" in js
    assert "changeExpenseBotEntriesPageSize" in js
    assert "EXPENSE_BOT_ENTRIES_PAGE_SIZES" in js
    assert "downloadExpenseBotExcel" in js
    assert "copyExpenseBotEntries" in js
    assert 'id="expenseBotCopyBtn"' in html
    assert "deleteExpenseBotEntry" in js
    assert "_parseExpenseBotAllowedIds" in js
    assert "allowed_max_user_ids" in js
    assert "moveExpenseBotCategory" in js
    assert "updateExpenseBotCategoryField" in js
    assert "toggleExpenseBotCategoriesExpand" in js
    assert "EXPENSE_BOT_CATEGORIES_VISIBLE" in js
    assert "EXPENSE_BOT_CATEGORIES_VISIBLE = 1" in js
    assert "short_name" in js

    css = (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")
    assert ".bots-expense-an-caret" in css
    assert ".bots-expense-an-entry" in css
    assert ".bots-expense-entries-footer" in css

    bot_py = (ROOT / "review_processor" / "max_expense_bot.py").read_text(encoding="utf-8")
    assert 'from . import max_expense_bot as expense_bot_mod' in web
    assert '/api/bots/expense/max/webhook/{webhook_path}' in web
    assert '/api/bots/expense/entries/export' in web
    assert '/api/bots/expense/entries/copy' in web
    assert 'def entries_copy_tsv(' in bot_py
    assert '/api/bots/expense/analytics' in web
    assert "/api/bots/expense/entries/{entry_id}" in web
    assert "page_size" in web
    assert "/api/bots/expense/categories/reorder" in web
    assert "ExpenseBotCategoryUpdateRequest" in web
    assert "short_name" in web
    assert "_require_tenant_owner(request)" in web
    assert "max-expense-webhook-" in web
    assert "reregister_all_webhooks" in web
    assert "resolve_message_target" in bot_py
    assert "is_max_user_allowed" in bot_py
    assert "allowed_max_user_ids_json" in bot_py
    assert "Ваш ID в MAX:" in bot_py
    assert "def reorder_categories(" in bot_py
    assert "def update_category(" in bot_py
    assert "def category_button_label(" in bot_py
    assert "short_name" in bot_py
    assert '"items"' in bot_py or "items_by_cat" in bot_py
    assert "def count_entries(" in bot_py
    assert "OFFSET ?" in bot_py
    assert "def delete_entry(" in bot_py
    assert "def update_entry_category(" in bot_py
    assert "def summarize_entries(" in bot_py
    assert "build_entry_actions_keyboard" in bot_py
    assert "exp:chg:" in bot_py
    assert "exp:del:" in bot_py
    assert "exp:set:" in bot_py
