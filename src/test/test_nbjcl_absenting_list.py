"""Absenting List: the department code is on every worker's row, with a total per department."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.hrms import nbjclAttendanceReports as rep


def _worker(dcode, ecode):
    return SimpleNamespace(dcode=dcode, ecode=ecode, ename="A B", cat="05",
                           last_date=date(2026, 11, 12), fne_date=date(2026, 11, 15))


def test_department_code_on_every_row():
    db = MagicMock()
    db.execute.return_value = [_worker("03", "3"), _worker("02", "2"), _worker("02", "1"), _worker(None, "9")]
    with patch.object(rep, "_card_numbers", return_value={"1": "C1"}):
        _, rows = rep.absenting_list(db, 1, date(2026, 12, 1), date(2026, 12, 15), "")
    assert [(r["grp"], r.get("ecode"), r.get("count")) for r in rows] == [
        ("", "9", None), ("Total", "", 1),
        ("02", "1", None), ("02", "2", None), ("Total", "02", 2),
        ("03", "3", None), ("Total", "03", 1),
        ("Grand Total", None, 4),
    ]
