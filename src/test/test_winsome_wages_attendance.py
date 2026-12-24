"""
Live check that the Winsome wages process takes its attendance directly from daily_attendance (needs DB
credentials). One transaction, rolled back, so nothing is kept.

    python -m pytest src/test/test_winsome_wages_attendance.py -q
"""
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text

from src.config.db import get_tenant_engine
from src.hrms import winsomeWagesProcess as ww

F, T = date(2026, 12, 1), date(2026, 12, 15)


@pytest.fixture()
def db():
    try:
        s = sessionmaker(bind=get_tenant_engine("winsome"))()
        s.execute(text("SELECT 1 FROM daily_attendance LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"winsome DB not reachable: {e}")
    yield s
    s.rollback()
    s.close()


def test_wages_need_no_attendance_process(db):
    db.execute(text("DELETE FROM ATTEN WHERE WDate BETWEEN :f AND :t"), {"f": F, "t": T})
    r = ww.run_winsome_wages(db, 110, "P20261201", 0)
    web = db.execute(text("""SELECT COUNT(DISTINCT eb_id), SUM(working_hours - IFNULL(idle_hours, 0)) FROM daily_attendance
        WHERE branch_id = 110 AND is_active = 1 AND CAST(status_id AS UNSIGNED) = 3
          AND attendance_date BETWEEN :f AND :t"""), {"f": F, "t": T}).one()
    if not web[0]:
        pytest.skip("no web attendance")
    assert r["employees"] > 0 and r["wages_gross"] > 0
    assert db.execute(text("SELECT COUNT(*) FROM ATTEN WHERE WDate BETWEEN :f AND :t"), {"f": F, "t": T}).scalar() == 0
    hrs = db.execute(text("SELECT SUM(Work_HR) FROM _wa")).scalar()
    assert 0 < float(hrs) <= float(web[1])


def test_period_without_attendance_is_refused(db):
    before = db.execute(text("SELECT COUNT(*) FROM PayWages")).scalar()
    db.execute(text("UPDATE daily_attendance SET is_active = 0 WHERE branch_id = 110 AND attendance_date BETWEEN :f AND :t"),
               {"f": F, "t": T})
    with pytest.raises(HTTPException) as e:
        ww.run_winsome_wages(db, 110, "P20261201", 0)
    assert e.value.status_code == 400 and "Daily Attendance" in e.value.detail
    assert db.execute(text("SELECT COUNT(*) FROM PayWages")).scalar() == before


def test_export_returns_every_register_column(db):
    """The register columns are NBJCL's; PayWages lacks some of them (was a 500 on Excel / PDF)."""
    request = SimpleNamespace(query_params={"branch_id": "110", "pcode": "P20261201"})
    rows = ww.winsome_wages_export(request, db, {})["data"]
    if not rows:
        pytest.skip("period not processed")
    assert set(rows[0]) == set(ww.EXPORT_COLUMNS)


def test_full_export_has_every_paywages_column(db):
    request = SimpleNamespace(query_params={"branch_id": "110", "pcode": "P20261201"})
    out = ww.winsome_wages_export_full(request, db, {})
    if not out["data"]:
        pytest.skip("period not processed")
    assert out["columns"][:4] == ["CompCode", "Location", "UnitCode", "WYear"] and out["columns"][-1] == "UserName"
    assert all(len(r) == len(out["columns"]) for r in out["data"])
    assert 0 < out["persons_worked"] <= len({r[out["columns"].index("ECode")] for r in out["data"]})
    assert set(out["date_columns"] + out["datetime_columns"]) <= set(out["columns"])
