"""
Live check of Wages Menus > Winsome Salary against the winsome tenant DB (needs DB credentials).
Writes run inside one transaction that is rolled back — nothing is kept.

    python -m pytest src/test/test_winsome_salary.py -q
"""

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text
from starlette.requests import Request

from src.config.db import get_tenant_engine
from src.hrms import winsomeSalaryProcess as w

TOKEN = {"user_id": 4}
BRANCH = 110
# pay columns; the YTD PF columns follow settlements and openings entered after a month was processed
COLS = ("PayableDays, ASSIGNBASIC, BASICAmt, PFGROSS, HRA, NPFAdj, OT_Amt, GROSS_EARN, GROSS_ESI, PF_E, FPF_833, FPF_167, "
        "PF_12, ESI, ESIC, TDSAmt, Advance, HRD, FRent, Chanda, TOTAL_DED, NETSALARY, ROFF, NETPAY")


def _req(**q) -> Request:
    qs = "&".join(f"{k}={v}" for k, v in q.items()).encode()
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": qs, "headers": []})


@pytest.fixture()
def db():
    try:
        s = sessionmaker(bind=get_tenant_engine("winsome"))()
        s.execute(text("SELECT 1 FROM PaySalary LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"winsome DB not reachable: {e}")
    s.commit = s.flush  # keep every write inside the test transaction
    yield s
    s.rollback()
    s.close()


@pytest.fixture()
def run(db, monkeypatch):
    def _post(**body):
        monkeypatch.setattr(w, "parse_json_body", lambda _r: {"branch_id": BRANCH, **body})
        return w.winsome_salary_run(_req(), db, TOKEN)
    return _post


def _fails(status, fn, *args, **kw):
    with pytest.raises(HTTPException) as e:
        fn(*args, **kw)
    assert e.value.status_code == status, e.value.detail
    return e.value.detail


def _rows(db, pcode, sub_group):
    return {r[0]: tuple(r[1:]) for r in db.execute(text(
        f"SELECT ECode, {COLS} FROM PaySalary WHERE PCode = :p AND SubGroup = :s AND PType = 'SALARY'"),
        {"p": pcode, "s": sub_group})}


@pytest.mark.parametrize("sub_group", ["STAFF", "SUB-STAFF"])
def test_same_pay_as_legacy(db, sub_group):
    """S20260902 was processed by legacy and is locked: a re-run gives the same pay to the paisa."""
    legacy = _rows(db, "S20260902", sub_group)
    assert legacy
    out = w.run_winsome_salary(db, BRANCH, "S20260902", sub_group, check_lock=False)
    assert _rows(db, "S20260902", sub_group) == legacy
    assert out["employees"] == len(legacy) and out["no_rate"] == 0


def test_run_replaces_rows_and_locks_earlier_months(db, run):
    out = run(pcode="S20261202", sub_group="SUB-STAFF")
    assert out["message"] == "Staff Salary Processed .."
    first = _rows(db, "S20261202", "SUB-STAFF")
    assert out["data"]["employees"] == len(first) > 0
    assert run(pcode="S20261202", sub_group="SUB-STAFF")["data"] == out["data"]
    assert _rows(db, "S20261202", "SUB-STAFF") == first
    res = w.winsome_salary_result(_req(branch_id=BRANCH, pcode="S20261202", sub_group="SUB-STAFF"), db, TOKEN)["data"]
    assert round(sum(r["net_pay"] for r in res), 2) == out["data"]["net_pay"]
    per = {p["code"]: p for p in w.winsome_salary_setup(_req(branch_id=BRANCH), db, TOKEN)["data"]["periods"]}
    assert per["S20261102"]["locked"] and not per["S20261202"]["locked"]
    assert per["S20261202"]["processed"]["SUB-STAFF"] == len(first)
    assert "locked" in _fails(409, run, pcode="S20261102", sub_group="STAFF")


def test_refused(db, run):
    assert "SubGroup" in _fails(400, run, pcode="S20261202", sub_group="")
    assert "Staff Attendance" in _fails(400, run, pcode="S20261202", sub_group="NOBODY")
    _fails(400, run, pcode="P20261202", sub_group="STAFF")  # a wages period
    _fails(400, run, pcode="S20250302", sub_group="STAFF")  # before April 2025
    _fails(400, run, pcode="S20261202", sub_group="STAFF", branch_id=1)
