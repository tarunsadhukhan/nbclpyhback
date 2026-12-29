"""
ATTEN as the attendance source of the NBJCL reports and processes, as in legacy (user, 2026-12-29).

ATTEN is filled by the Attendance Process (winsomeAttendanceProcess.rebuild_atten_nbjcl); a date that has not been
processed, or was changed after it, shows in the reports only once the process is run (again).

ATTEN_DA is a derived table in the shape of daily_attendance (approved rows only), so a query written for
daily_attendance reads ATTEN by changing its FROM: FROM {ATTEN_DA} da. The codes of ATTEN are looked up in branch
87's masters; those lookups are SELECT DISTINCT so that MySQL builds a keyed copy of each (emp_code / occu_code have
no index), and STRAIGHT_JOIN makes it start from ATTEN's dates: always filter attendance_date. Besides the daily_attendance columns it has emp_code, night_hours, head_count and mech_codes.
working_hours is gross like the web column: working_hours - idle_hours = Work_HR.
"""

from datetime import date

from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

BRANCH_ID = 87
# "Last attendance" lookups go back to here (first web attendance), not through ATTEN's ~2M rows since 2019
HISTORY_FROM = date(2026, 7, 1)

ATTEN_DA = f"""(
    SELECT a.ID AS daily_atten_id, a.WDate AS attendance_date, eo.eb_id, eo.emp_code, {BRANCH_ID} AS branch_id,
           1 AS is_active, '3' AS status_id,
           CASE a.work_type WHEN 'DUTY' THEN 'R' WHEN 'OT' THEN 'O' WHEN 'VOUCHER' THEN 'C' ELSE a.work_type
           END AS attendance_type,
           a.Shift_HR AS spell_hours, a.GatePass_HR AS idle_hours, a.Work_HR + a.GatePass_HR AS working_hours,
           a.Night_HR AS night_hours, a.HeadCount AS head_count, asp.spell_id, asd.sub_dept_id AS worked_department_id,
           ag.designation_id AS worked_designation_id, IF(a.IsManual = 'Y', 'M', 'F') AS attendance_source,
           IF(a.date_time <> '', CAST(a.date_time AS DATETIME), NULL) AS entry_time, a.userid AS created_by, NULL AS device_id,
           CONCAT_WS(',', NULLIF(NULLIF(a.mch1_code, '-1'), ''), NULLIF(NULLIF(a.mch2_code, '-1'), '')) AS mech_codes
    FROM ATTEN a
    STRAIGHT_JOIN (SELECT DISTINCT emp_code, eb_id FROM hrms_ed_official_details
          WHERE active = 1 AND branch_id = {BRANCH_ID}) eo ON eo.emp_code = a.emp_code
    LEFT JOIN (SELECT DISTINCT x.spell_code, x.spell_id FROM spell_mst x JOIN shift_mst y ON y.shift_id = x.shift_id
               WHERE y.branch_id = {BRANCH_ID}) asp ON asp.spell_code = a.WShift
    LEFT JOIN (SELECT DISTINCT x.dept_code, y.sub_dept_id FROM dept_mst x JOIN sub_dept_mst y ON y.dept_id = x.dept_id
               WHERE x.branch_id = {BRANCH_ID} AND x.dept_code <> '') asd ON asd.dept_code = a.dept_code
    LEFT JOIN (SELECT DISTINCT occu_code, designation_id FROM designation_mst
               WHERE branch_id = {BRANCH_ID} AND occu_code <> '') ag ON ag.occu_code = a.ocp_code)"""


def require_processed(db: Session, from_d: date, to_d: date) -> None:
    """Refuse when a date / shift with approved daily attendance has no ATTEN rows yet: a process reading ATTEN
    would silently count those days as absent."""
    missing = [r[0] for r in db.execute(text("""
        SELECT DISTINCT d.attendance_date
        FROM (SELECT DISTINCT attendance_date, spell_id FROM daily_attendance
              WHERE branch_id = :b AND attendance_date BETWEEN :f AND :t AND is_active = 1
                AND CAST(status_id AS UNSIGNED) = 3) d
        JOIN spell_mst sp ON sp.spell_id = d.spell_id
        LEFT JOIN (SELECT DISTINCT WDate, WShift FROM ATTEN WHERE WDate BETWEEN :f AND :t) a
               ON a.WDate = d.attendance_date AND a.WShift = sp.spell_code
        WHERE a.WDate IS NULL ORDER BY 1"""), {"b": BRANCH_ID, "f": from_d, "t": to_d})]
    if missing:
        days = ", ".join(f"{d:%d/%m/%Y}" for d in missing[:5]) + (f" and {len(missing) - 5} more" if len(missing) > 5 else "")
        raise HTTPException(status_code=409, detail="Attendance is not processed for " + days
                            + ". Run Process Reports > Attendance Process - BULK for these dates first.")
