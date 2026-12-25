"""Decision journal filters: dates, campaign name/number, sources."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from review_processor import ads_autopilot as ap
from review_processor import ads_sources, ads_wb
from review_processor.repository import ReviewRepository

MSK = ZoneInfo("Europe/Moscow")
DB = "postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot"


def test_list_log_filters_by_date_name_number_and_source() -> None:
    repo = ReviewRepository(DB)
    ads_wb.ensure_ads_campaign_tables(repo)
    ads_sources.ensure_ads_tables(repo)
    ap.ensure_autopilot_tables(repo)
    now = datetime(2026, 12, 25, 12, 0, tzinfo=MSK)
    with repo._connect() as conn:
        source_a = conn.execute(
            repo._sql(
                """
                INSERT INTO ads_sources (
                    user_id, marketplace, account_name, api_url, api_key_encrypted,
                    created_at, updated_at
                ) VALUES (1, 'wb', 'Кабинет А', '', '', ?, ?)
                RETURNING id
                """
            ),
            (now, now),
        ).fetchone()
        source_b = conn.execute(
            repo._sql(
                """
                INSERT INTO ads_sources (
                    user_id, marketplace, account_name, api_url, api_key_encrypted,
                    created_at, updated_at
                ) VALUES (1, 'wb', 'Кабинет Б', '', '', ?, ?)
                RETURNING id
                """
            ),
            (now, now),
        ).fetchone()
        source_a_id = int(repo._row_to_dict(source_a)["id"])
        source_b_id = int(repo._row_to_dict(source_b)["id"])
        for source_id, advert_id, name in (
            (source_a_id, 91001, "Летняя кампания журналфильтр"),
            (source_b_id, 91002, "Зимняя кампания"),
        ):
            conn.execute(
                repo._sql(
                    """
                    INSERT INTO ads_campaigns (
                        user_id, source_id, advert_id, name, created_at, updated_at
                    ) VALUES (1, ?, ?, ?, ?, ?)
                    """
                ),
                (source_id, advert_id, name, now, now),
            )
        rows = (
            (source_a_id, 91001, datetime(2026, 12, 24, 10, 0, tzinfo=MSK)),
            (source_a_id, 91001, datetime(2026, 12, 25, 10, 0, tzinfo=MSK)),
            (source_b_id, 91002, datetime(2026, 12, 25, 11, 0, tzinfo=MSK)),
        )
        for source_id, advert_id, created in rows:
            conn.execute(
                repo._sql(
                    """
                    INSERT INTO ads_autopilot_log (
                        user_id, source_id, advert_id, action, reason, created_at
                    ) VALUES (1, ?, ?, 'hold', 'без изменений', ?)
                    """
                ),
                (source_id, advert_id, created),
            )
    try:
        by_date = ap.list_log(
            repo,
            user_id=1,
            source_ids=[source_a_id, source_b_id],
            date_from="2026-12-25",
            date_to="2026-12-25",
            limit=20,
        )
        assert {row["advert_id"] for row in by_date} == {91001, 91002}

        by_name = ap.list_log(repo, user_id=1, query="журналфильтр", limit=20)
        assert [row["advert_id"] for row in by_name] == [91001, 91001]
        assert by_name[0]["campaign_name"] == "Летняя кампания журналфильтр"

        by_number = ap.list_log(repo, user_id=1, query="91002", limit=20)
        assert [row["advert_id"] for row in by_number] == [91002]

        by_source = ap.list_log(repo, user_id=1, source_ids=[source_b_id], limit=20)
        assert {row["advert_id"] for row in by_source} == {91002}
        assert by_source[0]["source_name"] == "Кабинет Б"
    finally:
        with repo._connect() as conn:
            conn.execute(
                repo._sql("DELETE FROM ads_autopilot_log WHERE advert_id IN (91001, 91002)")
            )
            conn.execute(
                repo._sql("DELETE FROM ads_campaigns WHERE advert_id IN (91001, 91002)")
            )
            conn.execute(
                repo._sql("DELETE FROM ads_sources WHERE id IN (?, ?)"),
                (source_a_id, source_b_id),
            )
