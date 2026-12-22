"""Expense bot: analysis entry date + manual add-entry modal."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from review_processor import max_expense_bot as bot

ROOT = Path(__file__).resolve().parents[1]
APP_HTML = (ROOT / "web_templates" / "app.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "web_static" / "app.js").read_text(encoding="utf-8")
STYLE = (ROOT / "web_static" / "style.css").read_text(encoding="utf-8")
WEB_PY = (ROOT / "review_processor" / "web.py").read_text(encoding="utf-8")
BOT_PY = (ROOT / "review_processor" / "max_expense_bot.py").read_text(encoding="utf-8")


def test_analysis_expand_shows_entry_date() -> None:
    assert "bots-expense-an-entry-date" in APP_JS
    assert "bots-expense-an-entry-date" in STYLE
    assert '"created_at": created_s' in BOT_PY or "'created_at': created_s" in BOT_PY
    assert "created_at" in BOT_PY.split("def summarize_entries", 1)[1][:2500]


def test_add_entry_button_and_modal_ui() -> None:
    assert "Добавить запись" in APP_HTML
    assert 'id="expenseBotAddEntryModal"' in APP_HTML
    assert 'id="expenseBotAddEntryDate"' in APP_HTML
    assert 'id="expenseBotAddEntryCategory"' in APP_HTML
    assert 'id="expenseBotAddEntryAmount"' in APP_HTML
    assert 'id="expenseBotAddEntryComment"' in APP_HTML
    body = APP_HTML.split('id="expenseBotEntriesBody"', 1)[1].split(
        'id="expenseBotEntriesInfo"', 1
    )[0]
    assert body.index("Добавить запись") < body.index("Обновить")
    assert "function openExpenseBotAddEntryModal" in APP_JS
    assert "function submitExpenseBotAddEntry" in APP_JS
    assert 'fetch("/api/bots/expense/entries"' in APP_JS


def test_add_category_button_and_modal_ui() -> None:
    assert "Добавить категорию" in APP_HTML
    assert 'id="expenseBotAddCategoryModal"' in APP_HTML
    assert 'id="expenseBotAddCategoryShortName"' in APP_HTML
    assert 'id="expenseBotAddCategoryName"' in APP_HTML
    assert 'id="expenseBotCategoryShortName"' not in APP_HTML
    assert 'id="expenseBotCategoryName"' not in APP_HTML
    cats = APP_HTML.split('id="expenseBotCategoriesPanel"', 1)[1].split(
        'id="expenseBotEntriesPanel"', 1
    )[0]
    assert "Добавить категорию" in cats
    assert cats.index('id="expenseBotCategoriesBody"') < cats.index("Добавить категорию")
    footer = cats.split('id="expenseBotCategoriesToggleWrap"', 1)[1]
    assert footer.index("Добавить категорию") < footer.index(
        'id="expenseBotCategoriesToggleBtn"'
    )
    assert "function openExpenseBotAddCategoryModal" in APP_JS
    assert "function submitExpenseBotAddCategory" in APP_JS
    assert "function closeExpenseBotAddCategoryModal" in APP_JS


def test_expense_panels_actions_inside_body() -> None:
    """Panel action buttons live in the body and hide with the collapsed content."""
    assert 'id="expenseBotCategoriesBody"' in APP_HTML
    assert 'id="expenseBotEntriesBody"' in APP_HTML
    assert 'class="panel bots-expense-panel is-collapsed"' in APP_HTML
    assert "bots-expense-panel-toggle" in STYLE
    assert ".bots-expense-panel-toggle .bots-expense-panel-title" in STYLE
    assert "function toggleExpenseBotPanel" in APP_JS
    assert 'setExpenseBotPanelOpen("categories", false)' in APP_JS
    cats = APP_HTML.split('id="expenseBotCategoriesPanel"', 1)[1].split(
        'id="expenseBotEntriesPanel"', 1
    )[0]
    assert cats.index("bots-expense-panel-caret") < cats.index("bots-expense-panel-title")
    assert cats.index('id="expenseBotCategoriesBody"') < cats.index("Добавить категорию")
    assert 'id="expenseBotCategoriesBody" class="bots-expense-panel-body" hidden' in cats
    entries = APP_HTML.split('id="expenseBotEntriesPanel"', 1)[1].split(
        'id="expenseBotAddEntryModal"', 1
    )[0]
    assert entries.index("bots-expense-panel-caret") < entries.index(
        "bots-expense-panel-title"
    )
    assert entries.index('id="expenseBotEntriesBody"') < entries.index("Добавить запись")
    assert entries.index('id="expenseBotEntriesBody"') < entries.index("Обновить")
    assert 'id="expenseBotEntriesBody" class="bots-expense-panel-body" hidden' in entries


def test_expense_analysis_panel_above_categories_expanded() -> None:
    """Analysis is an inline panel above categories; open by default; no modal/button."""
    assert 'id="expenseBotAnalysisPanel"' in APP_HTML
    assert 'id="expenseBotAnalysisBody"' in APP_HTML
    assert 'id="expenseBotAnalysisBtn"' not in APP_HTML
    assert 'id="expenseBotAnalysisModal"' not in APP_HTML
    assert "openExpenseBotAnalysisModal" not in APP_JS
    assert 'setExpenseBotPanelOpen("analysis", true)' in APP_JS
    stack = APP_HTML.split('class="bots-expense-stack"', 1)[1].split(
        'id="expenseBotSettingsModal"', 1
    )[0]
    assert stack.index('id="expenseBotAnalysisPanel"') < stack.index(
        'id="expenseBotCategoriesPanel"'
    )
    assert stack.index('id="expenseBotCategoriesPanel"') < stack.index(
        'id="expenseBotEntriesPanel"'
    )
    analysis = stack.split('id="expenseBotAnalysisPanel"', 1)[1].split(
        'id="expenseBotCategoriesPanel"', 1
    )[0]
    assert 'is-collapsed' not in analysis.split(">", 1)[0]
    assert 'id="expenseBotAnalysisBody" class="bots-expense-panel-body"' in analysis
    assert " hidden" not in analysis.split('id="expenseBotAnalysisBody"', 1)[1].split(
        ">", 1
    )[0]
    assert 'aria-expanded="true"' in analysis
    assert analysis.index('id="expenseBotAnalysisBody"') < analysis.index("Обновить")
    toolbar = analysis.split('id="expenseBotAnalysisBody"', 1)[0]
    assert "Обновить" not in toolbar


def test_create_entry_api_wired() -> None:
    assert "class ExpenseBotEntryCreateRequest" in WEB_PY
    assert '@app.post("/api/bots/expense/entries")' in WEB_PY
    assert "entry_date" in WEB_PY
    assert "def _parse_entry_created_at(" in BOT_PY


def test_parse_entry_created_at_rejects_future() -> None:
    with pytest.raises(ValueError):
        bot._parse_entry_created_at("2099-01-01")


def test_create_entry_accepts_backdated_day() -> None:
    repo = MagicMock()
    conn = MagicMock()
    repo._connect.return_value.__enter__.return_value = conn
    repo._sql.side_effect = lambda q: q
    created = bot._parse_entry_created_at("2026-11-15")
    conn.execute.return_value.fetchone.return_value = {
        "id": 7,
        "owner_user_id": 1,
        "category_id": 3,
        "category_name": "Реклама",
        "amount": Decimal("100.00"),
        "comment_text": "тест",
        "max_user_id": None,
        "max_user_name": "",
        "created_at": created,
    }
    with patch.object(bot, "ensure_expense_bot_tables"):
        out = bot.create_entry(
            repo,
            owner_user_id=1,
            category_id=3,
            category_name="Реклама",
            amount="100,5",
            comment="тест",
            entry_date="2026-11-15",
        )
    assert out["id"] == 7
    args = conn.execute.call_args[0][1]
    assert args[3] == Decimal("100.50")
    assert args[7] == created
    # Noon MSK on that calendar day.
    assert created.astimezone(ZoneInfo("Europe/Moscow")).hour == 12
    assert created.astimezone(ZoneInfo("Europe/Moscow")).date() == date(2026, 11, 15)


def test_cache_bumps() -> None:
    assert 'href="/static/style.css?v=500"' in APP_HTML
    assert 'src="/static/app.js?v=805"' in APP_HTML


def test_an_donut_hover_shows_category_pct() -> None:
    block = APP_JS.split("function _anDonut(", 1)[1].split(
        "function _anLegend(", 1
    )[0]
    assert "an-donut-center" in block
    assert "an-donut-center-pct" in block
    assert "mouseenter" in block
    assert "an-donut-seg" in STYLE
    assert "an-donut-center-label" in STYLE


def test_expense_action_buttons_match_refresh_style() -> None:
    assert (
        'class="secondary" onclick="openExpenseBotAddCategoryModal()"' in APP_HTML
    )
    assert 'class="secondary" onclick="openExpenseBotAddEntryModal()"' in APP_HTML
    assert (
        'class="secondary hidden" id="expenseBotExcelDownloadBtn"' in APP_HTML
        or 'id="expenseBotExcelDownloadBtn" class="secondary hidden"' in APP_HTML
    )


def test_expense_entries_count_in_title() -> None:
    assert 'id="expenseBotEntriesCount"' in APP_HTML
    assert 'id="expenseBotEntriesTotal"' not in APP_HTML
    assert "function _expenseBotSyncEntriesCount" in APP_JS
    pager = APP_JS.split("function _expenseBotSyncEntriesPager", 1)[1].split(
        "async function loadExpenseBotEntries", 1
    )[0]
    assert "_expenseBotSyncEntriesCount(total)" in pager
    assert "Всего:" not in pager
    title = APP_HTML.split('id="expenseBotEntriesToggle"', 1)[1].split(
        'id="expenseBotEntriesBody"', 1
    )[0]
    assert "Последние записи" in title
    assert 'id="expenseBotEntriesCount"' in title


def test_expense_analysis_export_after_refresh() -> None:
    filters = APP_HTML.split('class="row bots-expense-analysis-filters"', 1)[1].split(
        'id="expenseBotAnalysisInfo"', 1
    )[0]
    assert filters.index("Обновить") < filters.index('id="expenseBotCopyBtn"')
    assert filters.index('id="expenseBotCopyBtn"') < filters.index(
        'id="expenseBotExcelDownloadBtn"'
    )
    assert "bots-expense-analysis-export" not in APP_HTML


def test_expense_entries_no_on_page_count() -> None:
    assert "`На странице: ${items.length}`" not in APP_JS


def test_expense_analysis_no_period_echo() -> None:
    assert '`Период: ${dateFrom' not in APP_JS
    assert "За выбранный период записей нет" in APP_JS


def test_expense_analysis_default_prev_complete_week() -> None:
    assert "function _expenseBotPrevCompleteWeekRange" in APP_JS
    assert "_expenseBotPrevCompleteWeekRange(_expenseBotTodayMskIso())" in APP_JS
    assert "start.setDate(start.getDate() - 30)" not in APP_JS
    # Spot-check Mon–Sun previous-week math in Node (same algorithm as app.js).
    import subprocess

    script = r"""
function range(todayIso) {
  const m = String(todayIso).trim().match(/^(\d{4})-(\d{2})-(\d{2})$/);
  const y = Number(m[1]), mo = Number(m[2]), d = Number(m[3]);
  const utcNoon = Date.UTC(y, mo - 1, d, 12, 0, 0);
  const wd = new Date(utcNoon).getUTCDay();
  const daysFromMonday = wd === 0 ? 6 : wd - 1;
  const currentMonday = new Date(utcNoon);
  currentMonday.setUTCDate(currentMonday.getUTCDate() - daysFromMonday);
  const prevMonday = new Date(currentMonday);
  prevMonday.setUTCDate(prevMonday.getUTCDate() - 7);
  const prevSunday = new Date(currentMonday);
  prevSunday.setUTCDate(prevSunday.getUTCDate() - 1);
  const iso = (dt) => {
    const yy = dt.getUTCFullYear();
    const mm = String(dt.getUTCMonth() + 1).padStart(2, "0");
    const dd = String(dt.getUTCDate()).padStart(2, "0");
    return `${yy}-${mm}-${dd}`;
  };
  return iso(prevMonday) + ".." + iso(prevSunday);
}
const cases = [
  ["2026-03-16", "2026-03-09..2026-03-15"], // Mon
  ["2026-03-17", "2026-03-09..2026-03-15"], // Tue
  ["2026-03-18", "2026-03-09..2026-03-15"], // Wed
  ["2026-03-22", "2026-03-09..2026-03-15"], // Sun — still previous
  ["2026-03-23", "2026-03-16..2026-03-22"], // next Mon — shifts
];
for (const [day, want] of cases) {
  const got = range(day);
  if (got !== want) {
    console.error(day, got, want);
    process.exit(1);
  }
}
"""
    # Fix calendar: Mar 16 2026 is Monday? Check...
    # 2026-03-16 is Monday yes. Mar 22 Sunday, Mar 23 Monday.
    proc = subprocess.run(
        ["node", "-e", script],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_expense_panel_click_toggles_whole_block() -> None:
    assert "function onExpenseBotPanelClick" in APP_JS
    assert "onExpenseBotPanelClick(event, 'analysis')" in APP_HTML
    assert "onExpenseBotPanelClick(event, 'categories')" in APP_HTML
    assert "onExpenseBotPanelClick(event, 'entries')" in APP_HTML
    assert "bots-expense-panel-toolbar bots-expense-panel-toggle" in APP_HTML
    assert "width: 100%" in STYLE.split(
        ".bots-expense-panel-toolbar.bots-expense-panel-toggle {", 1
    )[1].split("}", 1)[0]


def test_expense_analysis_category_rows_no_button_chrome() -> None:
    block = STYLE.split(".bots-expense-an-cat-head {", 1)[1].split(
        ".bots-expense-an-cat-head:hover", 1
    )[0]
    assert "box-shadow: none" in block
    assert "border: 0" in block


def test_expense_analysis_chart_half_legend_half() -> None:
    block = STYLE.split(".bots-expense-analysis-chart-body {", 1)[1].split("}", 1)[0]
    assert "grid-template-columns: 1fr 1fr" in block
    assert ".bots-expense-analysis-chart-body .an-donut" in STYLE


def test_expense_section_title_matches_service_size() -> None:
    assert 'class="section-title bots-expense-title no-margin"' in APP_HTML
    block = STYLE.split(".bots-expense-title {", 1)[1].split("}", 1)[0]
    assert "font-size: 24px" in block
    assert "font-weight: 700" in block
