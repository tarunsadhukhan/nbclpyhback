"""
Winsome Attendance Process — port of the legacy Smart-Eye Winsome (Smart_Eye_Jute_Purnasar_Winsome_Live)
menu Reports > "Attendance Process" (ProcessFrm -> EXEC Attn_Process WDate, WShift) and
"Attendance Process - BULK" (FrmProcessBulk -> EXEC ATTEN_PROCESS_BULK FromDate, ToDate).

Attn_Process rebuilds the processed attendance `ATTEN` for one date + shift, then applies the legacy work-type
rules (DUTY -> OT). Its source is the approved web attendance `daily_attendance` (active, status 3; latest row
per worker), mapped to the legacy raw-punch (ATTENDANCE) columns — legacy read ATTENDANCE itself:
  WShift / shift_id = spell_mst.spell_code; emp_code = hrms_ed_official_details.emp_code;
  dept_code / ocp_code = the worked designation's department code and the ODPT occupation of the same
  department with the same name (OCPName = designation_mst.desig); mch1 / mch2 = the first two machines of
  daily_ebmc_attendance (machine_mst.mech_code = OMCH.CODE); work_type DUTY / OT = attendance_type R / O;
  GatePass_HR = idle_hours; IsManual = 'Y' for attendance_source 'M'; Job1_code: the web records no weaving
  line, so a Helper (1608) / Line Sardar (1609) gets the line of their latest earlier ATTEN row (user's choice
  2026-12-18).
The other tables are the legacy ones mirrored into the tenant DB under their legacy names (ATTEN, PayOEMP,
OMCH, OJOB, Shift, ODPT, OUNIT, PayJOLeave, PayOHoliday, PaySalaryPeriod). Its output feeds the Winsome Wages
process (winsomeWagesProcess.py), which reads ATTEN. Any date may be processed (user, 2026-12-18): a date
whose web attendance is incomplete loses the legacy ATTEN rows it had.

ponytail: not ported — the Atten_L date/shift lock (empty in legacy, never used), SP_PLog audit rows, and
Attn_Process's optional @SPECode (no legacy screen passes it).
"""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.winsomeWagesProcess import _scope

router = APIRouter()

# ATTEN columns filled from the latest ATTENDANCE row of each worker (legacy INSERT column list)
_COPY = ("ID, entry_id, date_time, shift_id, emp_code, dept_code, ocp_code, mch1_code, mch2_code, Job1_code, "
         "Job2_code, work_type, userid, WUnit, WDate, WTime, WShift, IsManual, Shift_HR, GatePass_HR, Work_HR, "
         "Night_HR, LayOff_HR, FBasic_Amt, FBasicInc_Amt, VBasic_Amt, DA_Amt, NS_Amt, OT_Amt, BeamChange_Amt, "
         "Incentive_Amt, MiscEarn, Oil_Amt, HRA_Amt, HeadCount, Reason, AuthorisedBy, Remarks, CreatedDate, "
         "UpdatedDate, PCName, UpdatedBy, UpdatedPCName")

# daily_attendance of :d / :s in the legacy raw-punch (ATTENDANCE) shape, latest row per worker. Web columns
# use other character sets / collations than the legacy mirror, hence the CONVERT ... COLLATEs.
_U = "COLLATE utf8mb4_unicode_ci"
_RAW = f"""(SELECT da.daily_atten_id ID, CONCAT('WEB-', da.daily_atten_id) entry_id,
           DATE_FORMAT(IFNULL(da.entry_time, da.attendance_date), '%Y-%m-%d %H:%i:%s') date_time,
           CONVERT(sp.spell_code USING utf8mb4) {_U} shift_id, o.emp_code {_U} emp_code, CONVERT(IFNULL(d.dept_code, '') USING utf8mb4) {_U} dept_code,
           IFNULL((SELECT MIN(od.OCPCode) FROM ODPT od WHERE od.DeptCode = d.dept_code {_U}
                     AND TRIM(od.OCPName) = TRIM(g.desig) {_U}), '') ocp_code,
           CONVERT(IFNULL(SUBSTRING_INDEX(mc.codes, ',', 1), '-1') USING utf8mb4) {_U} mch1_code,
           CONVERT(IF(mc.codes LIKE '%,%', SUBSTRING_INDEX(SUBSTRING_INDEX(mc.codes, ',', 2), ',', -1), '-1') USING utf8mb4) {_U} mch2_code,
           CASE da.attendance_type WHEN 'R' THEN 'DUTY' WHEN 'O' THEN 'OT'
                ELSE CONVERT(IFNULL(da.attendance_type, '') USING utf8mb4) END {_U} work_type,
           CONVERT(IFNULL(CAST(da.created_by AS CHAR), '') USING utf8mb4) {_U} userid, '01' WUnit, da.attendance_date WDate,
           IFNULL(DATE_FORMAT(da.entry_time, '%H:%i:%s'), '') WTime, CONVERT(sp.spell_code USING utf8mb4) {_U} WShift,
           IF(da.attendance_source = 'M', 'Y', 'N') IsManual, IFNULL(da.idle_hours, 0) GatePass_HR,
           CONVERT(IFNULL(LEFT(da.remarks, 250), '') USING utf8mb4) {_U} Remarks, da.created_date_time CreatedDate,
           IFNULL(da.update_date_time, '1900-01-01') UpdatedDate, IFNULL(CAST(da.updated_by AS CHAR), '') UpdatedBy
    FROM daily_attendance da
    JOIN (SELECT o2.emp_code, MAX(d2.daily_atten_id) id FROM daily_attendance d2
          JOIN hrms_ed_official_details o2 ON o2.eb_id = d2.eb_id AND o2.active = 1
          JOIN spell_mst s2 ON s2.spell_id = d2.spell_id
          WHERE d2.attendance_date = :d AND s2.spell_code = :s AND d2.is_active = 1
            AND CAST(d2.status_id AS UNSIGNED) = 3
          GROUP BY o2.emp_code) last ON last.id = da.daily_atten_id
    JOIN hrms_ed_official_details o ON o.eb_id = da.eb_id AND o.active = 1
    JOIN spell_mst sp ON sp.spell_id = da.spell_id
    LEFT JOIN designation_mst g ON g.designation_id = da.worked_designation_id
    LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = da.worked_department_id
    LEFT JOIN dept_mst d ON d.dept_id = IFNULL(g.dept_id, sd.dept_id)
    LEFT JOIN (SELECT e.daily_atten_id, GROUP_CONCAT(DISTINCT m.mech_code ORDER BY m.mech_code) codes
               FROM daily_ebmc_attendance e JOIN machine_mst m ON m.machine_id = e.mc_id
               WHERE e.attendace_date = :d AND e.is_active = 1 GROUP BY e.daily_atten_id) mc
           ON mc.daily_atten_id = da.daily_atten_id)"""

# legacy view AttendanceReport (only the columns Attn_Process reads; its inner joins drop unmapped rows)
_AR = """(SELECT T0.emp_code ECode, T0.WDate, T0.WShift, T0.work_type, T0.Work_HR, T1.Grade, T1.EGroup,
                 T3.DES MainShift
          FROM ATTEN T0
          JOIN PayOEMP T1 ON T0.emp_code = T1.ECode
          JOIN ODPT T2 ON T0.dept_code = T2.DeptCode AND T0.ocp_code = T2.OCPCode
          JOIN Shift T3 ON T0.WShift = T3.SHIFTMSTID
          JOIN OUNIT T4 ON T0.WUnit = T4.UCode)"""

# Attn_Process, statement by statement (:d = WDate, :s = WShift, :pf = FromDate of the P period holding :d).
# MySQL differences: same-table subqueries are wrapped in a derived table (error 1093), and the half-hours
# update sets GatePass_HR before Work_HR (MySQL SET reads already-updated columns, SQL Server does not).
_STEPS = [
    "DELETE FROM ATTEN WHERE WDate = :d AND WShift = :s",
    f"""INSERT INTO ATTEN ({_COPY})
    SELECT X5.ID, X5.entry_id, X5.date_time, X5.shift_id, X5.emp_code, X5.dept_code, X5.ocp_code,
      IF(IFNULL((SELECT O.DES FROM OMCH O WHERE O.CODE = X5.mch1_code AND O.DEPT = X5.dept_code LIMIT 1), '')
         <> '(NONE)', X5.mch1_code, '-1'),
      IF(IFNULL((SELECT O.DES FROM OMCH O WHERE O.CODE = X5.mch2_code AND O.DEPT = X5.dept_code LIMIT 1), '')
         <> '(NONE)', X5.mch2_code, '-1'),
      '-1', '-1', X5.work_type, X5.userid, X5.WUnit, X5.WDate, X5.WTime, X5.WShift, X5.IsManual,
      IFNULL((SELECT ShiftHrs FROM Shift WHERE SHIFTID = X5.WShift LIMIT 1), 0),
      X5.GatePass_HR,
      IFNULL((SELECT ShiftHrs FROM Shift WHERE SHIFTID = X5.WShift LIMIT 1), 0) - X5.GatePass_HR,
      0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
      '', '', X5.Remarks, X5.CreatedDate, X5.UpdatedDate, '', X5.UpdatedBy, ''
    FROM {_RAW} X5
    WHERE X5.emp_code NOT IN (SELECT ECode FROM PayOEMP WHERE Grade = 'STAFF')""",
    # Helper / Line Sardar: weaving line of the worker's latest earlier ATTEN row (web keeps no line)
    """UPDATE ATTEN a
       JOIN (SELECT j.emp_code, MAX(j.job) job FROM (
               SELECT x.emp_code,
                      (SELECT y.Job1_code FROM ATTEN y WHERE y.emp_code = x.emp_code AND y.Job1_code <> '-1'
                         AND y.ocp_code IN ('1608', '1609') AND y.WDate < :d
                       ORDER BY y.WDate DESC, y.ID DESC LIMIT 1) job
               FROM ATTEN x WHERE x.WDate = :d AND x.WShift = :s AND x.ocp_code IN ('1608', '1609')
               GROUP BY x.emp_code) j
             WHERE j.job IS NOT NULL GROUP BY j.emp_code) l ON l.emp_code = a.emp_code
       SET a.Job1_code = l.job
       WHERE a.WDate = :d AND a.WShift = :s AND a.ocp_code IN ('1608', '1609') AND a.Job1_code = '-1'""",
    # mch2 '0000' entered against WDate 07/03/2021 / ECode 20202
    """UPDATE ATTEN SET mch2_code = '-1' WHERE WDate = :d AND WShift = :s AND dept_code = '111'
       AND ocp_code IN ('070304', '070305') AND mch1_code <> '-1' AND mch2_code = '0000' AND GatePass_HR = 0""",
    """UPDATE ATTEN SET GatePass_HR = Shift_HR - (Work_HR / 2), Work_HR = Work_HR / 2
       WHERE WDate = :d AND WShift = :s AND dept_code = '111' AND ocp_code IN ('070304', '070305')
         AND mch1_code <> '-1' AND mch2_code = '-1' AND GatePass_HR = 0""",
    "UPDATE ATTEN SET Night_HR = 0.5 WHERE WDate = :d AND WShift = 'C' AND Work_HR = 8",
    "UPDATE ATTEN SET HeadCount = Work_HR / 8 WHERE WDate = :d AND WShift = :s",
    "UPDATE PayOEMP SET OrgECode = ECode WHERE OrgECode = ''",
    # second spell of a worker already on DUTY earlier that day -> OT
    """UPDATE ATTEN SET work_type = 'OT' WHERE WDate = :d AND WShift IN ('B1', 'B2') AND work_type = 'DUTY'
       AND emp_code IN (SELECT emp_code FROM (SELECT emp_code FROM ATTEN WHERE WDate = :d AND work_type = 'DUTY'
                                              AND WShift IN ('A1', 'A2')) t)""",
    """UPDATE ATTEN SET work_type = 'OT' WHERE WDate = :d AND WShift = 'G2' AND work_type = 'DUTY'
       AND emp_code IN (SELECT emp_code FROM (SELECT emp_code FROM ATTEN WHERE WDate = :d AND work_type = 'DUTY'
                                              AND WShift IN ('G1', 'A1', 'A2')) t)""",
    """UPDATE ATTEN SET work_type = 'OT' WHERE WDate = :d AND WShift = 'C' AND work_type = 'DUTY'
       AND emp_code IN (SELECT emp_code FROM (SELECT emp_code FROM ATTEN WHERE WDate = :d AND work_type = 'DUTY'
                                              AND WShift IN ('A1', 'A2', 'B1', 'B2', 'G1', 'G2')) t)""",
    # outsiders (and retired before 01/12/2022) are always OT
    f"""UPDATE ATTEN SET work_type = 'OT' WHERE WDate = :d AND WShift = :s
       AND emp_code IN (SELECT ECode FROM {_AR} ar WHERE ar.WDate = :d AND ar.WShift = :s
                        AND (ar.EGroup = 'OUTSIDER' OR (ar.EGroup = 'RETIRE' AND :d < '2022-12-01')))""",
    # worker on open PL/CL leave that day
    """UPDATE ATTEN SET work_type = 'OT' WHERE WDate = :d AND WShift = :s
       AND emp_code IN (SELECT ECode FROM PayJOLeave WHERE DocStatus = 'OPEN' AND FromDate <= :d AND ToDate >= :d)""",
    # holiday: every shift of the day
    "UPDATE ATTEN SET work_type = 'OT' WHERE WDate = :d AND EXISTS (SELECT 1 FROM PayOHoliday WHERE HolidayDate = :d)",
    # more than 6 worked (date, main shift) DUTY slots in the last 7 days of this P period -> OT
    f"""UPDATE ATTEN SET work_type = 'OT' WHERE WDate = :d AND WShift = :s AND work_type = 'DUTY' AND :d >= :pf
       AND emp_code IN (
         SELECT ECode FROM (
           SELECT ECode FROM (
             SELECT ECode, WDate, MainShift, IF(SUM(Work_HR) > 0, 1, 0) cnt FROM {_AR} ar
             WHERE ar.Grade <> 'OUTSIDER' AND ar.work_type = 'DUTY'
               AND ar.WDate >= DATE_SUB(:d, INTERVAL 6 DAY) AND ar.WDate <= :d AND ar.WDate >= :pf
             GROUP BY ECode, MainShift, WDate) x
           GROUP BY ECode HAVING SUM(cnt) > 6) z)""",
]


def _locked(db: Session, to_d: date) -> None:
    """Legacy GetPeriodLockStatus(from, to): refuse when the period holding `to` is locked.
    ponytail: legacy takes TOP 1 of any period (P or S) with no ORDER BY; we check the wages (P) period."""
    if db.execute(text("""SELECT 1 FROM PaySalaryPeriod WHERE Code LIKE 'P%' AND FromDate <= :t AND ToDate >= :t
                          AND Locked = 'Y' LIMIT 1"""), {"t": to_d}).first():
        raise HTTPException(status_code=409, detail="Selected Period Locked Process Not Allowed.")


def attn_process(db: Session, wdate: date, wshift: str) -> int:
    """Legacy Attn_Process for one date + shift. Returns the ATTEN rows of that date/shift. Caller commits."""
    pf = db.execute(text("""SELECT FromDate FROM PaySalaryPeriod WHERE Code LIKE 'P%' AND FromDate <= :d
                            AND ToDate >= :d ORDER BY FromDate LIMIT 1"""), {"d": wdate}).scalar()
    k = {"d": wdate, "s": wshift, "pf": pf or date(1900, 1, 1)}  # legacy ISNULL(..., '') = 1900-01-01
    for st in _STEPS:
        db.execute(text(st), k)
    return int(db.execute(text("SELECT COUNT(*) FROM ATTEN WHERE WDate = :d AND WShift = :s"), k).scalar() or 0)


def atten_process_bulk(db: Session, from_d: date, to_d: date) -> list[dict]:
    """Legacy ATTEN_PROCESS_BULK: clear ATTEN for the range, then Attn_Process each (date, shift) that has
    approved web attendance."""
    db.execute(text("DELETE FROM ATTEN WHERE WDate >= :f AND WDate <= :t"), {"f": from_d, "t": to_d})
    pairs = db.execute(text("""SELECT da.attendance_date, sp.spell_code FROM daily_attendance da
                               JOIN spell_mst sp ON sp.spell_id = da.spell_id
                               WHERE da.attendance_date >= :f AND da.attendance_date <= :t AND da.is_active = 1
                                 AND CAST(da.status_id AS UNSIGNED) = 3
                               GROUP BY da.attendance_date, sp.spell_code
                               ORDER BY da.attendance_date, sp.spell_code"""), {"f": from_d, "t": to_d}).all()
    return [{"wdate": d.isoformat(), "wshift": s, "rows": attn_process(db, d, s)} for d, s in pairs]


def _date(v, name: str) -> date:
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{name} must be a date (YYYY-MM-DD)")


def _run(db: Session, fn, *args):
    try:
        result = fn(db, *args)
        db.commit()
        return result
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:  # noqa: BLE001 — surfaced to the page
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Problem In Process: {e}")


@router.get("/winsome_atten_shifts")
def winsome_atten_shifts(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Shift lookup (legacy F5: Select ShiftId From Shift)."""
    _scope(request.query_params.get("branch_id"))
    rows = db.execute(text("SELECT SHIFTID, DES, StartTime, EndTime, ShiftHrs, Active FROM Shift ORDER BY SHIFTID"))
    return {"data": [{"shift": r.SHIFTID, "main_shift": r.DES, "start": r.StartTime, "end": r.EndTime,
                      "hours": float(r.ShiftHrs or 0), "active": r.Active} for r in rows]}


@router.post("/winsome_atten_process")
def winsome_atten_process(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Attendance Process (ProcessFrm): one date + shift."""
    body = parse_json_body(request)
    _scope(body.get("branch_id"))
    wdate, wshift = _date(body.get("wdate"), "Date"), str(body.get("wshift") or "").strip()
    if not wshift:
        raise HTTPException(status_code=400, detail="Shift Can't Be Blank.")
    if not db.execute(text("SELECT 1 FROM Shift WHERE SHIFTID = :s"), {"s": wshift}).first():
        raise HTTPException(status_code=400, detail=f"Unknown shift {wshift}")
    _locked(db, wdate)
    rows = _run(db, attn_process, wdate, wshift)
    return {"message": "Process Completed.", "data": {"wdate": wdate.isoformat(), "wshift": wshift, "rows": rows}}


@router.post("/winsome_atten_process_bulk")
def winsome_atten_process_bulk(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Attendance Process - BULK (FrmProcessBulk): every date + shift in a date range."""
    body = parse_json_body(request)
    _scope(body.get("branch_id"))
    from_d, to_d = _date(body.get("from_date"), "From"), _date(body.get("to_date"), "To")
    if from_d > to_d:
        raise HTTPException(status_code=400, detail="Start Date can not be greater than End Date.")
    if to_d - from_d > timedelta(days=31):  # ponytail: ~2s per date/shift; cap keeps one request under ~5 min, move to a background job if longer runs are needed
        raise HTTPException(status_code=400, detail="Process at most 31 days at a time.")
    _locked(db, to_d)
    done = _run(db, atten_process_bulk, from_d, to_d)
    return {"message": "Process Completed.",
            "data": {"from_date": from_d.isoformat(), "to_date": to_d.isoformat(), "shifts": done,
                     "rows": sum(x["rows"] for x in done)}}
