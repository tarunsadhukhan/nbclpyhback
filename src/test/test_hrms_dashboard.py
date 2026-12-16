"""HRMS section dashboard (/api/hrmsDashboard/summary): payload assembly and parameter checks."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from src.hrms.hrmsDashboard import _parse_branch_ids, build_summary

DAY = date(2026, 12, 14)


def _rows(*dicts):
    return [SimpleNamespace(_mapping=d) for d in dicts]


def _result(rows=None, scalar=None):
    res = MagicMock()
    res.__iter__.return_value = iter(rows or [])
    res.scalar.return_value = scalar
    return res


def _db(*, latest=None, hands_by_dept=(), by_shift=(), trend=(), active=0, pending=(), on_leave=0):
    """Mock session answering build_summary's queries in order (latest-day lookup only when asked)."""
    answers = []
    if latest is not None:
        answers.append(_result(scalar=latest))
    answers += [
        _result(_rows(*hands_by_dept)),
        _result(_rows(*by_shift)),
        _result(_rows(*trend)),
        _result(scalar=active),
        _result(_rows(*pending)),
        _result(scalar=on_leave),
    ]
    db = MagicMock()
    db.execute.side_effect = answers
    return db


def test_summary_kpis_and_department_breakdown():
    db = _db(
        hands_by_dept=[{"dept": "SPINNING", "active_hands": 60}, {"dept": "WINDING", "active_hands": 40}],
        by_shift=[{"dept": "SPINNING", "shift": "A", "present": 20}, {"dept": "SPINNING", "shift": "B", "present": 15},
                  {"dept": "WINDING", "shift": "A", "present": 25}],
        trend=[{"day": date(2026, 12, 13), "present": 70, "ot_hands": 3, "work_hours": 560.0},
               {"day": DAY, "present": 60, "ot_hands": 5, "work_hours": 480.0}],
        active=100,
        pending=[{"leave_transaction_id": 9, "emp_code": "E1", "name": "A B", "leave_type": "PL",
                  "leave_from_date": date(2026, 12, 20), "leave_to_date": date(2026, 12, 21), "status": 20}],
        on_leave=4,
    )

    out = build_summary(db, [87], DAY, 30)

    assert out["date"] == "2026-12-14"
    assert out["kpis"] == {"active_hands": 100, "present": 60, "attendance_pct": 60.0, "ot_hands": 5,
                           "work_hours": 480.0, "on_leave": 4, "pending_leaves": 1}
    assert out["shifts"] == ["A", "B"]
    # sorted by present, shift columns spread per department
    assert out["by_dept"][0] == {"dept": "SPINNING", "active_hands": 60, "present": 35, "A": 20, "B": 15}
    assert out["by_dept"][1] == {"dept": "WINDING", "active_hands": 40, "present": 25, "A": 25}
    assert out["trend"][-1] == {"day": "2026-12-14", "present": 60, "ot_hands": 5, "work_hours": 480.0}
    assert out["pending_leaves"][0]["leave_from_date"] == "2026-12-20"


def test_summary_defaults_to_latest_attendance_day():
    db = _db(latest=date(2026, 12, 10))
    out = build_summary(db, [87], None, 7)
    assert out["date"] == "2026-12-10"
    # trend window ends on the chosen day
    window = db.execute.call_args_list[1].args[1]
    assert window["f"] == date(2026, 12, 4) and window["t"] == date(2026, 12, 10)


def test_summary_with_no_attendance_has_no_percentage():
    out = build_summary(_db(), [87], DAY, 30)
    assert out["kpis"]["present"] == 0
    assert out["kpis"]["attendance_pct"] is None
    assert out["by_dept"] == [] and out["trend"] == []


def test_branch_ids_parsing():
    assert _parse_branch_ids("87, 4,29") == [87, 4, 29]
    for bad in (None, "", " , ", "x"):
        with pytest.raises(HTTPException) as e:
            _parse_branch_ids(bad)
        assert e.value.status_code == 400
