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


def test_bulk_keeps_the_note_of_a_row_changed_by_an_earlier_shift():
    a, c = _row("A1"), _row("C", id=2, remarks="late")
    for s in ("A1", "C"):  # A1 already changes the C row; the run of C must not lose the note
        ap.apply_rules(_days(a, c), DAY, s, _masters())
    assert c.type == "O"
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
        # a second shift of the day (raw row, DUTY) must land in ATTEN as VOUCHER with its night hours kept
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
        daily = text("SELECT * FROM daily_attendance WHERE branch_id = 87 AND attendance_date = :d ORDER BY daily_atten_id")
        entered = db.execute(daily, {"d": d}).fetchall()
        first = ap.atten_process_bulk(db, 87, d, d, 1)
        assert db.execute(daily, {"d": d}).fetchall() == entered  # daily_attendance is only read
        rows = text("""SELECT emp_code, WShift, work_type, Shift_HR, Work_HR, Night_HR, HeadCount, mch1_code, mch2_code
                       FROM ATTEN WHERE WDate = :d ORDER BY emp_code, WShift""")
        atten = db.execute(rows, {"d": d}).fetchall()
        assert first["atten"]["inserted"] == len(atten) == first["rows"] > 0
        ecode = db.execute(text("""SELECT o.emp_code FROM daily_attendance da JOIN hrms_ed_official_details o
            ON o.eb_id = da.eb_id AND o.active = 1 WHERE da.daily_atten_id = :i"""), {"i": src}).scalar()
        mine = {r.WShift: r for r in atten if r.emp_code == ecode}
        assert (mine["G1"].work_type, mine["C"].work_type) == ("DUTY", "VOUCHER")
        # Work_HR = 7.5 - gate pass for the C shift outside depts 16 / 17, else working - idle; night hours follow it
        c_rows = db.execute(text("""SELECT a.dept_code, a.Work_HR, a.Night_HR, a.HeadCount,
                da.working_hours - IFNULL(da.idle_hours, 0) AS net, GREATEST(7.5 - IFNULL(da.idle_hours, 0), 0) AS shift_net, da.attendance_type AS entered
            FROM ATTEN a JOIN daily_attendance da ON da.daily_atten_id = a.ID
            WHERE a.WDate = :d AND a.WShift = 'C'"""), {"d": d}).fetchall()
        assert c_rows
        for r in c_rows:
            special, net = r.dept_code in ("16", "17"), float(r.net)
            voucher = r.entered == "C"  # entered as VOUCHER: hours as entered, no night hours
            work = net if special or voucher else float(r.shift_net)
            night = 0 if work < 5 or voucher else work * (0.0625 if special else 0.066667)
            assert float(r.Work_HR) == work
            assert float(r.Night_HR) == pytest.approx(night, abs=0.0051)
            assert float(r.HeadCount) == pytest.approx((work + float(r.Night_HR)) / 8, abs=0.0006)
        assert any(r.mch1_code != "-1" for r in atten)
        bad = db.execute(text("""SELECT COUNT(*) FROM ATTEN a JOIN daily_attendance da ON da.daily_atten_id = a.ID
            WHERE a.WDate = :d AND da.entry_time IS NOT NULL
              AND (a.date_time <> CAST(da.entry_time AS CHAR) OR a.WTime <> CAST(TIME(da.entry_time) AS CHAR))"""), {"d": d})
        assert bad.scalar() == 0

        # a second run starts from the entered DUTY again and ends the same
        again = ap.atten_process_bulk(db, 87, d, d, 1)
        assert again["changed"] == 0
        assert again["atten"] == {"deleted": len(atten), "inserted": len(atten)}
        assert db.execute(rows, {"d": d}).fetchall() == atten

        # the single process replaces its own shift only and ends in the same rows
        n_c = sum(r.WShift == "C" for r in atten)
        db.execute(text("UPDATE ATTEN SET Reason = 'keep' WHERE WDate = :d"), {"d": d})
        assert ap.attn_process(db, 87, d, "C", 1)["atten"] == {"deleted": n_c, "inserted": n_c}
        assert db.execute(rows, {"d": d}).fetchall() == atten
        assert db.execute(daily, {"d": d}).fetchall() == entered
        kept = db.execute(text("SELECT COUNT(*) FROM ATTEN WHERE WDate = :d AND Reason = 'keep'"), {"d": d}).scalar()
        assert kept == len(atten) - n_c

        # a shift without web attendance is left alone (dates that only exist as copied legacy history)
        assert ap.attn_process(db, 87, date(2026, 6, 15), "C", 1)["atten"] == {"deleted": 0, "inserted": 0}
    finally:
        db.rollback()
        db.close()


def test_live_nbjcl_second_duty_rules():
    """Second duty of the day -> VOUCHER, as Attn_Process, and approved leave -> VOUCHER, on made-up days of real workers; rolled back."""
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.sql import text

    from src.config.db import get_tenant_engine
    d = date(2026, 12, 23)
    # shifts worked (":C" = entered as VOUCHER, ":O" = as OT), leave status -> work type of each in ATTEN
    cases = [("A B", None, "DUTY VOUCHER"), ("A C", None, "DUTY VOUCHER"), ("B C", None, "DUTY VOUCHER"),
             ("A B C", None, "DUTY VOUCHER VOUCHER"), ("A1 A2", None, "DUTY DUTY"),
             ("A1 B1 B2", None, "DUTY VOUCHER VOUCHER"), ("A2 B1", None, "DUTY DUTY"),
             ("G1 G2", None, "DUTY VOUCHER"), ("A G2", None, "DUTY VOUCHER"), ("B", None, "DUTY"),
             ("A B:O", None, "DUTY OT"), ("A:C B", None, "VOUCHER DUTY"),
             ("A", "3", "VOUCHER"), ("A B:O", "3", "VOUCHER VOUCHER"), ("C", "3", "VOUCHER"),
             ("A", "4", "DUTY"), ("A", "1", "DUTY")]
    try:
        db = sessionmaker(bind=get_tenant_engine("nbjcl"))()
        db.execute(text("SELECT 1 FROM ATTEN LIMIT 1"))
    except Exception as e:  # no DB access here
        pytest.skip(f"nbjcl DB not reachable: {e}")
    try:
        spells = dict(db.execute(text("SELECT spell_code, MIN(spell_id) FROM spell_mst GROUP BY spell_code")).fetchall())
        workers = db.execute(text("""SELECT o.eb_id, MIN(o.emp_code) FROM hrms_ed_official_details o
            JOIN daily_attendance w ON w.eb_id = o.eb_id AND w.branch_id = 87 AND w.attendance_date = '2026-12-22'
            WHERE o.active = 1 AND NOT EXISTS (SELECT 1 FROM daily_attendance x
                                               WHERE x.eb_id = o.eb_id AND x.attendance_date = :d)
              AND NOT EXISTS (SELECT 1 FROM leave_transactions l WHERE l.eb_id = o.eb_id
                              AND :d BETWEEN l.leave_from_date AND l.leave_to_date)
            GROUP BY o.eb_id HAVING COUNT(DISTINCT o.emp_code) = 1 LIMIT :n"""), {"d": d, "n": len(cases)}).fetchall()
        if len(workers) < len(cases):
            pytest.skip("not enough free workers on the test day")
        for n, ((eb_id, _), (worked, leave, _)) in enumerate(zip(workers, cases)):
            for w in worked.split():
                s, _, typ = w.partition(":")
                db.execute(text("""INSERT INTO daily_attendance (attendance_date, attendance_type, branch_id, eb_id,
                        created_date_time, idle_hours, is_active, spell_hours, status_id, working_hours, spell_id)
                    VALUES (:d, :t, 87, :e, NOW(), 0, 1, 8, '3', 8, :s)"""),
                           {"d": d, "t": typ or "R", "e": eb_id, "s": spells[s]})
            if leave:
                db.execute(text("""INSERT INTO leave_transactions (leave_transaction_id, branch_id, eb_id,
                        leave_from_date, leave_to_date, status) VALUES (:i, 87, :e, :d, :d, :st)"""),
                           {"i": 9_000_000_000 + n, "e": eb_id, "d": d, "st": leave})
        ap.atten_process_bulk(db, 87, d, d, 1)
        got = defaultdict(dict)
        for r in db.execute(text("""SELECT emp_code, WShift, work_type, Work_HR, Night_HR, HeadCount FROM ATTEN
                                    WHERE WDate = :d"""), {"d": d}):
            got[r.emp_code][r.WShift] = r.work_type
            assert float(r.HeadCount) == pytest.approx(float(r.Work_HR + r.Night_HR) / 8, abs=0.0006)
        for (_, ecode), (worked, leave, types) in zip(workers, cases):
            want = dict(zip((w.partition(":")[0] for w in worked.split()), types.split()))
            assert got[ecode] == want, (worked, leave)
    finally:
        db.rollback()
        db.close()
