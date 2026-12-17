"""
HRMS Attendance Open / Close (hrms/AttendanceOpenClose).

Validation tests run on a mocked session. The live tests run against the nbjcl
tenant DB (skipped without DB access); every write stays inside one transaction
that is rolled back, so nothing is kept.

    python -m pytest src/test/test_hrms_attendance_open_close.py -q
"""

import json
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text
from starlette.requests import Request

from src.config.db import get_tenant_engine
from src.hrms import attendance as att

TOKEN = {"user_id": 1}


def _get(**q) -> Request:
    qs = "&".join(f"{k}={v}" for k, v in q.items()).encode()
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": qs, "headers": []})


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


def _post(monkeypatch, db, body):
    monkeypatch.setattr(att, "parse_json_body", lambda _r: body)
    return att.attendance_open_close(_get(), MagicMock(), db, TOKEN)


BASE = {"branch_id": 1, "attendance_date": "2026-12-17", "spell_id": 1, "spell_name": "A"}


# ─── Validation (no DB) ─────────────────────────────────────────────


class TestValidation:
    def test_status_needs_branch_and_date(self):
        assert "required" in _fails(400, att.attendance_open_close_status, _get(branch_id=1), MagicMock(), MagicMock(), TOKEN)

    def test_spell_required(self, monkeypatch):
        body = {**BASE, "spell_id": None, "worked_department_id": 5, "action": "close"}
        assert "spell_id" in _fails(400, _post, monkeypatch, MagicMock(), body)

    def test_bad_action(self, monkeypatch):
        body = {**BASE, "worked_department_id": 5, "action": "toggle"}
        assert "action" in _fails(400, _post, monkeypatch, MagicMock(), body)

    def test_bad_department(self, monkeypatch):
        body = {**BASE, "worked_department_id": "x", "action": "close"}
        assert "worked_department_id" in _fails(400, _post, monkeypatch, MagicMock(), body)

    def test_open_all_departments_refused(self, monkeypatch):
        body = {**BASE, "worked_department_id": "all", "action": "open", "password": "x"}
        assert "one department" in _fails(400, _post, monkeypatch, MagicMock(), body)

    def test_open_wrong_password(self, monkeypatch):
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = MagicMock(password="secret")
        body = {**BASE, "worked_department_id": 5, "action": "open", "password": "nope"}
        _fails(401, _post, monkeypatch, db, body)

    def test_close_all_needs_no_password(self, monkeypatch):
        db = MagicMock()
        db.execute.return_value.rowcount = 7
        body = {**BASE, "worked_department_id": "all", "action": "close"}
        out = _post(monkeypatch, db, body)
        assert out["updated"] == 7
        params = db.execute.call_args.args[1]
        assert params["worked_department_id"] == 0
        assert params["from_status"] == att.STATUS_OPEN and params["to_status"] == "3"
        assert params["enforce_open_window"] == 0
        db.commit.assert_called_once()

    def test_open_blocked_by_window(self, monkeypatch):
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = MagicMock(password="secret")
        db.execute.return_value.rowcount = 0
        db.execute.return_value.scalar.return_value = 4
        body = {**BASE, "worked_department_id": 5, "action": "open", "password": "secret"}
        assert "96 hours" in _fails(400, _post, monkeypatch, db, body)
        db.commit.assert_not_called()


# ─── Live (nbjcl) ───────────────────────────────────────────────────


@pytest.fixture()
def db():
    try:
        s = sessionmaker(bind=get_tenant_engine("nbjcl"))()
        s.execute(text("SELECT 1 FROM attendance_open_close_password LIMIT 1"))
        s.rollback()
    except Exception as e:  # no DB access here
        pytest.skip(f"nbjcl DB not reachable: {e}")
    real_rollback = s.rollback
    s.commit = s.flush  # keep every write inside the test transaction
    s.rollback = lambda: None
    yield s
    real_rollback()
    s.close()


@pytest.fixture()
def fresh_slice(db):
    """A closed (branch, date, spell, department) slice created within the open window."""
    row = db.execute(text(f"""
        SELECT da.branch_id, da.attendance_date, da.spell_id, da.worked_department_id, COUNT(*) AS n
        FROM daily_attendance da
        WHERE da.is_active = 1 AND da.status_id = '3' AND da.spell_id IS NOT NULL
          AND da.worked_department_id IS NOT NULL AND {att.ATT_NOT_BIO_SQL}
          AND da.created_date_time >= NOW() - INTERVAL 48 HOUR
        GROUP BY 1, 2, 3, 4
        ORDER BY n
        LIMIT 1
    """)).fetchone()
    if not row:
        pytest.skip("no recent closed attendance in nbjcl")
    return row


class TestLive:
    def test_status_lists_the_slice(self, db, fresh_slice):
        out = att.attendance_open_close_status(
            _get(branch_id=fresh_slice.branch_id, attendance_date=fresh_slice.attendance_date),
            MagicMock(), db, TOKEN,
        )["data"]
        json.dumps(out)  # serialisable
        hit = [r for r in out if r["spell_id"] == fresh_slice.spell_id and r["dept_id"] == fresh_slice.worked_department_id]
        assert hit and hit[0]["status"] == "Close"

    def test_open_then_close(self, db, fresh_slice, monkeypatch):
        password = db.execute(text("SELECT password FROM attendance_open_close_password ORDER BY id LIMIT 1")).scalar()
        body = {
            "branch_id": fresh_slice.branch_id,
            "attendance_date": str(fresh_slice.attendance_date),
            "spell_id": fresh_slice.spell_id,
            "worked_department_id": fresh_slice.worked_department_id,
        }
        opened = _post(monkeypatch, db, {**body, "action": "open", "password": password})
        assert opened["updated"] == fresh_slice.n

        status = att.attendance_open_close_status(
            _get(branch_id=fresh_slice.branch_id, attendance_date=fresh_slice.attendance_date),
            MagicMock(), db, TOKEN,
        )["data"]
        hit = [r for r in status if r["spell_id"] == fresh_slice.spell_id and r["dept_id"] == fresh_slice.worked_department_id]
        assert hit[0]["status"] == "Open"

        closed = _post(monkeypatch, db, {**body, "action": "close"})
        assert closed["updated"] == fresh_slice.n
