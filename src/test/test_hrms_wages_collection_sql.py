"""Regression checks on the wages data collection script (src/hrms/wages_data_collection.sql)."""

from src.hrms.wagesSalaryProcess import _COLLECTION_SQL


def _statements() -> list[str]:
    lines = [ln for ln in _COLLECTION_SQL.read_text(encoding="utf-8").splitlines()
             if not ln.lstrip().startswith("--")]
    return [st.strip() for st in "\n".join(lines).split(";") if st.strip()]


def test_sewing_production_is_paid_once_as_vbasic():
    """Sewing production goes to VBasic_Amt only; an Incentive_Amt step as well paid it twice."""
    sewing = [st for st in _statements() if "finishing_production" in st or "payoprodswg" in st]
    assert len(sewing) == 1
    assert "'VBASICSWG'" in sewing[0]
    assert "VBasic_Amt" in sewing[0]
    assert "Incentive_Amt" not in sewing[0]


def test_press_production_is_paid_as_vbasic_to_pressmen_only():
    """Press production is not an incentive: it once reached calender feeders / receivers."""
    press = [st for st in _statements() if "press_production" in st or "payoprodpress" in st]
    assert len(press) == 1
    assert "'VBASICPRS'" in press[0]
    assert "Incentive_Amt" not in press[0]
    assert "('1201', '1202', '1203', '1204')" in press[0]


def test_beaming_production_is_paid_as_vbasic_to_beamers_only():
    beaming = [st for st in _statements() if "beaming_production" in st]
    assert len(beaming) == 1
    assert "'VBASICBMG'" in beaming[0]
    assert "Incentive_Amt" not in beaming[0]
    assert "('0701', '0702', '0703')" in beaming[0]


def test_other_production_steps_are_kept():
    sql = "\n".join(_statements())
    for tag in ("WDGPROD", "LOOMPROD"):
        assert f"'{tag}'" in sql


def test_winding_and_spinning_occupation_incentive_factors():
    """Factors of the legacy SP_WagesProcessing_GetOthAmt incentive section."""
    step = [st for st in _statements() if "'SPGOCP'" in st]
    assert len(step) == 1
    sql = " ".join(step[0].split())
    for occ, factor in (("0503", "1.5"), ("0504", "0.75"), ("0401", "1.25"), ("0402", "1"), ("0403", "1.37"),
                        ("0404", "0.91"), ("0405", "0.91"), ("0406", "0.91"), ("0407", "0.91")):
        assert f"SELECT '{occ}'" in sql
        assert sql.split(f"SELECT '{occ}'", 1)[1].split(",")[1].split(" AS ")[0].strip() == factor


def test_misc_earn_is_rounded_per_attendance_row():
    """Legacy rounds MiscEarn on each attendance row (13 x 1.92 = 24.96, not 25.00)."""
    step = [st for st in _statements() if "'MISC'" in st]
    assert len(step) == 1
    sql = " ".join(step[0].split())
    assert "SUM(ROUND((da.working_hours - IFNULL(da.idle_hours, 0)) * CAST(m.rate_per_hr AS DECIMAL(18, 6)), 2))" in sql
    assert "da.attendance_type = 'R'" in sql


def test_beam_change_is_rounded_per_attendance_row():
    step = [st for st in _statements() if "'BEAMCHG'" in st]
    assert len(step) == 1
    assert "SUM(ROUND((da.working_hours - IFNULL(da.idle_hours, 0)) * CAST(m.rate_per_hr" in " ".join(step[0].split())


def test_oil_charge_includes_night_hours():
    """Legacy pays oil on work + night hours, not on work hours alone."""
    step = [st for st in _statements() if "'OIL'" in st]
    assert len(step) == 1
    sql = " ".join(step[0].split())
    assert "(da.working_hours - IFNULL(da.idle_hours, 0) + da.night_hours)" in sql


def test_attendance_and_night_hours_come_from_atten_only():
    statements = _statements()
    assert not [st for st in statements if "daily_attendance" in st]
    night = " ".join(next(st for st in statements if "'NSH'" in st.split("FROM")[0]).split())
    assert "THEN da.night_hours" in night and "0.06" not in night
    # MySQL cannot open a temporary table twice in one statement
    assert all(st.count("_dc_atten da") <= 1 and st.count("_dc_atten2 da") <= 1 for st in statements)


def test_attendance_incentive_counts_adjusted_hours():
    """12 days worked + 1 day adjustment = 13 days of incentive, as in legacy Work_HR."""
    statements = _statements()
    step = [i for i, st in enumerate(statements) if "'ATTINC'" in st.split("FROM")[0]]
    adjust = [i for i, st in enumerate(statements) if "'ADJHR'" in st.split("FROM")[0]]
    assert len(step) == 1 and len(adjust) == 1
    assert "dc.updt_from IN ('ATT', 'ADJHR', 'NSH', 'FEST')" in statements[step[0]]
    assert adjust[0] < step[0]


def test_attendance_incentive_eligibility_excludes_leave_hours():
    """Legacy never paid a worker who reached 96 hours only with leave (EB 160362, OCT/26/02:
    64 work + 16 holiday + 40 leave was paid Rs 160)."""
    step = next(st for st in _statements() if "'ATTINC'" in st.split("FROM")[0])
    assert "'STL'" not in step and "stl_days" not in step
    assert "WHERE (x.wk_hrs + x.ns_hrs + x.fest_hrs) >= m.eligibility_hrs" in step


def test_stl_is_paid_in_the_period_it_is_processed_for():
    """Legacy pays a leave from PayOSTL by its fortnight, whatever its dates or the fortnight it was entered in."""
    step = [st for st in _statements() if "'STL'" in st.split("FROM")[0]]
    assert len(step) == 1
    sql = " ".join(step[0].split())
    assert "FROM nbjcl.PayOSTL s" in sql and "s.FNEDate = @to_date" in sql and "SUM(s.LeaveDays)" in sql
    assert "lt.status = '3'" in sql and "lt.branch_id = @branch_id" in sql
    assert "UNION" not in sql and "@from_date" not in sql and "pay_period_id" not in sql
    # a leave taken from two leave years has two allocation rows, but is paid once
    assert "SELECT DISTINCT leave_transaction_id, COALESCE(legacy_doc_entry, leave_transaction_id) AS doc_no" in sql


def test_stl_days_get_a_rate_and_an_amount_before_pf_gross():
    statements = _statements()
    tags = [st.split("FROM")[0] for st in statements]
    amount = next(i for i, t in enumerate(tags) if "'STLAMT'" in t)
    gross = next(i for i, t in enumerate(tags) if "'PFGROSS'" in t)
    rate = next(i for i, t in enumerate(tags) if "'RATE'" in t)
    assert rate < amount < gross
    assert "IN ('ATT', 'NSH', 'FEST', 'STL')" in statements[rate]
