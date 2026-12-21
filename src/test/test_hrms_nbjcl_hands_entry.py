"""HRMS > Daily Hands Entry (/api/nbjclHandsEntry/entry): load and save of the hands typed for the staff
rows of Daily Shift Wise Hands."""
from types import SimpleNamespace as Row
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from src.authorization.utils import get_current_user_with_refresh
from src.config.db import get_tenant_db
from src.main import app

client = TestClient(app)
URL = "/api/nbjclHandsEntry/entry"

ENTRY_ROWS = [Row(row_id=14, row_name="201 - CLERK", total_label="Sub Total :"),
              Row(row_id=21, row_name="303 - Cont.Labour (P/Rated)", total_label=None)]
CATA = [Row(cata_id=84, abbr="PR.", col_order=10, row_id=None), Row(cata_id=86, abbr="PF", col_order=20, row_id=None),
        Row(cata_id=99, abbr="K", col_order=90, row_id=None), Row(cata_id=100, abbr=None, col_order=None, row_id=21)]
V_COL = [Row(abbr="V", col_order=50)]
SAVED = [Row(row_id=14, shift_name="A", abbr="V", hands=7.5)]


def _session(entry_rows=ENTRY_ROWS):
    """Answers each statement by its SQL; records every execute call."""
    db = MagicMock()

    def execute(stmt, params=None):
        sql = str(stmt)
        res = MagicMock()
        if "manual_entry = 1" in sql:
            data = entry_rows
        elif "hands_complement_cata_map" in sql:
            data = CATA
        elif "hands_complement_manual_col" in sql:
            data = V_COL
        elif "FROM hands_complement_manual" in sql and sql.lstrip().startswith("SELECT"):
            data = SAVED
        else:
            data = []
        res.fetchall.return_value = data
        return res

    db.execute.side_effect = execute
    app.dependency_overrides[get_tenant_db] = lambda: db
    app.dependency_overrides[get_current_user_with_refresh] = lambda: {"user_id": 1}
    return db


@pytest.fixture(autouse=True)
def _clear():
    yield
    app.dependency_overrides = {}


def _inserts(db) -> list[dict]:
    return [c.args[1] for c in db.execute.call_args_list if str(c.args[0]).lstrip().startswith("INSERT")]


def test_load_gives_staff_rows_columns_in_order_and_saved_values():
    _session()
    res = client.get(URL, params={"branch_id": 87, "date": "2026-12-17"})
    assert res.status_code == 200
    data = res.json()["data"]
    assert [r["row_name"] for r in data["rows"]] == ["201 - CLERK", "303 - Cont.Labour (P/Rated)"]
    assert data["columns"] == ["PR.", "PF", "V", "K"]
    assert data["shifts"] == ["A", "B", "C"]
    assert data["values"] == [{"row_id": 14, "shift": "A", "abbr": "V", "hands": 7.5}]


@pytest.mark.parametrize("params", [{"date": "2026-12-17"}, {"branch_id": 87}, {"branch_id": 87, "date": "17-12-2026"}])
def test_load_needs_branch_and_iso_date(params):
    _session()
    assert client.get(URL, params=params).status_code == 400


def test_load_refuses_branch_without_entry_rows():
    _session(entry_rows=[])
    res = client.get(URL, params={"branch_id": 5, "date": "2026-12-17"})
    assert res.status_code == 400 and "not set up" in res.json()["detail"]


def test_save_replaces_the_day_and_skips_blanks():
    db = _session()
    res = client.post(URL, json={"branch_id": 87, "date": "2026-12-17", "values": [
        {"row_id": 14, "shift": "A", "abbr": "PR.", "hands": 2},
        {"row_id": 14, "shift": "A", "abbr": "V", "hands": "7.5"},
        {"row_id": 21, "shift": "C", "abbr": "K", "hands": 0},          # zero: not stored
        {"row_id": 21, "shift": "B", "abbr": "PF", "hands": None},      # blank: not stored
    ]})
    assert res.status_code == 200 and res.json()["data"]["saved"] == 2
    sqls = [str(c.args[0]) for c in db.execute.call_args_list]
    assert any(s.lstrip().startswith("DELETE FROM hands_complement_manual") for s in sqls)
    assert [(i["row_id"], i["shift"], i["abbr"], i["hands"]) for i in _inserts(db)] == [(14, "A", "PR.", 2.0), (14, "A", "V", 7.5)]
    db.commit.assert_called_once()


@pytest.mark.parametrize("value, detail", [
    ({"row_id": 1, "shift": "A", "abbr": "PR.", "hands": 1}, "not open for entry"),     # a mill row
    ({"row_id": 14, "shift": "G", "abbr": "PR.", "hands": 1}, "Unknown shift"),
    ({"row_id": 14, "shift": "A", "abbr": "XX", "hands": 1}, "Unknown shift"),
    ({"row_id": 14, "shift": "A", "abbr": "PR.", "hands": -1}, "between 0"),
    ({"row_id": 14, "shift": "A", "abbr": "PR.", "hands": "abc"}, "number of hands"),
])
def test_save_refuses_bad_values_and_writes_nothing(value, detail):
    db = _session()
    res = client.post(URL, json={"branch_id": 87, "date": "2026-12-17", "values": [value]})
    assert res.status_code == 400 and detail in res.json()["detail"]
    assert not _inserts(db)
    db.commit.assert_not_called()
