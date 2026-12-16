"""Masters and HRMS Master section dashboards (/api/mastersDashboard/*): payload assembly and parameter checks."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from src.masters.mastersDashboard import build_hrms_masters_summary, build_masters_summary

TODAY = date(2026, 12, 15)


def _result(rows=(), scalar=None):
    res = MagicMock()
    res.__iter__.return_value = iter([SimpleNamespace(_mapping=r) for r in rows])
    res.scalar.return_value = scalar
    return res


def _db(*answers):
    db = MagicMock()
    db.execute.side_effect = list(answers)
    return db


def _dept(i, name, sub=1, machines=0, desig=0, working=0):
    return {"dept_id": i, "dept_code": str(i), "dept_desc": name, "sub_depts": sub,
            "machines": machines, "designations": desig, "working": working}


def test_masters_summary_folds_small_machine_types_into_other():
    types = [{"dept": "WEAVING", "machine_type": f"T{i}", "machines": 10 - i, "active": 10 - i} for i in range(8)]
    types.append({"dept": "SPINNING", "machine_type": "T0", "machines": 5, "active": 3})
    db = _db(
        _result([_dept(1, "WEAVING", machines=52, working=40), _dept(2, "SPINNING", sub=0, machines=3, working=60)]),
        _result(types),
        _result(scalar=20),
        _result([{"kind": "Machine", "context": "WEAVING", "changed_on": date(2026, 12, 12), "changes": 20,
                  "first_name": "C001", "last_name": "C066"}]),
    )
    out = build_masters_summary(db, [87], today=TODAY)

    assert out["kpis"] == {"departments": 2, "sub_departments": 1, "machines": 55, "machines_inactive": 2,
                           "machine_types_used": 8, "machine_types": 20, "designations": 0, "empty_departments": 1}
    assert out["machine_type_keys"] == ["T0", "T1", "T2", "T3", "T4", "T5", "Other"]
    weaving = out["machines_by_dept"][0]
    assert weaving["dept"] == "WEAVING" and weaving["parts"]["Other"] == 4 + 3   # T6 + T7
    assert out["departments"][0]["dept_desc"] == "SPINNING"                     # most people working first
    assert out["recent_changes"][0]["changed_on"] == "2026-12-12"


def test_hrms_masters_summary_separates_left_but_active_records():
    db = _db(
        _result([{"status": "JOINED", "status_id": 35, "employees": 600},
                 {"status": "RETIRED", "status_id": 42, "employees": 400}]),
        _result([{"working": 100, "designation": 100, "category": 99, "bank": 98, "pf": 97, "esi": 96,
                  "aadhaar": 20, "mobile": 10, "worker_rate": 95}]),
        _result([{"category": "PERMANENT", "working": 70}, {"category": "CASUAL", "working": 30}]),
        _result([{"month": "2026-12-01", "joined": 2}, {"month": "2026-01-01", "joined": 3}]),
        _result([{"holiday_date": date(2026, 12, 25), "holiday": "X-MAS", "branch_name": "MILL"}]),
        _result(scalar=12),
        _result([{"designations": 5, "categories": 2, "contractors": 0, "leave_types": 8, "grades": 4,
                  "misc_earnings": 1, "attendance_incentives": 1, "winding_incentives": 7, "worker_rates": 95}]),
    )
    out = build_hrms_masters_summary(db, [87], today=TODAY)

    assert out["kpis"] == {"on_record": 600, "working": 100, "left_but_active": 400, "joined_this_year": 5,
                           "joined_last_12m": 5, "holidays_this_year": 12,
                           "next_holiday": {"date": "2026-12-25", "name": "X-MAS"}}
    assert {"key": "aadhaar", "label": "Aadhaar no.", "filled": 20, "of": 100} in out["completeness"]
    assert len(out["joined_by_month"]) == 12
    assert out["joined_by_month"][0] == {"day": "2026-01-01", "joined": 3}
    assert out["joined_by_month"][-1] == {"day": "2026-12-01", "joined": 2}
    assert out["masters"][0] == {"key": "designations", "label": "Designations",
                                 "path": "masters/designationMaster", "count": 5}


def test_endpoints_require_branch_ids():
    from src.main import app
    from src.authorization.utils import get_current_user_with_refresh
    from src.config.db import get_tenant_db

    app.dependency_overrides[get_tenant_db] = lambda: MagicMock()
    app.dependency_overrides[get_current_user_with_refresh] = lambda: {"user_id": 1}
    try:
        client = TestClient(app)
        assert client.get("/api/mastersDashboard/masters").status_code == 400
        assert client.get("/api/mastersDashboard/hrms_masters?branch_ids=x").status_code == 400
    finally:
        app.dependency_overrides.clear()
