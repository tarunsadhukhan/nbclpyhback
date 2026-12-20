"""
Live check of the Winsome Attendance Process against the winsome tenant DB (needs DB credentials): ATTEN is
rebuilt from the approved web attendance (daily_attendance). Runs inside one transaction that is rolled
back, so nothing is kept.

    python -m pytest src/test/test_winsome_attendance_process.py -q
"""
from datetime import date

import pytest
from sqlalchemy.orm import sessionmaker
from sqlalchemy.sql import text

from src.config.db import get_tenant_engine
from src.hrms import winsomeAttendanceProcess as ap

DAY = date(2026, 11, 12)  # a full working day with web attendance and weaving Helpers / Line Sardars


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


def _web(db, d: date, shift: str) -> set[str]:
    """Non-staff workers with approved web attendance in the spell."""
    return {r[0] for r in db.execute(text("""
        SELECT DISTINCT o.emp_code FROM daily_attendance da
        JOIN hrms_ed_official_details o ON o.eb_id = da.eb_id AND o.active = 1
        JOIN spell_mst sp ON sp.spell_id = da.spell_id
        WHERE da.attendance_date = :d AND sp.spell_code = :s AND da.is_active = 1
          AND CAST(da.status_id AS UNSIGNED) = 3
          AND o.emp_code COLLATE utf8mb4_unicode_ci NOT IN (SELECT ECode FROM PayOEMP WHERE Grade = 'STAFF')"""),
        {"d": d, "s": shift})}


def test_atten_is_rebuilt_from_daily_attendance(db):
    web = _web(db, DAY, "A1")
    if not web:
        pytest.skip("no web attendance on the test day")
    n = ap.attn_process(db, DAY, "A1")
    rows = db.execute(text("""SELECT emp_code, entry_id, dept_code, ocp_code, work_type, Shift_HR, Work_HR, HeadCount
                              FROM ATTEN WHERE WDate = :d AND WShift = 'A1'"""), {"d": DAY}).all()
    assert n == len(rows) == len(web)
    assert {r.emp_code for r in rows} == web
    assert all(r.entry_id.startswith("WEB-") for r in rows)
    assert all(r.dept_code and r.ocp_code for r in rows)  # every web designation maps to an ODPT occupation
    assert {r.work_type for r in rows} <= {"DUTY", "OT"}
    assert all(float(r.HeadCount) == pytest.approx(float(r.Work_HR) / 8) for r in rows)


def test_line_sardar_and_helper_keep_their_last_line(db):
    for s in ("A1", "A2", "B1", "B2"):
        ap.attn_process(db, DAY, s)
    rows = db.execute(text("""SELECT Job1_code FROM ATTEN WHERE WDate = :d AND ocp_code IN ('1608', '1609')"""),
                      {"d": DAY}).all()
    if not rows:
        pytest.skip("no weaving Helpers / Line Sardars on the test day")
    with_line = [r for r in rows if r.Job1_code != "-1"]
    assert len(with_line) >= len(rows) * 0.9
    assert all(r.Job1_code.startswith("16LN") for r in with_line)
