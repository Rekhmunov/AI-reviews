"""WB FBS local supply rename (name_custom survives sync)."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from review_processor import wb_fbs


class _FakeConn:
    def __init__(self, repo: "_FakeRepo"):
        self.repo = repo

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        sql_s = str(sql)
        repo = self.repo
        if "SELECT supply_id, name, done, name_custom" in sql_s:
            row = repo.supply
            if row is None:
                return _Cur([])
            return _Cur([row])
        if "SELECT 1 FROM wb_fbs_supplies" in sql_s and "name = ?" in sql_s:
            name = params[-1] if params else None
            sid = params[2] if len(params) > 2 else None
            for other in repo.open_names:
                if other["supply_id"] != sid and other["name"] == name:
                    return _Cur([{"ok": 1}])
            return _Cur([])
        if "UPDATE wb_fbs_supplies" in sql_s and "name_custom" in sql_s:
            repo.updates.append((sql_s, tuple(params)))
            if repo.supply is not None:
                repo.supply = {
                    **repo.supply,
                    "name": params[0],
                    "name_custom": True,
                }
            return _Cur()
        return _Cur()


class _Cur:
    def __init__(self, rows=None):
        self._rows = rows or []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeRepo:
    def __init__(self, supply: dict | None, open_names: list[dict] | None = None):
        self.supply = supply
        self.open_names = list(open_names or [])
        self.updates: list[tuple] = []

    def _sql(self, q: str) -> str:
        return q

    def _row_to_dict(self, r):
        return dict(r)

    def _bool_db(self, v: bool):
        return bool(v)

    def _connect(self):
        return _FakeConn(self)


class RenameLocalSupplyTests(unittest.TestCase):
    def test_rename_sets_name_and_custom_flag(self) -> None:
        repo = _FakeRepo(
            {
                "supply_id": "WB-1",
                "name": "Старое",
                "done": False,
                "name_custom": False,
            }
        )
        with patch.object(wb_fbs, "ensure_wb_fbs_tables"):
            out = wb_fbs.rename_local_supply(
                repo,
                user_id=1,
                source_id=7,
                supply_id="WB-1",
                name="Новое имя",
            )
        self.assertTrue(out["ok"])
        self.assertEqual(out["name"], "Новое имя")
        self.assertTrue(out["name_custom"])
        self.assertEqual(len(repo.updates), 1)
        self.assertEqual(repo.updates[0][1][0], "Новое имя")

    def test_rename_noop_same_name(self) -> None:
        repo = _FakeRepo(
            {
                "supply_id": "WB-1",
                "name": "То же",
                "done": False,
                "name_custom": True,
            }
        )
        with patch.object(wb_fbs, "ensure_wb_fbs_tables"):
            out = wb_fbs.rename_local_supply(
                repo,
                user_id=1,
                source_id=7,
                supply_id="WB-1",
                name="То же",
            )
        self.assertTrue(out["ok"])
        self.assertEqual(out["name"], "То же")
        self.assertTrue(out["name_custom"])
        self.assertEqual(repo.updates, [])

    def test_rename_rejects_duplicate_open_name(self) -> None:
        repo = _FakeRepo(
            {
                "supply_id": "WB-1",
                "name": "Старое",
                "done": False,
                "name_custom": False,
            },
            open_names=[{"supply_id": "WB-2", "name": "Занято"}],
        )
        with patch.object(wb_fbs, "ensure_wb_fbs_tables"):
            with self.assertRaises(ValueError):
                wb_fbs.rename_local_supply(
                    repo,
                    user_id=1,
                    source_id=7,
                    supply_id="WB-1",
                    name="Занято",
                )

    def test_rename_rejects_done_supply(self) -> None:
        repo = _FakeRepo(
            {
                "supply_id": "WB-1",
                "name": "Закрытая",
                "done": True,
                "name_custom": False,
            }
        )
        with patch.object(wb_fbs, "ensure_wb_fbs_tables"):
            with self.assertRaises(RuntimeError):
                wb_fbs.rename_local_supply(
                    repo,
                    user_id=1,
                    source_id=7,
                    supply_id="WB-1",
                    name="Новое",
                )

    def test_upsert_sql_preserves_custom_name(self) -> None:
        import inspect

        src_txt = inspect.getsource(wb_fbs.upsert_supply)
        self.assertIn("WHEN wb_fbs_supplies.name_custom THEN wb_fbs_supplies.name", src_txt)
        self.assertIn("ELSE EXCLUDED.name", src_txt)


def test_name_custom_column_migration_present() -> None:
    import inspect

    src = inspect.getsource(wb_fbs.ensure_wb_fbs_tables)
    assert src.count("name_custom") >= 2
