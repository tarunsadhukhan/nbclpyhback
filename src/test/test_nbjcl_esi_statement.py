"""ESI Statement: days come from the live attendance / holiday / leave tables; one flat list as legacy."""
from datetime import date
from unittest.mock import patch

from src.hrms.nbjclreports import pf


class _Row(tuple):
    def __getattr__(self, name):
        return self[("Grade", "ECode", "esi", "ename", "esi_gross", "esi_amt", "esic", "ot_hr").index(name)]


class _Db:
    """Answers each query by the table it reads."""

    def __init__(self, tables):
        self.tables = tables

    def execute(self, sql, params=None):
        if "'STL Leave'" in str(sql):  # staff leave, also read from PayJOLeave but as (ECode, days)
            return []
        return next((rows for name, rows in self.tables.items() if f"FROM {name} " in f"{sql} ".replace("\n", " ")), [])


def test_days_from_live_tables_and_flat_layout():
    d = lambda n: date(2026, 11, n)  # noqa: E731
    db = _Db({
        "paywages": [_Row(("STAFF", "9", "S", "STAFF MAN", 10000, 75, 0, 0)),
                     _Row(("MILL-WORKMEN", "1", "I", "WORKER", 1000.4, 8, 33, 0)),
                     _Row(("MILL-WORKMEN", "2", "J", "CAPPED", 500, 4, 0, 0))],
        "AttendanceReport": [("1", 10), ("2", 29)],
        "PayWHoliday": [("1", d(14))],
        "hrms_holiday_transactions": [("1", d(14)), ("1", d(15))],  # the 14th is in both: counted once
        "leave_transactions": [("1", d(4), d(6)), ("2", d(1), d(3))],
        "PayJOLeave": [("1", d(4), d(6), 3)],
        "PayMAtten": [("9", 26, 1)],
    })
    with patch.object(pf, "_scope", return_value=("C", "L")):
        cols, rows = pf.esi_statement(db, 87, d(1), d(30), "")
    assert [c["headerName"] for c in cols] == [
        "SL", "Grade", "EMPNO", "IPNO", "ECode", "NAME", "No.of Days Worked", "Total Wages", "Employee's Cont.",
        "Employer's Cont."]
    assert [(r["sl"], r["empno"], r["days"], r["wages"], r["emp_c"], r["empr_c"]) for r in rows] == [
        (1, "1", 15, 1000, 8, 33), (2, "2", 30, 500, 4, 0), (3, "9", 26, 10000, 75, 325)]
