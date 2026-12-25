"""Order CHZ list: scanned FBS codes for a Moscow day range."""

from __future__ import annotations

import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from review_processor.repository import ReviewRepository
from review_processor import supply_order_chz as order_chz
from review_processor import wb_fbs


def test_list_order_kiz_reads_saved_wb_codes() -> None:
    url = os.environ.get("APP_DB_URL") or "postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot"
    repo = ReviewRepository(url)
    wb_fbs.ensure_wb_fbs_tables(repo)
    user_id = 910077
    code = "0104670172422564215MpGb)qC19x"
    saved = datetime(2026, 12, 25, 9, 15, tzinfo=ZoneInfo("Europe/Moscow"))
    with repo._connect() as conn:
        conn.execute(repo._sql("DELETE FROM wb_fbs_orders WHERE user_id = ?"), (user_id,))
        conn.execute(
            repo._sql(
                """
                INSERT INTO wb_fbs_orders (
                    user_id, source_id, order_id, article, wb_status, supply_id,
                    kiz_codes_json, kiz_saved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """
            ),
            (user_id, 1, 555001, "ART-1", "sold", "WB-GI-1", json.dumps([code]), saved),
        )
    out = order_chz.list_order_kiz(
        repo,
        user_id=user_id,
        date_from="2026-12-25",
        date_to="2026-12-25",
        marketplace="wb",
    )
    assert out["total"] == 1
    row = out["items"][0]
    assert row["order_ref"] == "555001"
    assert row["supply_ref"] == "WB-GI-1"
    assert row["kiz_short"].startswith("010467017242256421")
    empty = order_chz.list_order_kiz(
        repo,
        user_id=user_id,
        date_from="2026-12-24",
        date_to="2026-12-24",
        marketplace="wb",
    )
    assert empty["total"] == 0
    with repo._connect() as conn:
        conn.execute(repo._sql("DELETE FROM wb_fbs_orders WHERE user_id = ?"), (user_id,))


def test_list_order_kiz_reads_ozon_supply() -> None:
    url = "postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot"
    repo = ReviewRepository(url)
    order_chz.ensure_tables(repo)
    user_id = 910079
    code = "0104670172422564215MpGb)qC19y"
    saved = datetime(2026, 12, 25, 11, 5, tzinfo=ZoneInfo("Europe/Moscow"))
    with repo._connect() as conn:
        conn.execute(
            repo._sql("DELETE FROM ozon_fbs_postings WHERE user_id = ?"),
            (user_id,),
        )
        conn.execute(
            repo._sql(
                """
                INSERT INTO ozon_fbs_postings (
                    user_id, source_id, posting_number, status, product_name,
                    offer_id, supply_id, marking_codes_json, marking_saved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """
            ),
            (
                user_id,
                1,
                "123-1",
                "delivering",
                "Гель",
                "OFFER-1",
                "OZ-SUP-1",
                json.dumps([code]),
                saved,
            ),
        )
    out = order_chz.list_order_kiz(
        repo,
        user_id=user_id,
        date_from="2026-12-25",
        date_to="2026-12-25",
        marketplace="ozon",
    )
    assert out["total"] == 1
    row = out["items"][0]
    assert row["order_ref"] == "123-1"
    assert row["supply_ref"] == "OZ-SUP-1"
    assert row["product_name"]
    assert row["scanned_at"]
    with repo._connect() as conn:
        conn.execute(
            repo._sql("DELETE FROM ozon_fbs_postings WHERE user_id = ?"),
            (user_id,),
        )


def test_order_status_is_copied_onto_matching_gtd_kiz() -> None:
    url = "postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot"
    repo = ReviewRepository(url)
    order_chz.ensure_tables(repo)
    user_id = 910078
    code = "0104670172422564215MpGb)qC19x"
    with repo._connect() as conn:
        conn.execute(repo._sql("DELETE FROM supply_gtd_documents WHERE user_id = ?"), (user_id,))
        row = conn.execute(
            repo._sql(
                """
                INSERT INTO supply_gtd_documents (user_id, gtd_number, source_filename)
                VALUES (?, ?, ?)
                RETURNING id
                """
            ),
            (user_id, "GTD-ORDER-SYNC", "sync.xml"),
        ).fetchone()
        gtd_id = int(repo._row_to_dict(row)["id"])
        conn.execute(
            repo._sql(
                """
                INSERT INTO supply_gtd_kiz (user_id, gtd_id, gtd_number, kiz_short, gtin)
                VALUES (?, ?, ?, ?, ?)
                """
            ),
            (user_id, gtd_id, "GTD-ORDER-SYNC", code, "04670172422564"),
        )
    order_chz._upsert_state(
        repo,
        user_id=user_id,
        kiz_short=code,
        cis_status="RETIRED",
        cis_status_kind="withdrawn",
        cis_status_label="Выведен",
        cis_checked_at=datetime(2026, 12, 25, 12, 0, tzinfo=ZoneInfo("Europe/Moscow")),
        last_op="withdraw",
        last_doc_id="doc-1",
        last_op_status="submitted",
    )
    with repo._connect() as conn:
        saved = conn.execute(
            repo._sql(
                """
                SELECT cis_status_kind, cis_status_label, last_doc_id
                FROM supply_gtd_chz_kiz_state
                WHERE user_id = ? AND gtd_id = ? AND kiz_short = ?
                """
            ),
            (user_id, gtd_id, code),
        ).fetchone()
    data = repo._row_to_dict(saved)
    assert data["cis_status_kind"] == "withdrawn"
    assert data["cis_status_label"] == "Выведен"
    assert data["last_doc_id"] == "doc-1"
    with repo._connect() as conn:
        conn.execute(repo._sql("DELETE FROM supply_gtd_documents WHERE user_id = ?"), (user_id,))
        conn.execute(repo._sql("DELETE FROM supply_order_chz_state WHERE user_id = ?"), (user_id,))

