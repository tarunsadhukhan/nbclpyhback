"""
Live, read-only check of the Winsome STAFF reports (src/hrms/winsomereports/staff.py) against the winsome tenant DB.

    python -m pytest src/test/test_winsome_staff_reports.py -q
"""
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text

from src.config.db import get_tenant_engine
from src.hrms.winsomereports import REPORTS
from src.hrms.winsomereports.staff import REPORTS as STAFF

BRANCH = 110
OCT = date(2026, 10, 31)
KEYS = [f"{g}/{k}" for g, specs in STAFF.items() for k in specs]


@pytest.fixture(scope="module")
def db():
    try:
        s = sessionmaker(bind=get_tenant_engine("winsome"))()
        s.execute(text("SELECT 1 FROM PaySalary LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"winsome DB not reachable: {e}")
    yield s
    s.rollback()
    s.close()


def run(db, key, f, t, extra=""):
    return REPORTS[key]["build"](db, BRANCH, f, t, extra)


def one(db, sql):
    return [float(x or 0) for x in db.execute(text(sql)).one()]


@pytest.mark.parametrize("key", KEYS)
def test_columns_are_filled_and_empty_period_works(db, key):
    cols, rows = run(db, key, date(2023, 4, 1), date(2024, 11, 30))
    assert rows, key
    used = {k for r in rows for k in r}
    assert {c["field"] for c in cols} - used <= {"sign"}
    assert len({c["field"] for c in cols}) == len(cols)
    assert run(db, key, date(1990, 1, 1), date(1990, 1, 31))[1] == []


def test_salary_reports_agree_with_the_processed_salary(db):
    n, gross, ded, net, pf = one(db, "SELECT COUNT(*), SUM(GROSS_EARN), SUM(TOTAL_DED), SUM(NETPAY), SUM(PF_E) "
                                     "FROM PaySalary WHERE PType = 'SALARY' AND EDate = '2026-10-31'")
    sheet = run(db, "staffCheckList/salarySheet", OCT, OCT)[1]
    total = sheet[-1]
    assert sum("EName" in r for r in sheet) == n
    assert (total["GROSS_EARN"], total["TOTAL_DED"], total["NETPAY"]) == pytest.approx((gross, ded, net))
    abstract = run(db, "staffAbstractReport/monthlyAbstract", OCT, OCT)[1][-1]
    assert (abstract["emps"], abstract["GROSS_EARN"], abstract["NETPAY"], abstract["PFCont"]) == pytest.approx((n, gross, net, pf))
    payable = run(db, "staffAbstractReport/pfEsiPayableMonthWise", date(2026, 10, 1), OCT)[1][-1]
    assert payable["PFEmployee"] == pytest.approx(pf)
    slips = run(db, "staffCheckList/salarySlip", OCT, OCT)[1]
    assert len(slips) == n and sum(s["NETPAY"] for s in slips) == pytest.approx(net)


def test_any_day_of_the_month_and_the_sub_group_filter(db):
    key = "staffCheckList/attendanceChecklist"
    whole = run(db, key, OCT, OCT)[1]
    assert run(db, key, date(2026, 10, 5), date(2026, 10, 5))[1] == whole
    parts = [sum("EName" in r for r in run(db, key, OCT, OCT, sg)[1]) for sg in ("STAFF", "SUB-STAFF")]
    assert all(parts) and sum(parts) == sum("EName" in r for r in whole)


def test_bonus(db):
    year = (date(2025, 4, 1), date(2026, 3, 31))
    n, paid, slips = one(db, "SELECT COUNT(*), SUM(PayableBNSAmt), SUM(PayableBNSAmt > 0) "
                             "FROM PayBonusProcessed_STAFF WHERE EDate = '2026-03-31'")
    reg = run(db, "staffBonus/bonusRegister", *year)[1]
    assert sum("EName" in r for r in reg) == n and reg[-1]["PayableBNSAmt"] == pytest.approx(paid)
    assert len(run(db, "staffBonus/bonusSlip", *year)[1]) == slips


def test_loan_checklist_keeps_staff_and_workers_apart(db):
    period = (date(2023, 4, 1), date(2024, 3, 31))
    for key, grade in (("staffCheckList/newLoanChecklist", "STAFF"), ("loanAndAdvances/newLoanCheckList", "MILL-WORKMEN")):
        n, _ = one(db, f"SELECT COUNT(*), 0 FROM PayOLoan WHERE LoanType = 'PFLOAN' AND Grade = '{grade}' "
                       "AND LoanDate BETWEEN '2023-04-01' AND '2024-03-31'")
        assert sum("slno" in r for r in run(db, key, *period)[1]) == n


def test_other_branch_is_refused(db):
    for key in KEYS:
        with pytest.raises(HTTPException):
            REPORTS[key]["build"](db, 1, OCT, OCT, "")
