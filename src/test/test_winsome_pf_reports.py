"""
Live, read-only check of the Winsome Provident Fund reports (src/hrms/winsomereports/provident.py).

    python -m pytest src/test/test_winsome_pf_reports.py -q
"""
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text

from src.config.db import get_tenant_engine
from src.hrms.winsomereports import REPORTS
from src.hrms.winsomereports.provident import REPORTS as PF, _round_off

BRANCH = 110
YEAR = (date(2025, 4, 1), date(2026, 3, 31))
KEYS = [f"{g}/{k}" for g, specs in PF.items() for k in specs]
NR_EMP = "096870"  # took an NR loan in 2025-26


@pytest.fixture(scope="module")
def db():
    try:
        s = sessionmaker(bind=get_tenant_engine("winsome"))()
        s.execute(text("SELECT 1 FROM PayPFTranDTL LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"winsome DB not reachable: {e}")
    yield s
    s.rollback()
    s.close()


def run(db, key, f, t, extra=""):
    return REPORTS[key]["build"](db, BRANCH, f, t, extra)


@pytest.mark.parametrize("key", KEYS)
def test_columns_are_filled_and_empty_period_works(db, key):
    extra = NR_EMP if "PaySlip" in key or "Trans" in key else ""
    cols, rows = run(db, key, *YEAR, extra)
    assert rows
    used = {k for r in rows for k in r}
    assert {c["field"] for c in cols} <= used
    assert len({c["field"] for c in cols}) == len(cols)
    assert run(db, key, date(1990, 1, 1), date(1990, 1, 31))[1] == []
    with pytest.raises(HTTPException):
        REPORTS[key]["build"](db, 1, *YEAR, "")


def test_paid_and_unpaid_make_up_the_register(db):
    p = (date(2020, 4, 1), date(2027, 3, 31))
    whole, paid, unpaid = (run(db, f"providentFundReports/{k}", *p)[1] for k in
                           ("pfSettlementRegister", "pfFinalPaidRegister", "pfFinalUnpaidRegister"))
    assert len(whole) - 1 == (len(paid) - 1) + (len(unpaid) - 1)
    assert whole[-1]["NetPay"] == pytest.approx(paid[-1]["NetPay"] + unpaid[-1]["NetPay"])


def test_yearly_closing_is_the_ledger_closing(db):
    """Every slip closes on the ledger's own CLOSING row, employees with an NR loan included."""
    ledger = {r[0]: (float(r[1]), float(r[2])) for r in db.execute(text(
        "SELECT ECode, SUM(Cumm_PF_EMP), SUM(Cumm_PF_Comp) FROM PayPFTranDTL WHERE P = 8 AND ToDate = '2026-03-31' GROUP BY ECode"))}
    rows, code, n, off = run(db, "providentFundReports/pfPaySlipYearly", *YEAR)[1], None, 0, []
    for r in rows:
        if r.get("lbl") == "CLOSING BALANCE":
            n += 1
            if code in ledger and any(abs(a - b) > 1 for a, b in zip((r["emp"], r["comp"]), ledger[code])):
                off.append((code, r["emp"], r["comp"], ledger[code]))
        elif "grp" in r:
            code = r["grp"].split("   ")[1].split()[0]
    assert n > 3000 and off == []


def test_monthly_slip_adds_up_to_the_yearly_one(db):
    month = run(db, "providentFundReports/pfPaySlipMonthly", *YEAR, NR_EMP)[1][-1]
    year = {r["lbl"]: r for r in run(db, "providentFundReports/pfPaySlipYearly", *YEAR, NR_EMP)[1] if "lbl" in r}
    assert month["OP_PF_EMP"] == year["OPENING BALANCE"]["emp"]
    assert month["PF_EMP"] == year["CONTRIBUTION DURING THE YEAR"]["emp"]
    assert month["NR_PF_EMP"] == year["NR.LOAN TAKEN DURING THE YR."]["emp"] < 0


def test_round_off():
    assert [_round_off(v) for v in (10.5, 10.49, -10.5, 3.0)] == [0.5, -0.49, -0.5, 0.0]
