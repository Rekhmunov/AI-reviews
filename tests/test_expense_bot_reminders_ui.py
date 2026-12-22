"""UI: expense bot keeps its pane and adds a group-reminder section."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")


def test_expense_section_has_logistics_style_picker_and_three_reminder_tabs() -> None:
    section = HTML.split('id="section-bots-expense"', 1)[1].split('id="expenseBotSettingsModal"', 1)[0]
    assert 'id="expenseBotTabSelect"' in section
    assert "Групповые напоминания" in section
    assert 'id="expenseBotExpensesPane"' in section
    assert 'id="expenseBotRemindersPane"' in section
    assert "Разовые" in section
    assert section.find("Разовые") < section.find("Каждый день")
    assert "Каждый день" in section
    assert "Каждую неделю" in section
    assert "Каждый месяц" in section
    assert 'id="expenseBotReminderOnceDate"' in section
    assert "showExpenseBotReminderKind('once')" in HTML
    assert "Добавить напоминание" in section
    assert 'id="expenseBotAnalysisPanel"' in section
    assert "Группы для напоминаний" in HTML
    assert "expenseBotGroupChatId" not in HTML
    assert "addExpenseBotGroupManual" not in HTML
    assert "addExpenseBotGroupManual" not in JS
    assert "Добавить группу" not in HTML.split('id="expenseBotSettingsModal"', 1)[1].split(
        'id="expenseBotAddCategoryModal"', 1
    )[0]
    settings = HTML.split('id="expenseBotSettingsModal"', 1)[1].split('id="expenseBotAddCategoryModal"', 1)[0]
    assert "Разрешите боту групповые чаты" not in settings
    assert "укажите её chat_id" not in settings
    assert "Напоминания уходят только в отмеченные группы" not in settings
    assert "бота сейчас нет в группе" not in JS
    assert "bots-expense-reminder-text" in JS
    css = (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")
    assert ".bots-expense-reminder-text" in css
    assert "white-space: pre-wrap" in css.split(".bots-expense-reminder-text", 1)[1][:180]
    category = HTML.split('id="expenseBotAddCategoryModal"', 1)[1].split('id="expenseBotAddEntryModal"', 1)[0]
    entry = HTML.split('id="expenseBotAddEntryModal"', 1)[1].split('id="section-profile"', 1)[0]
    for block in (settings, category, entry):
        assert "event.target===this" not in block


def test_reminder_tab_defaults_to_expenses() -> None:
    assert 'setExpenseBotTab("expenses")' in JS
    assert "submitExpenseBotReminder" in JS
