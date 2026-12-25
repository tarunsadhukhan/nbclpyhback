"""Inactive (active = 0) employees and voucher categories: Voucher attendance only.

Run from the repo root: python -m pytest src/mobileapp/tests/test_voucher_only.py
"""
import sqlite3
from datetime import date

import numpy as np
import pytest
from flask import Flask

from src.mobileapp.src.attendance import attendance as A
from src.mobileapp.src.employees import query as EQ
from src.mobileapp.src.employees.query import ATTENDANCE_ELIGIBLE_SQL, VOUCHER_ONLY_SQL


@pytest.mark.parametrize("active,status,eligible,voucher", [
    (1, 35, 1, 0),                                   # joined
    (0, 39, 1, 1), (0, 41, 1, 1), (0, 42, 1, 1),     # resigned, terminated, retired
    (0, 46, 0, 0), (1, 46, 0, 0),                    # blacklisted
    (1, 42, 1, 0), (1, 39, 1, 0), (1, 41, 1, 0),     # retired etc. but flagged active
    (0, 35, 1, 1), (0, 4, 1, 1), (0, None, 1, 1),    # active = 0, any other status
    (1, 1, 0, 0), (1, 21, 0, 0),                     # open, draft
])
def test_who_is_eligible(active, status, eligible, voucher):
    row = sqlite3.connect(":memory:").execute(
        f"SELECT {ATTENDANCE_ELIGIBLE_SQL}, {VOUCHER_ONLY_SQL} "
        "FROM (SELECT ? AS active, ? AS status_id) p", (active, status)).fetchone()
    assert row == (eligible, voucher)


class _Cursor:
    lastrowid = 77

    def __init__(self, row, log):
        self.row, self.log = row, log

    def execute(self, sql, params=()):
        self.sql = sql
        self.log.append((sql, params))

    def fetchone(self):
        if "INFORMATION_SCHEMA" in self.sql:
            return {"n": 0}
        if self.sql in (A.GET_EMPLOYEE_WITH_DETAILS, A.Q.GET_ATTENDANCE_EB_ID):
            return self.row
        if "vw_leave_dates" in self.sql:
            return {"payable": "N"}                  # on unpaid leave
        if "AS worked" in self.sql:
            return {"worked": 0}
        if "spell_mst" in self.sql:
            return {"working_hours": 8}
        return None

    def fetchall(self):
        return []

    def close(self):
        pass


class _DB:
    def __init__(self, row):
        self.row, self.log = row, []

    def cursor(self, **_):
        return _Cursor(self.row, self.log)

    def commit(self):
        pass

    close = commit


def _call(monkeypatch, method, url, row, body):
    db = _DB(row)
    monkeypatch.setattr(A, "get_db", lambda: db)
    app = Flask(__name__)
    app.register_blueprint(A.attendance_bp)
    res = getattr(app.test_client(), method)(url, json=body)
    return res, db.log


def _mark(monkeypatch, att_type, voucher_only=1, **extra):
    res, log = _call(monkeypatch, "post", "/mark-attendance",
                     {"eb_id": 5, "name": "X", "voucher_only": voucher_only},
                     {"emp_code": "E1", "att_type": att_type, "branch_id": 1, "shift_id": 2,
                      "attendance_date": "2026-12-26", "shift_hours": 8,
                      "working_hours": 8, "idle_hours": 0, **extra})
    saved = [p[3] for s, p in log if s in (A.Q.INSERT_ATTENDANCE, A.Q.INSERT_ATTENDANCE_AT)]
    return res, saved


@pytest.mark.parametrize("t", ["R", "O"])
def test_inactive_regular_and_ot_refused(monkeypatch, t):
    res, saved = _mark(monkeypatch, t)
    assert res.status_code == 400 and "Voucher" in res.get_json()["message"]
    assert saved == []


def test_inactive_voucher_saved_even_on_unpaid_leave(monkeypatch):
    res, saved = _mark(monkeypatch, "C")
    assert res.status_code == 200, res.get_json()
    assert saved == ["C"]


def test_inactive_offline_punch_becomes_voucher(monkeypatch):
    res, saved = _mark(monkeypatch, "R", offline_queued=True)
    assert res.status_code == 200, res.get_json()
    assert saved == ["C"]


def test_joined_employee_keeps_leave_rule(monkeypatch):
    res, saved = _mark(monkeypatch, "C", voucher_only=0)     # unpaid leave: OT only
    assert res.status_code == 400 and saved == []
    res, saved = _mark(monkeypatch, "O", voucher_only=0)
    assert res.status_code == 200 and saved == ["O"]


@pytest.mark.parametrize("stored,new,voucher_only,status", [
    ("C", "R", 1, 400), ("C", "O", 1, 400), ("R", "O", 1, 400),
    ("C", "C", 1, 200), ("R", "R", 1, 200), ("R", "C", 1, 200),
    ("C", "R", 0, 200),
])
def test_edit(monkeypatch, stored, new, voucher_only, status):
    row = {"eb_id": 5, "branch_id": 1, "attendance_date": date(2026, 12, 26), "spell_id": 2,
           "spell_hours": 8, "attendance_type": stored, "voucher_only": voucher_only}
    res, _ = _call(monkeypatch, "put", "/attendance/9", row,
                   {"att_type": new, "working_hours": 8})
    assert res.status_code == status, res.get_json()


def test_face_match_prefers_current_employee(monkeypatch):
    class _FR:
        @staticmethod
        def face_distance(encs, enc):
            return np.linalg.norm(encs - enc, axis=1)
    monkeypatch.setattr(A, "face_recognition", _FR)
    encs = np.array([[0.0, 0.0], [0.01, 0.0], [5.0, 0.0]])
    people = [{"eb_id": 1, "inactive": True},        # old record of the same person
              {"eb_id": 2, "inactive": False},       # rejoined under a new code
              {"eb_id": 3, "inactive": True}]        # left for good
    assert A._match_attendance_face(encs, people, np.array([0.0, 0.0]))[0]["eb_id"] == 2
    assert A._match_attendance_face(encs, people, np.array([5.0, 0.0]))[0]["eb_id"] == 3
    assert A._match_attendance_face(encs, people, np.array([2.5, 0.0]))[0] is None
    assert A._match_attendance_face(encs[2:], people[2:], np.array([5.0, 0.0]))[0]["eb_id"] == 3


@pytest.mark.parametrize("has_column", [True, False])
def test_voucher_category(monkeypatch, has_column):
    """category_mst.vouchers = 1 -> voucher-only but not inactive; a tenant
    without the column is unaffected."""
    monkeypatch.setattr(EQ, "_category_flag", {})

    class _Cur:
        def execute(self, *_):
            pass

        def fetchone(self):
            return {"n": int(has_column)}

    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE category_mst (cata_id INT" + (", vouchers INT)" if has_column else ")"))
    con.execute("INSERT INTO category_mst VALUES " + ("(99, 1), (84, 0)" if has_column else "(99), (84)"))
    sql = EQ.for_tenant(_Cur(), f"SELECT {VOUCHER_ONLY_SQL}, {EQ.INACTIVE_SQL}, {ATTENDANCE_ELIGIBLE_SQL} "
                        "FROM (SELECT 1 AS active, 35 AS status_id) p, (SELECT ? AS catagory_id) o")
    assert con.execute(sql, (99,)).fetchone() == (int(has_column), 0, 1)
    assert con.execute(sql, (84,)).fetchone() == (0, 0, 1)
    assert con.execute(sql, (None,)).fetchone() == (0, 0, 1)


def test_note_names_the_reason():
    assert EQ.voucher_note({"voucher_only": 0}) is None
    assert EQ.voucher_note({"voucher_only": 1, "inactive": 1, "category": "OUTSIDER"}).startswith("Inactive")
    assert EQ.voucher_note({"voucher_only": 1, "inactive": 0, "category": "OUTSIDER"}).startswith("OUTSIDER")
