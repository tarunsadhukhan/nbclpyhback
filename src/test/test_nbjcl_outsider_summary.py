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
        _, out = outsider.payment_summary(None, 1, date(2026, 7, 16), date(2026, 7, 18), None)
    assert out[-1]["entered"] == "d0,d2"
    assert (out[-1]["d1"], out[-1]["d2"], out[-1]["total"]) == (0, 400, 400)
