"""
Tenant Admin > User Management Portal > Clear Approve (src/common/portal/clear_approve.py).

Stub session answering by SQL substring; no DB.

    python -m pytest src/test/test_portal_clear_approve.py -q
"""

from types import SimpleNamespace as R

import pytest
from fastapi import HTTPException

from src.authorization.utils import verify_password
from src.common.portal import clear_approve as ca

TOKEN = {"user_id": 1}


class _Res:
    def __init__(self, rows, lastrowid=None):
        self._rows = rows
        self.lastrowid = lastrowid

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class FakeDB:
    def __init__(self, **over):
        self.answers = {
            "FROM user_mst WHERE user_id": [R(active=1)],
            "WHERE user_id = :user_id AND active = 1": [],  # active-duplicate check
            "FROM clear_approve WHERE clear_approve_id": [R(user_id=68)],
        }
        self.answers.update(over)
        self.writes = []
        self.committed = False

    def execute(self, stmt, params=None):
        sql = str(stmt)
        if sql.strip().startswith(("UPDATE", "INSERT")):
            self.writes.append((sql, params))
            return _Res([], lastrowid=9)
        for key, rows in self.answers.items():
            if key in sql:
                return _Res(rows)
        raise AssertionError(f"unexpected SQL: {sql[:120]}")

    def commit(self):
        self.committed = True

    def rollback(self):
        pass


def _fails(status, fn, *a):
    with pytest.raises(HTTPException) as e:
        fn(*a)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


def _create(db, user_id=68, password="pass123"):
    return ca.clear_approve_create(ca.ClearApproveCreate(user_id=user_id, password=password), TOKEN, db)


def _update(db, **kw):
    body = ca.ClearApproveUpdate(**{"clear_approve_id": 1, **kw})
    return ca.clear_approve_update(body, TOKEN, db)


class TestCreate:
    def test_creates_hashed(self):
        db = FakeDB()
        assert _create(db)["clear_approve_id"] == 9
        sql, params = db.writes[0]
        assert "INSERT INTO clear_approve" in sql
        assert params["password"] != "pass123" and verify_password("pass123", params["password"])
        assert db.committed

    def test_active_duplicate_rejected(self):
        db = FakeDB(**{"WHERE user_id = :user_id AND active = 1": [R(clear_approve_id=1)]})
        assert "already has an active" in _fails(400, _create, db)
        assert not db.writes

    def test_short_password(self):
        assert "at least" in _fails(400, _create, FakeDB(), 68, "ab")

    def test_unknown_user(self):
        assert "not found" in _fails(400, _create, FakeDB(**{"FROM user_mst WHERE user_id": []}))

    def test_inactive_user(self):
        assert "not active" in _fails(400, _create, FakeDB(**{"FROM user_mst WHERE user_id": [R(active=0)]}))


class TestUpdate:
    def test_deactivate_skips_duplicate_check(self):
        db = FakeDB(**{"WHERE user_id = :user_id AND active = 1": [R(clear_approve_id=2)]})
        _update(db, active=False)
        sql, params = db.writes[0]
        assert params["active"] == 0 and "password" not in params

    def test_reactivate_with_other_active_rejected(self):
        db = FakeDB(**{"WHERE user_id = :user_id AND active = 1": [R(clear_approve_id=2)]})
        assert "already has an active" in _fails(400, _update, db)

    def test_change_password(self):
        db = FakeDB()
        _update(db, password="newpass")
        sql, params = db.writes[0]
        assert "password = :password" in sql and verify_password("newpass", params["password"])

    def test_blank_password_keeps_current(self):
        db = FakeDB()
        _update(db, password="")
        assert "password" not in db.writes[0][1]

    def test_not_found(self):
        db = FakeDB(**{"FROM clear_approve WHERE clear_approve_id": []})
        _fails(404, _update, db)
