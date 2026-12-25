"""Several Chestny Znak sources and owner-INN filtering."""

from __future__ import annotations

from review_processor.repository import ReviewRepository
from review_processor import supply_chz_sources as chz_sources
from review_processor import wb_kiz_circulation as kiz_circ


def _repo() -> ReviewRepository:
    return ReviewRepository("postgresql://feedpilot:feedpilot@127.0.0.1:5432/feedpilot")


def test_legacy_settings_become_default_source() -> None:
    repo = _repo()
    user_id = 910081
    chz_sources.ensure_tables(repo)
    with repo._connect() as conn:
        conn.execute(repo._sql("DELETE FROM supply_chz_sources WHERE user_id = ?"), (user_id,))
        conn.execute(repo._sql("DELETE FROM supply_chz_settings WHERE user_id = ?"), (user_id,))
    kiz_circ.upsert_chz_settings(
        repo,
        user_id=user_id,
        is_enabled=True,
        participant_inn="7701234567",
        product_group="lp",
        kpp="770101001",
        fias_id="fias-1",
    )
    sources = chz_sources.list_sources(repo, user_id=user_id)
    assert len(sources) == 1
    assert sources[0]["is_default"] is True
    assert sources[0]["participant_inn"] == "7701234567"
    settings = kiz_circ.get_chz_settings(repo, user_id=user_id)
    assert settings["participant_inn"] == "7701234567"
    assert settings["product_group"] == "lp"
    with repo._connect() as conn:
        conn.execute(repo._sql("DELETE FROM supply_chz_sources WHERE user_id = ?"), (user_id,))
        conn.execute(repo._sql("DELETE FROM supply_chz_settings WHERE user_id = ?"), (user_id,))


def test_second_source_does_not_replace_default() -> None:
    repo = _repo()
    user_id = 910082
    chz_sources.ensure_tables(repo)
    with repo._connect() as conn:
        conn.execute(repo._sql("DELETE FROM supply_chz_sources WHERE user_id = ?"), (user_id,))
        conn.execute(repo._sql("DELETE FROM supply_chz_settings WHERE user_id = ?"), (user_id,))
    first = chz_sources.save_source(
        repo,
        user_id=user_id,
        name="Первый",
        is_enabled=True,
        participant_inn="7701234567",
        product_group="lp",
        make_default=True,
    )
    second = chz_sources.save_source(
        repo,
        user_id=user_id,
        name="Второй",
        is_enabled=True,
        participant_inn="5001234567",
        product_group="shoes",
    )
    settings = kiz_circ.get_chz_settings(repo, user_id=user_id)
    assert settings["participant_inn"] == "7701234567"
    chosen = chz_sources.settings_for_source(repo, user_id=user_id, source_id=int(second["id"]))
    assert chosen["participant_inn"] == "5001234567"
    assert chosen["product_group"] == "shoes"
    assert chz_sources.owner_matches_source("5001234567", second["participant_inn"])
    assert not chz_sources.owner_matches_source("", second["participant_inn"])
    assert first["id"] != second["id"]
    try:
        chz_sources.save_source(
            repo,
            user_id=user_id,
            name="Без ИНН",
            participant_inn="",
            product_group="lp",
        )
        raise AssertionError("source without INN must be rejected")
    except ValueError as exc:
        assert "ИНН" in str(exc)
    with repo._connect() as conn:
        conn.execute(repo._sql("DELETE FROM supply_chz_sources WHERE user_id = ?"), (user_id,))
        conn.execute(repo._sql("DELETE FROM supply_chz_settings WHERE user_id = ?"), (user_id,))
