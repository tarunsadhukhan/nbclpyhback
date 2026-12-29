"""
Winsome Attendance Process: the legacy rules on daily_attendance rows (no DB), plus one live check against the
winsome tenant DB (needs DB credentials) inside a transaction that is rolled back, so nothing is kept.

    python -m pytest src/test/test_winsome_attendance_process.py -q
"""
from collections import defaultdict
from datetime import date, timedelta

import pytest

from src.hrms import winsomeAttendanceProcess as ap

DAY = date(2026, 11, 12)
SHIFTS = {"A1": "A", "A2": "A", "B1": "B", "B2": "B", "C": "C", "G1": "G", "G2": "G"}


def _row(shift="A1", d=DAY, **k):
    return ap.Row(**{"id": 1, "ecode": "E1", "wdate": d, "shift": shift, "type": "R", "working": 8, "idle": 0, **k})


def _days(*rows):
    out = defaultdict(list)
    for r in rows:
        out[r.wdate].append(r)
    return out


def _masters(**k):
    return ap.Masters(**{"grade": {"E1": "MILL-WORKMEN"}, "main_shift": SHIFTS, **k})


def test_plain_duty_is_untouched():
    r = _row(remarks="late")
    ap.apply_rules(_days(r), DAY, "A1", _masters())
    assert (r.type, r.idle, ap._remarks(r)) == ("R", 0, "late")


@pytest.mark.parametrize("masters, reason", [
    ({"egroup": {"E1": "OUTSIDER"}}, "Outsider"),
    ({"leaves": {"E1": [(DAY, DAY)]}}, "On PL/CL leave"),
    ({"holidays": {DAY}}, "Holiday"),
])
def test_duty_to_ot_is_noted_in_remarks(masters, reason):
    r = _row(remarks="late")
    ap.apply_rules(_days(r), DAY, "A1", _masters(**masters))
    assert r.type == "O"
    assert ap._remarks(r) == f"late [Attendance Process: DUTY to OT - {reason}]"


def test_second_shift_becomes_ot():
    a, b = _row("A1"), _row("B1", id=2)
    ap.apply_rules(_days(a, b), DAY, "B1", _masters())
    assert (a.type, b.type) == ("R", "O")
    assert "Already on duty in A1" in ap._remarks(b)


def test_one_loom_weaver_gets_half_the_hours():
    k = {"dept": "111", "ocp": "070304"}
    one, two = _row(machines=("12",), **k), _row(id=2, ecode="E2", machines=("12", "13"), **k)
    ap.apply_rules(_days(one, two), DAY, "A1", _masters())
    assert (one.idle, two.idle) == (4, 0)
    assert ap._remarks(one) == "[Attendance Process: Gate pass 0 to 4 - One loom]"


def test_seventh_duty_in_seven_days_becomes_ot_only_within_the_period():
    def week():
        return [_row(d=DAY - timedelta(days=i), id=i) for i in range(7)]
    rows = week()
    ap.apply_rules(_days(*rows), DAY, "A1", _masters(periods=[(DAY - timedelta(days=6), DAY)]))
    assert [r.type for r in rows] == ["O"] + ["R"] * 6
    rows = week()
    ap.apply_rules(_days(*rows), DAY, "A1", _masters(periods=[(DAY - timedelta(days=5), DAY)]))
    assert {r.type for r in rows} == {"R"}


def _again(r, masters, **edits):
    """Reload the saved row, as the next run sees it, and process it."""
    n = _row(r.shift, type=r.type, idle=r.idle, remarks=ap._remarks(r), dept=r.dept, ocp=r.ocp, machines=r.machines)
    for k, v in edits.items():
        setattr(n, k, v)
    ap.apply_rules(_days(n), DAY, n.shift, masters)
    return n


def test_rerun_is_stable_and_undoes_a_corrected_master():
    r = _row(remarks="late", dept="111", ocp="070305", machines=("12",))
    hol = _masters(holidays={DAY})
    ap.apply_rules(_days(r), DAY, "A1", hol)
    same = _again(r, hol)
    assert (same.type, same.idle, ap._remarks(same)) == ("O", 4, ap._remarks(r))
    gone = _again(r, _masters(), machines=("12", "13"))
    assert (gone.type, gone.idle, ap._remarks(gone)) == ("R", 0, "late")


def test_values_edited_after_the_process_and_entered_ot_are_kept():
    r = _row(dept="111", ocp="070305", machines=("12",))
    ap.apply_rules(_days(r), DAY, "A1", _masters())
    assert _again(r, _masters(), idle=1.5).idle == 1.5
    entered = _row(type="O", remarks="extra")
    ap.apply_rules(_days(entered), DAY, "A1", _masters(holidays={DAY}))
    assert (entered.type, ap._remarks(entered)) == ("O", "extra")
    voucher = _row(type="C")
    ap.apply_rules(_days(voucher), DAY, "A1", _masters(holidays={DAY}))
    assert voucher.type == "C"


def test_long_remarks_keep_the_note():
    r = _row(remarks="x" * 255)
    ap.apply_rules(_days(r), DAY, "A1", _masters(holidays={DAY}))
    out = ap._remarks(r)
    assert len(out) == ap.REMARKS_LEN and out.endswith("[Attendance Process: DUTY to OT - Holiday]")


def test_nbjcl_second_shift_becomes_voucher_and_can_be_undone():
    g, c = _row("G1"), _row("C", id=2, working=7.5, remarks="late")
    for s in ("C", "G1"):
        ap.apply_rules_nbjcl(_days(g, c), DAY, s, ap.Masters())
    assert (g.type, c.type, c.working, c.idle) == ("R", "C", 7.5, 0)
    assert ap._remarks(c) == "late [Attendance Process: DUTY to VOUCHER - Already on duty in G1]"
    alone = _row("C", type="C", remarks=ap._remarks(c))  # the G1 row was removed since
    ap.apply_rules_nbjcl(_days(alone), DAY, "C", ap.Masters())
    assert (alone.type, ap._remarks(alone)) == ("R", "late")


def test_nbjcl_leaves_other_rows_alone():
    a, b = _row("A"), _row("B", id=2)  # A + B on one day stays DUTY, as in legacy
    entered = _row("C", id=3, ecode="E2", type="C", remarks="cash")
    for s in ("A", "B", "C"):
        ap.apply_rules_nbjcl(_days(a, b, entered), DAY, s, _masters(holidays={DAY}))
    assert (a.type, b.type, entered.type, ap._remarks(entered)) == ("R", "R", "C", "cash")
    old = date(2023, 11, 30)
    c = _row("C", d=old, id=2)
    ap.apply_rules_nbjcl(_days(_row("G1", d=old), c), old, "C", ap.Masters())
    assert c.type == "R"


@pytest.mark.parametrize("rules, new", [(ap.apply_rules, "O"), (ap.apply_rules_nbjcl, "C")])
def test_bulk_keeps_the_note_of_a_row_changed_by_an_earlier_shift(rules, new):
    a, c = _row("A1"), _row("C", id=2, remarks="late")
    for s in ("A1", "C"):  # A1 already changes the C row; the run of C must not lose the note
        rules(_days(a, c), DAY, s, _masters())
    assert c.type == new
    assert ap._remarks(c).startswith("late [Attendance Process: DUTY to ") and ap._remarks(c).count("DUTY to") == 1


def test_branch_picks_the_mill():
    from fastapi import HTTPException
    assert ap._is_nbjcl(87) and ap._is_nbjcl("87") and not ap._is_nbjcl(110)
    ap._check_branch(87), ap._check_branch(110)
    for bad in (None, "", 1):
        with pytest.raises(HTTPException):
            ap._check_branch(bad)


def test_live_process_updates_daily_attendance_and_repeats():
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.sql import text

    from src.config.db import get_tenant_engine
    try:
        db = sessionmaker(bind=get_tenant_engine("winsome"))()
        db.execute(text("SELECT 1 FROM daily_attendance LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"winsome DB not reachable: {e}")
    try:
        count = text("SELECT COUNT(*) FROM daily_attendance WHERE branch_id = 110 AND attendance_date = :d")
        before = db.execute(count, {"d": DAY}).scalar()
        first = ap.atten_process_bulk(db, 110, DAY, DAY, 1)
        if not first["rows"]:
            pytest.skip("no web attendance on the test day")
        assert db.execute(count, {"d": DAY}).scalar() == before
        noted = db.execute(text("""SELECT COUNT(*) FROM daily_attendance WHERE branch_id = 110
            AND attendance_date = :d AND remarks LIKE '%[Attendance Process:%'"""), {"d": DAY}).scalar()
        assert noted <= first["rows"] and (noted > 0) == (first["changed"] > 0)
        assert ap.atten_process_bulk(db, 110, DAY, DAY, 1)["changed"] == 0
    finally:
        db.rollback()
        db.close()


def test_live_nbjcl_bulk_rebuilds_atten_and_repeats():
    """NBJCL's bulk run fills ATTEN as the legacy procedure; rolled back."""
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.sql import text

    from src.config.db import get_tenant_engine
    d = date(2026, 12, 23)
    try:
        db = sessionmaker(bind=get_tenant_engine("nbjcl"))()
        db.execute(text("SELECT 1 FROM ATTEN LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"nbjcl DB not reachable: {e}")
    try:
        # a second duty of the day (raw row, DUTY) must land in ATTEN as VOUCHER with its night hours kept
        src = db.execute(text("""SELECT da.daily_atten_id FROM daily_attendance da JOIN spell_mst s USING (spell_id)
            WHERE da.branch_id = 87 AND da.attendance_date = :d AND da.is_active = 1 AND da.status_id = '3'
              AND da.attendance_type = 'R' AND s.spell_code = 'A' AND da.idle_hours = 0 LIMIT 1"""), {"d": d}).scalar()
        if not src:
            pytest.skip("no web attendance on the test day")
        for code in ("G1", "C"):
            db.execute(text("""INSERT INTO daily_attendance (attendance_date, attendance_type, branch_id, eb_id,
                    created_date_time, idle_hours, is_active, spell_hours, status_id, worked_department_id,
                    worked_designation_id, working_hours, spell_id)
                SELECT attendance_date, 'R', branch_id, eb_id, NOW(), 0, 1, 8, '3', worked_department_id,
                       worked_designation_id, 8, (SELECT MIN(spell_id) FROM spell_mst WHERE spell_code = :s)
                FROM daily_attendance WHERE daily_atten_id = :i"""), {"i": src, "s": code})
        first = ap.atten_process_bulk(db, 87, d, d, 1)
        rows = text("""SELECT emp_code, WShift, work_type, Shift_HR, Work_HR, Night_HR, HeadCount, mch1_code, mch2_code
                       FROM ATTEN WHERE WDate = :d ORDER BY emp_code, WShift""")
        atten = db.execute(rows, {"d": d}).fetchall()
        assert first["atten"]["inserted"] == len(atten) == first["rows"] > 0
        ecode = db.execute(text("""SELECT o.emp_code FROM daily_attendance da JOIN hrms_ed_official_details o
            ON o.eb_id = da.eb_id AND o.active = 1 WHERE da.daily_atten_id = :i"""), {"i": src}).scalar()
        mine = {r.WShift: r for r in atten if r.emp_code == ecode}
        assert (mine["G1"].work_type, mine["C"].work_type) == ("DUTY", "VOUCHER")
        # Work_HR = working - idle hours, but a full C shift is 7.5 outside depts 16 / 17; night hours follow it
        c_rows = db.execute(text("""SELECT a.dept_code, a.Work_HR, a.Night_HR, a.HeadCount,
                da.working_hours - IFNULL(da.idle_hours, 0) AS net
            FROM ATTEN a JOIN daily_attendance da ON da.daily_atten_id = a.ID
            WHERE a.WDate = :d AND a.WShift = 'C' AND a.work_type = 'DUTY'"""), {"d": d}).fetchall()
        assert c_rows
        for r in c_rows:
            special, net = r.dept_code in ("16", "17"), float(r.net)
            work = 7.5 if net == 8 and not special else net
            night = 0 if work < 5 else work * (0.0625 if special else 0.066667)
            assert float(r.Work_HR) == work
            assert float(r.Night_HR) == pytest.approx(night, abs=0.0051)
            assert float(r.HeadCount) == pytest.approx((work + float(r.Night_HR)) / 8, abs=0.0006)
        assert any(r.mch1_code != "-1" for r in atten)

        # the daily rows now say VOUCHER; a second run starts from the raw DUTY again and ends the same
        again = ap.atten_process_bulk(db, 87, d, d, 1)
        assert again["changed"] == 0
        assert again["atten"] == {"deleted": len(atten), "inserted": len(atten)}
        assert db.execute(rows, {"d": d}).fetchall() == atten

        # the single process replaces its own shift only and ends in the same rows
        n_c = sum(r.WShift == "C" for r in atten)
        db.execute(text("UPDATE ATTEN SET Reason = 'keep' WHERE WDate = :d"), {"d": d})
        assert ap.attn_process(db, 87, d, "C", 1)["atten"] == {"deleted": n_c, "inserted": n_c}
        assert db.execute(rows, {"d": d}).fetchall() == atten
        kept = db.execute(text("SELECT COUNT(*) FROM ATTEN WHERE WDate = :d AND Reason = 'keep'"), {"d": d}).scalar()
        assert kept == len(atten) - n_c

        # a shift without web attendance is left alone (dates that only exist as copied legacy history)
        assert ap.attn_process(db, 87, date(2026, 6, 15), "C", 1)["atten"] == {"deleted": 0, "inserted": 0}
    finally:
        db.rollback()
        db.close()
