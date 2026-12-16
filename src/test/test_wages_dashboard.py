"""Wages Menus section dashboard (/api/wagesDashboard/summary): period choice, payload, parameter checks."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from src.hrms.wagesDashboard import _breakdown, build_summary, default_period, EARNINGS

TODAY = date(2026, 12, 15)


def _result(rows=(), one=None):
    res = MagicMock()
    res.__iter__.return_value = iter([SimpleNamespace(_mapping=r) for r in rows])
    res.fetchone.return_value = SimpleNamespace(_mapping=one or {})
    return res


def _period(i, code, f, t):
    return {"id": i, "code": code, "name": code, "from_date": f, "to_date": t}


def _tot(code, t, employees, gross, processed=0):
    row = {"code": code, "to_date": t, "employees": employees, "gross": gross, "deductions": gross / 10,
           "net": gross * 0.9, "work_hours": employees * 80, "processed_rows": processed}
    row.update({f"e_{k}": 0 for k, _, _ in EARNINGS})
    row["e_da"] = gross * 0.7
    return row


PERIODS = [
    _period(4, "P20261201", date(2026, 12, 1), date(2026, 12, 15)),
    _period(3, "P20261102", date(2026, 11, 16), date(2026, 11, 30)),
    _period(2, "P20261101", date(2026, 11, 1), date(2026, 11, 15)),
    _period(1, "P20261002", date(2026, 10, 16), date(2026, 10, 31)),
    _period(9, "S20261102", date(2026, 11, 1), date(2026, 11, 30)),
]


def _db(totals, by_dept=(), by_group=()):
    db = MagicMock()
    db.execute.side_effect = [
        _result(PERIODS),
        _result(totals),
        _result(one={"att_rows": 900, "employees": 100, "not_approved": 5}),
        _result(one={"holidays": 1, "processed": 0, "employees": 0}),
        _result(one={"hour": 4, "pf": 0, "npf": 1}),
        _result(by_dept),
        _result(by_group),
    ]
    return db


def test_default_period_skips_a_trial_run_for_a_few_employees():
    totals = [_tot("P20261101", date(2026, 11, 15), 3, 1400, processed=3),
              _tot("P20261002", date(2026, 10, 31), 1300, 9_700_000, processed=1300)]
    out = build_summary(_db(totals, by_dept=[{"dept_code": "05", "dept": "WINDING", "employees": 2,
                                              "gross": 1400, "net": 700}]),
                        [87], None, 6, today=TODAY)

    assert out["period"]["code"] == "P20261002" and out["period"]["status"] == "processed"
    assert out["current"]["employees"] == 1300 and out["previous"] is None
    assert out["checklist"]["attendance"] == {"employees": 100, "rows": 900, "not_approved": 5}
    assert out["checklist"]["holidays"] == {"holidays": 1, "processed": 0, "employees": 0}
    assert [a["lines"] for a in out["checklist"]["adjustments"]] == [4, 0, 1]
    assert [t["code"] for t in out["trend"]] == ["P20261002", "P20261101", "P20261102", "P20261201"]
    assert out["salary"][0]["code"] == "S20261102" and out["salary"][0]["employees"] == 0


def test_explicit_period_and_migrated_status():
    totals = [_tot("P20261101", date(2026, 11, 15), 3, 1400, processed=0),
              _tot("P20261002", date(2026, 10, 31), 1300, 9_700_000, processed=1300)]
    out = build_summary(_db(totals), [87], 2, 6, today=TODAY)
    assert out["period"]["code"] == "P20261101" and out["period"]["status"] == "migrated"
    assert out["previous"]["employees"] == 1300


def test_branch_without_legacy_wages_scope():
    out = build_summary(MagicMock(), [99], None, 6, today=TODAY)
    assert out["available"] is False and "MILL" in out["message"]


def test_default_period_and_breakdown_helpers():
    key = lambda p: (p["code"], p["to_date"])  # noqa: E731
    window = PERIODS[:4]
    totals = {key(p): {"gross": g} for p, g in zip(window, [0, 500, 9000, 10000]) if g}
    assert default_period(window, totals, key)["code"] == "P20261101"
    assert default_period(window, {}, key)["code"] == "P20261201"
    br = _breakdown({"gross": 100, "e_da": 70, "e_basic": 20}, EARNINGS, "e", "gross")
    assert br == [{"key": "da", "label": "DA", "amount": 70.0}, {"key": "basic", "label": "Basic", "amount": 20.0},
                  {"key": "other", "label": "Other", "amount": 10.0}]


def test_endpoint_rejects_bad_parameters():
    from src.main import app
    from src.authorization.utils import get_current_user_with_refresh
    from src.config.db import get_tenant_db

    app.dependency_overrides[get_tenant_db] = lambda: MagicMock()
    app.dependency_overrides[get_current_user_with_refresh] = lambda: {"user_id": 1}
    try:
        client = TestClient(app)
        assert client.get("/api/wagesDashboard/summary").status_code == 400
        assert client.get("/api/wagesDashboard/summary?branch_ids=87&period_id=x").status_code == 400
    finally:
        app.dependency_overrides.clear()
