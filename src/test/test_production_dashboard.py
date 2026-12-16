"""Productions section dashboard (/api/productionDashboard/summary): fortnights, payload, parameter checks."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from src.production.productionDashboard import (
    STAGES, build_summary, fortnight_end, fortnight_start, fortnights_back, previous_fortnight,
)

TODAY = date(2026, 12, 15)


def _result(rows=()):
    res = MagicMock()
    res.__iter__.return_value = iter([SimpleNamespace(_mapping=r) for r in rows])
    return res


def _trend(fortnight, qty, units=1, entries=1, amount=0, hours=0, lost=0):
    return {"fortnight": fortnight, "entries": entries, "qty": qty, "amount": amount,
            "hours": hours, "lost_hours": lost, "units": units}


def _db(trends=None, details=None):
    """Answers build_summary's queries in order: one trend query per stage, then one detail query each."""
    trends, details = trends or {}, details or {}
    answers = [_result(trends.get(s["key"], ())) for s in STAGES]
    answers += [_result(details.get(s["key"], ())) for s in STAGES]
    db = MagicMock()
    db.execute.side_effect = answers
    return db


def test_fortnight_arithmetic():
    assert fortnight_end(date(2026, 12, 6)) == date(2026, 12, 15)
    assert fortnight_end(date(2026, 2, 20)) == date(2026, 2, 28)
    assert fortnight_start(date(2026, 11, 30)) == date(2026, 11, 16)
    assert fortnight_start(date(2026, 11, 15)) == date(2026, 11, 1)
    assert previous_fortnight(date(2026, 12, 15)) == date(2026, 11, 30)
    assert previous_fortnight(date(2026, 11, 30)) == date(2026, 11, 15)
    assert fortnights_back(date(2026, 12, 15), 3) == [date(2026, 11, 15), date(2026, 11, 30), date(2026, 12, 15)]


def test_default_fortnight_skips_one_lone_early_entry():
    db = _db(trends={
        "weaving": [_trend(date(2026, 12, 15), 36), _trend(date(2026, 11, 30), 900, units=80)],
        "winding": [_trend("2026-11-30", 50000, units=70)],   # string bucket from the driver
        "beaming": [_trend(date(2026, 11, 15), 400000, units=6)],
    })
    out = build_summary(db, [87], None, 6, today=TODAY)

    assert out["fortnight"] == "2026-11-30" and out["fortnight_start"] == "2026-11-16"
    assert out["fortnights"] == ["2026-12-15", "2026-11-30", "2026-11-15"]
    weaving = next(s for s in out["stages"] if s["key"] == "weaving")
    assert weaving["current"]["qty"] == 900.0 and weaving["current"]["units"] == 80
    assert weaving["previous"] is None
    assert len(weaving["trend"]) == 6 and weaving["trend"][-1]["day"] == "2026-12-15"
    beaming = next(s for s in out["stages"] if s["key"] == "beaming")
    assert beaming["current"]["qty"] == 0 and beaming["previous"]["qty"] == 400000.0
    assert beaming["by"] == "machines" and beaming["has_lost_hours"]
    # the trend window reaches one fortnight before the oldest shown one
    window = db.execute.call_args_list[0].args[1]
    assert window["f"] == date(2026, 9, 1) and window["t"] == TODAY


def test_detail_groups_shifts_qualities_and_top_workers():
    rows = [
        {"shift": "A", "quality": "SKG 9.5", "unit_id": 1, "code": "E1", "name": "RAM  ", "qty": 500, "amount": 6, "hours": 15},
        {"shift": "B", "quality": "SKG 9.5", "unit_id": 2, "code": "E2", "name": "SITA", "qty": 300, "amount": 4, "hours": 15},
        {"shift": "A", "quality": "HESS 8", "unit_id": 1, "code": "E1", "name": "RAM  ", "qty": 100, "amount": 1, "hours": 5},
    ]
    out = build_summary(_db(details={"winding": rows}), [87], date(2026, 11, 30), 6, today=TODAY)
    winding = next(s for s in out["stages"] if s["key"] == "winding")

    assert winding["unit"] == "kg"
    assert winding["shifts"] == [{"shift": "A", "qty": 600.0, "entries": 2}, {"shift": "B", "qty": 300.0, "entries": 1}]
    assert winding["qualities"][0] == {"quality": "SKG 9.5", "qty": 800.0, "parts": {"A": 500.0, "B": 300.0}}
    assert winding["quality_count"] == 2
    assert winding["top"][0] == {"code": "E1", "name": "RAM", "qty": 600.0, "hours": 20.0, "amount": 7.0, "entries": 2}


def test_older_fortnight_moves_the_window():
    db = _db()
    out = build_summary(db, [87], date(2025, 11, 15), 6, today=TODAY)
    assert out["fortnight"] == "2025-11-15"
    assert db.execute.call_args_list[0].args[1]["t"] == date(2025, 11, 15)
    detail = db.execute.call_args_list[len(STAGES)].args[1]
    assert detail["f"] == date(2025, 11, 1) and detail["t"] == date(2025, 11, 15)


def test_endpoint_rejects_bad_parameters():
    from src.main import app
    from src.authorization.utils import get_current_user_with_refresh
    from src.config.db import get_tenant_db

    app.dependency_overrides[get_tenant_db] = lambda: MagicMock()
    app.dependency_overrides[get_current_user_with_refresh] = lambda: {"user_id": 1}
    try:
        client = TestClient(app)
        assert client.get("/api/productionDashboard/summary").status_code == 400
        r = client.get("/api/productionDashboard/summary?branch_ids=87&fortnight=30-11-2026")
        assert r.status_code == 400 and "fortnight" in r.json()["detail"]
        assert client.get("/api/productionDashboard/summary?branch_ids=87&periods=x").status_code == 400
    finally:
        app.dependency_overrides.clear()
