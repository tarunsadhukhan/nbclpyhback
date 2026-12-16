"""Loan Transactions, Other Menus and Production Masters dashboards: balances, months, payloads, parameters."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from src.hrms import loanDashboard, otherMenusDashboard
from src.masters.mastersDashboard import build_production_masters_summary

TODAY = date(2026, 12, 16)


def _db(*answers):
    db = MagicMock()
    db.execute.side_effect = [[SimpleNamespace(_mapping=r) for r in rows] for rows in answers]
    return db


def test_months_and_month_end_cross_the_year():
    assert loanDashboard.months_back(date(2026, 1, 5), 3) == [date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1)]
    assert otherMenusDashboard.month_end(date(2026, 12, 3)) == date(2026, 12, 31)
    assert otherMenusDashboard.month_end(date(2028, 2, 1)) == date(2028, 2, 29)


def test_pf_balance_rules():
    loans = [
        # not renewed: capital + interest - repayments - every deduction
        {"ecode": "A ", "ename": "OLD", "renewed": None, "cap": 1000, "intr": 100},
        # renewed this year: only the renewal and the deductions since it count
        {"ecode": "B", "ename": "NEW", "renewed": date(2026, 8, 31), "cap": 9000, "intr": 500},
    ]
    out = loanDashboard.pf_balances(
        loans,
        renewals=[{"ecode": "B", "loan_date": date(2026, 8, 31), "cap": 5000}],
        paid=[{"ecode": "A", "edate": date(2022, 3, 31), "paid": 300},
              {"ecode": "B", "edate": "2022-03-31", "paid": 4000}, {"ecode": "B", "edate": date(2026, 9, 15), "paid": 250}],
        repaid=[{"ecode": "A", "repaid": 50}, {"ecode": "B", "repaid": 700}])
    assert {b["ecode"]: b["balance"] for b in out} == {"A": 750.0, "B": 4750.0}


def test_loan_summary():
    db = _db(
        [{"y": 2026, "m": 11, "loan_type": "PFLOAN", "loans": 2, "amount": 1000},
         {"y": 2026, "m": 12, "loan_type": "Advance", "loans": 1, "amount": 200}],
        [{"y": 2026, "m": 11, "pf_loan": 300, "advances": 20}],
        [{"y": 2026, "m": 11, "amount": 80}],
        [{"ecode": "A", "ename": "X", "renewed": None, "cap": 500, "intr": 0},
         {"ecode": "B", "ename": "Y", "renewed": None, "cap": 400, "intr": 0},
         {"ecode": "C", "ename": "OVERPAID", "renewed": None, "cap": 10, "intr": 0}],
        [], [{"ecode": "C", "edate": date(2025, 1, 1), "paid": 60}], [],
        [{"ecode": "A "}],
        [{"pcode": "P1", "to_date": date(2026, 10, 15), "loan_type": "PFINT", "stopped": 7}],
        [], [])
    out = loanDashboard.build_summary(db, [87], 2, today=TODAY)
    k = out["kpis"]
    assert (k["pf_outstanding"], k["pf_borrowers"]) == (900.0, 2)        # the overpaid one doesn't reduce it
    assert (k["pf_outstanding_recent"], k["pf_borrowers_recent"]) == (500.0, 1)
    assert (k["given"], k["loans"], k["recovered_wages"], k["recovered_repaid"]) == (1200.0, 3, 320.0, 80.0)
    assert out["trend"][0]["recovered"] == 400.0 and out["trend"][1]["recovered"] == 0.0
    assert [t["label"] for t in out["by_type"]] == ["PF loan", "Advance"]
    assert out["stops"]["types"] == [{"label": "PF interest", "stopped": 7}] and out["stop_all"] is None
    assert loanDashboard.build_summary(MagicMock(), [1], 2, today=TODAY)["available"] is False


def test_other_menus_defaults_to_latest_month_with_entries():
    db = _db(
        [{"y": 2026, "m": 8, "employees": 39, "units": 100, "amount": 825}],
        [{"kind": "hour", "y": 2026, "m": 11, "entries": 12, "employees": 12, "hours": 129, "amount": -5}],
        [{"kind": "Hours", "fne_date": date(2026, 11, 30), "dept_code": "30", "dept_name": "W ", "shift": "A",
          "entries": 12, "hours": 129, "amount": -5}], [], [], [])
    out = otherMenusDashboard.build_summary(db, [87], None, 6, today=TODAY)
    assert out["month"] == "2026-11-01" and out["latest_electric"] == "2026-08-01"
    assert out["electric"]["employees"] == 0
    assert [a["entries"] for a in out["adjustments"]] == [12, 0, 0]
    assert [t["adjustment_lines"] for t in out["trend"]] == [0, 0, 0, 0, 12, 0]
    assert out["documents"][0]["dept_name"] == "W"
    with pytest.raises(HTTPException) as e:
        otherMenusDashboard.build_summary(_db([], []), [87], date(2020, 1, 1), 6, today=TODAY)
    assert e.value.status_code == 400


def test_production_masters_summary():
    q = {"quality_rate": 0.5, "conv_factor": None, "status_id": 3}
    db = _db(
        [{**q, "quality_id": 1, "quality_code": "01", "quality_desc": "KATTA", "dept_id": 5, "dept": "BEAMING"},
         {**q, "quality_id": 2, "quality_code": "01", "quality_desc": None, "dept_id": 5, "dept": "BEAMING", "quality_rate": 2},
         {**q, "quality_id": 3, "quality_code": "01", "quality_desc": "", "dept_id": None, "dept": None, "quality_rate": 0}],
        [{"stage": "Beaming", "quality_id": 1, "entries": 4, "last_used": date(2026, 11, 30)},
         {"stage": "Press", "quality_id": 1, "entries": 3, "last_used": date(2026, 10, 31)}])
    out = build_production_masters_summary(db, [87], today=TODAY)
    assert out["kpis"] == {"qualities": 3, "used": 1, "not_approved": 0, "no_rate": 1, "no_desc": 2, "no_dept": 1,
                           "duplicate_codes": 1}
    assert out["departments"][0] == {"dept": "BEAMING", "qualities": 2, "used": 1, "no_desc": 1, "min_rate": 0.5, "max_rate": 2.0}
    assert out["most_used"][0]["entries"] == 7 and out["most_used"][0]["last_used"] == "2026-11-30"


def test_endpoints_reject_bad_parameters():
    from src.main import app
    from src.authorization.utils import get_current_user_with_refresh
    from src.config.db import get_tenant_db

    app.dependency_overrides[get_tenant_db] = lambda: MagicMock()
    app.dependency_overrides[get_current_user_with_refresh] = lambda: {"user_id": 1}
    try:
        c = TestClient(app)
        for url in ("/api/loanDashboard/summary", "/api/loanDashboard/summary?branch_ids=87&months=x",
                    "/api/otherMenusDashboard/summary", "/api/otherMenusDashboard/summary?branch_ids=87&month=nov",
                    "/api/mastersDashboard/production_masters"):
            assert c.get(url).status_code == 400, url
    finally:
        app.dependency_overrides.clear()
