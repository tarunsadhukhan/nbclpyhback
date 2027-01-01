"""
Winsome Attendance Process (Bulk): ATTEN rebuilt from daily_attendance. The live check runs against the winsome tenant
DB (needs DB credentials) inside a transaction that is rolled back.

    python -m pytest src/test/test_winsome_atten_bulk.py -q
"""
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from src.hrms import winsomeAttenBulk as ab
from src.hrms.winsomeAttendanceProcess import Row


def _x():
    return SimpleNamespace(entry_time=datetime(2026, 12, 1, 6, 5), created_by=7, attendance_source="M",
                           created_date_time=None, update_date_time=None, updated_by=None)


@pytest.mark.parametrize("shift, hours, idle, work, night, head", [
    ("C", 8, 0, 8, 0.5, 1), ("C", 8, 1, 7, 0, 0.875), ("A1", 5, 0, 5, 0, 0.625), ("A", 8, 8, 0, 0, 0)])
def test_hours(shift, hours, idle, work, night, head):
    out = ab.atten_row(Row(1, "E1", date(2026, 12, 1), shift, "R", hours, idle), _x())
    assert (out["Work_HR"], out["Night_HR"], out["HeadCount"], out["work_type"]) == (work, night, head, "DUTY")
    assert (out["mch1_code"], out["mch2_code"], out["WTime"], out["IsManual"]) == ("-1", "-1", "06:05:00", "Y")


def test_machine_0000_is_no_second_machine():
    r = Row(1, "E1", date(2026, 12, 1), "A", "O", 8, 4, machines=("0000", "LM1"))
    out = ab.atten_row(r, _x())
    assert (out["mch1_code"], out["mch2_code"], out["work_type"]) == ("LM1", "-1", "OT")


@pytest.mark.parametrize("f, t", [(date(2026, 12, 1), date(2026, 12, 15)), (date(2026, 11, 1), date(2026, 11, 15))])
def test_live_rebuild_writes_atten_only_and_repeats(f, t):
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.sql import text

    from src.config.db import get_tenant_engine
    try:
        db = sessionmaker(bind=get_tenant_engine("winsome"))()
        db.execute(text("SELECT 1 FROM ATTEN LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"winsome DB not reachable: {e}")
    k = {"f": f, "t": t}
    daily = text("SELECT * FROM daily_attendance WHERE attendance_date BETWEEN :f AND :t ORDER BY daily_atten_id")
    atten = text("SELECT * FROM ATTEN WHERE WDate BETWEEN :f AND :t ORDER BY WDate, WShift, emp_code, ID")
    outside = text("SELECT COUNT(*), SUM(ID) FROM ATTEN WHERE WDate NOT BETWEEN :f AND :t")
    try:
        entered, others = db.execute(daily, k).fetchall(), db.execute(outside, k).first()
        before = db.execute(atten, k).fetchall()
        first = ab.rebuild_atten_winsome(db, 110, f, t)
        rows = db.execute(atten, k).fetchall()
        done = {(s["wdate"], s["wshift"]) for s in first["shifts"]}
        mine = [r for r in rows if (r.WDate.isoformat(), r.WShift) in done]
        assert len(mine) == first["atten"]["inserted"] > 0
        assert len(rows) == len(before) - first["atten"]["deleted"] + first["atten"]["inserted"]
        assert len({(r.emp_code, r.WDate, r.WShift) for r in mine}) == len(mine)
        for r in mine:
            assert r.Work_HR == max(r.Shift_HR - r.GatePass_HR, 0)
            assert float(r.HeadCount) == pytest.approx(float(r.Work_HR) / 8, abs=0.0006)
            assert float(r.Night_HR) == (0.5 if r.WShift == "C" and r.Work_HR == 8 else 0)
        assert db.execute(daily, k).fetchall() == entered  # daily_attendance is only read
        assert db.execute(outside, k).first() == others
        again = ab.rebuild_atten_winsome(db, 110, f, t)
        assert again["atten"] == {"deleted": len(mine), "inserted": len(mine)}
        assert db.execute(atten, k).fetchall() == rows
    finally:
        db.rollback()
        db.close()
