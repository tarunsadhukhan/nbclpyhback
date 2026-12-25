"""Attendance Fort Night Wise MERGE: workers by department, category, code (as the legacy print)."""
from datetime import date
from unittest.mock import patch

from src.hrms import nbjclAttendanceReports as rep

DAY = date(2026, 12, 1)


def _row(ecode, egroup):
    return {"wdate": DAY, "ecode": ecode, "ename": "A", "work_type": "DUTY", "egroup": egroup,
            "dept_code": "02", "dept_name": "BATCHING", "work_hr": 8.0, "shift_hr": 8.0, "gp_hr": 0.0}


def _codes(report):
    rows = [_row("1", "07 - T-1"), _row("3", "01 - PERMANENT"), _row("2", "02 - SPECIAL")]
    with patch.object(rep, "_attendance", return_value=rows):
        _, out = report(None, 1, DAY, DAY, "")
    return [(r["slno"], r["ecode"]) for r in out if r.get("slno")]


def test_merge_sorts_by_category_then_code():
    assert _codes(rep.fortnight_wise_merge) == [(1, "3"), (2, "2"), (3, "1")]


def test_plain_fortnight_report_keeps_code_order():
    assert _codes(rep.fortnight_wise) == [(1, "1"), (2, "2"), (3, "3")]
