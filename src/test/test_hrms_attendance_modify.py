"""
Modify an APPROVED daily attendance record behind the clear_approve password.

Runs on a stub session that answers each query by a substring of its SQL; no DB.

    python -m pytest src/test/test_hrms_attendance_modify.py -q
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from src.authorization.utils import get_password_hash
from src.hrms import attendance as att

TOKEN = {"user_id": 7}
HASH = get_password_hash("secret1")


def _req() -> Request:
    return Request({"type": "http", "method": "PUT", "path": "/", "query_string": b"", "headers": []})


class _Res:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class FakeDB:
    """Answers db.execute by the first matching SQL key; records UPDATE/INSERT params."""

    def __init__(self, **over):
        R = SimpleNamespace
        self.answers = {
            "FROM clear_approve": [R(clear_approve_id=1, password=HASH)],
            "FROM daily_attendance\n                    WHERE daily_atten_id": [R(
                eb_id=11, branch_id=2, attendance_date="2026-12-17", spell_id=3,
                spell_hours=8, working_hours=8, status_id=3)],
            "FROM sub_dept_mst sd\n        JOIN dept_mst": [R(dept_id=40)],
            "FROM designation_mst": [R(x=1)],
            "FROM mech_occu_link": [R(mc_id=101), R(mc_id=102)],
            "FROM vw_leave_dates": [],
            "FROM spell_mst WHERE": [R(working_hours=8)],
            "AS worked": [R(worked=0)],
        }
        self.answers.update(over)
        self.writes = []
        self.committed = False
        self.rolled_back = False

    def execute(self, stmt, params=None):
        sql = str(stmt)
        if sql.strip().startswith(("UPDATE", "INSERT")):
            self.writes.append((sql, params))
            return _Res([])
        for key, rows in self.answers.items():
            if key in sql:
                return _Res(rows)
        raise AssertionError(f"unexpected SQL: {sql[:120]}")

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


BODY = {
    "password": "secret1",
    "attendance_type": "O",
    "idle_hours": 1.5,
    "worked_department_id": 9,
    "worked_designation_id": 55,
    "machine_ids": [101, 102, 101],
    "remarks": " gate pass ",
}


def _modify(monkeypatch, db, body=BODY, token=TOKEN):
    monkeypatch.setattr(att, "parse_json_body", lambda _r: body)
    return att.daily_attendance_modify(1, _req(), MagicMock(), db, token)


def _fails(status, fn, *a, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*a, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


class TestVerify:
    def test_ok(self, monkeypatch):
        monkeypatch.setattr(att, "parse_json_body", lambda _r: {"password": "secret1"})
        res = att.daily_attendance_modify_verify(_req(), MagicMock(), FakeDB(), TOKEN)
        assert res == {"data": {"verified": True}}

    def test_wrong_password(self, monkeypatch):
        monkeypatch.setattr(att, "parse_json_body", lambda _r: {"password": "nope"})
        _fails(403, att.daily_attendance_modify_verify, _req(), MagicMock(), FakeDB(), TOKEN)

    def test_user_not_in_clear_approve(self, monkeypatch):
        monkeypatch.setattr(att, "parse_json_body", lambda _r: {"password": "secret1"})
        db = FakeDB(**{"FROM clear_approve": []})
        _fails(403, att.daily_attendance_modify_verify, _req(), MagicMock(), db, TOKEN)

    def test_plain_text_stored_value_accepted_and_hashed(self, monkeypatch):
        monkeypatch.setattr(att, "parse_json_body", lambda _r: {"password": "secret1"})
        db = FakeDB(**{"FROM clear_approve": [SimpleNamespace(clear_approve_id=4, password="secret1")]})
        att.daily_attendance_modify_verify(_req(), MagicMock(), db, TOKEN)
        sql, params = db.writes[0]
        assert "UPDATE clear_approve" in sql and params["id"] == 4
        assert params["pw"].startswith("$2") and params["pw"] != "secret1"
        assert db.committed

    def test_plain_text_stored_value_wrong_password(self, monkeypatch):
        monkeypatch.setattr(att, "parse_json_body", lambda _r: {"password": "nope"})
        db = FakeDB(**{"FROM clear_approve": [SimpleNamespace(clear_approve_id=4, password="secret1")]})
        _fails(403, att.daily_attendance_modify_verify, _req(), MagicMock(), db, TOKEN)
        assert not db.writes

    def test_empty_password(self, monkeypatch):
        monkeypatch.setattr(att, "parse_json_body", lambda _r: {})
        _fails(403, att.daily_attendance_modify_verify, _req(), MagicMock(), FakeDB(), TOKEN)


class TestModify:
    def test_success_updates_only_allowed_fields(self, monkeypatch):
        db = FakeDB()
        res = _modify(monkeypatch, db)
        assert res["daily_atten_id"] == 1 and db.committed
        sql, params = db.writes[0]
        assert "UPDATE daily_attendance" in sql
        for col in ("spell_id", "working_hours", "status_id", "entry_time", "attendance_date"):
            assert f"{col} " not in sql.split("SET", 1)[1].split("WHERE")[0]
        assert params["attendance_type"] == "O"
        assert params["idle_hours"] == 1.5
        assert params["worked_department_id"] == 9
        assert params["worked_designation_id"] == 55
        assert params["remarks"] == "gate pass"
        assert params["updated_by"] == 7
        # Stamped in IST (now_ist), not server/UTC time.
        from src.common.utils import now_ist
        assert abs((params["now"] - now_ist()).total_seconds()) < 60
        closed = [p for s, p in db.writes if "SET is_active = 0" in s]
        assert closed and closed[0]["updated_by"] == 7
        assert all(p["updated_by"] == 7 for s, p in db.writes
                   if "INSERT INTO daily_ebmc_attendance" in s)
        inserted = [p["mc_id"] for s, p in db.writes if "INSERT INTO daily_ebmc_attendance" in s]
        assert inserted == [101, 102]  # duplicate dropped

    def test_wrong_password_writes_nothing(self, monkeypatch):
        db = FakeDB()
        _fails(403, _modify, monkeypatch, db, {**BODY, "password": "bad"})
        assert not db.writes and not db.committed

    def test_not_approved(self, monkeypatch):
        rec = SimpleNamespace(eb_id=11, branch_id=2, attendance_date="2026-12-17", spell_id=3,
                              spell_hours=8, working_hours=8, status_id=20)
        db = FakeDB(**{"FROM daily_attendance\n                    WHERE daily_atten_id": [rec]})
        assert "approved" in _fails(400, _modify, monkeypatch, db)

    def test_bad_attendance_type(self, monkeypatch):
        assert "type" in _fails(400, _modify, monkeypatch, FakeDB(), {**BODY, "attendance_type": "X"})

    def test_gate_pass_over_working_hours(self, monkeypatch):
        assert "Gate pass" in _fails(400, _modify, monkeypatch, FakeDB(), {**BODY, "idle_hours": 9})

    def test_department_not_in_branch(self, monkeypatch):
        db = FakeDB(**{"FROM sub_dept_mst sd\n        JOIN dept_mst": []})
        assert "department" in _fails(400, _modify, monkeypatch, db)

    def test_designation_not_in_department(self, monkeypatch):
        db = FakeDB(**{"FROM designation_mst": []})
        assert "Designation" in _fails(400, _modify, monkeypatch, db)

    def test_designation_required(self, monkeypatch):
        assert "Designation" in _fails(400, _modify, monkeypatch, FakeDB(),
                                       {**BODY, "worked_designation_id": 0})

    def test_machine_not_linked_to_designation(self, monkeypatch):
        detail = _fails(400, _modify, monkeypatch, FakeDB(), {**BODY, "machine_ids": [101, 999]})
        assert "999" in detail and "101" not in detail

    def test_no_machines_is_fine(self, monkeypatch):
        db = FakeDB()
        _modify(monkeypatch, db, {**BODY, "machine_ids": []})
        assert db.committed

    def test_regular_on_paid_leave_blocked(self, monkeypatch):
        db = FakeDB(**{"FROM vw_leave_dates": [SimpleNamespace(payable="Y")]})
        assert "paid leave" in _fails(400, _modify, monkeypatch, db, {**BODY, "attendance_type": "R"})
