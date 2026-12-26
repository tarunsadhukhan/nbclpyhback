"""Outsider Payment Summary: the Total line names the dates that have entries, also when they add up to 0."""
from datetime import date
from unittest.mock import patch

from src.hrms.nbjclreports import outsider


def _entry(day, dept, paid, hrs):
    return {"EffDate": date(2026, 7, day), "DeptCode": "01", "DeptName": dept, "heads": 1,
            "hands": hrs / 8, "work_hr": hrs, "paid": paid}


def test_total_line_names_dates_with_entries():
    rows = [_entry(16, "JUTE", 0, 0), _entry(18, "JUTE", 400, 8)]
    with patch.object(outsider, "_scope"), patch.object(outsider, "_opwg_summary", return_value=rows):
        cols, out = outsider.payment_summary(None, 1, date(2026, 7, 16), date(2026, 7, 18), None)
    paid, hands, hours = out[-3:]
    assert (paid["dept"], paid["entered"]) == ("Total", "d0,d2")
    assert (paid["d1"], paid["d2"], paid["total"]) == (0, 400, 400)
    assert (hands["total"], hours["total"]) == (1, 8)
    # like the legacy print: no column for the 17th, which has no entries
    assert [c["headerName"] for c in cols] == ["DEPARTMENT", "", "16/07/26", "18/07/26", "Total"]


def test_dept_code_wise_prints_paid_and_hands_side_by_side_with_both_totals():
    rows = [_entry(16, "JUTE", 100, 4), _entry(18, "JUTE", 400, 8)]
    with patch.object(outsider, "_scope"), patch.object(outsider, "_opwg_summary", return_value=rows):
        cols, out = outsider.payment_summary_dept(None, 1, date(2026, 7, 16), date(2026, 7, 18), None)
    assert [(c.get("group"), c["headerName"]) for c in cols[2:]] == [
        ("16/07/26", "Paid Amt"), ("16/07/26", "Hands"), ("18/07/26", "Paid Amt"), ("18/07/26", "Hands"),
        ("Total", "Paid Amt"), ("Total", "Hands")]
    assert out[-1] == {"code": "Total", "paid0": 100, "hands0": 0.5, "paid1": 400, "hands1": 1.0,
                       "paid_total": 500, "hands_total": 1.5}
