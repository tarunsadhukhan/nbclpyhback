"""
Winsome Wages — port of the legacy Smart-Eye Winsome (WIL / Factory) "Process - F/N Wages" screen
(FrmWagesProcess_FYN, SType "Fort Night"): EXEC SP_WagesProcessing 'WIL','Factory','01',PCode,From,To,LWF.

The SP chain is ported 1:1 to MySQL in winsome_wages_process.sql (next to this module). It reads and writes
the legacy tables mirrored into the tenant DB under their legacy names (PayOEMP, PayOWagesRate,
PayODARate, PayWHoliday, PayJOLeave, PayM_Adjustment, PayOQTR, PayOLoan, PayPFTranDTL, PaySalaryPeriod,
PayWages ... — see dbqueries/migrations/migrate_payowagesrate_ocp.py) and writes the result into `PayWages`.
The period is then copied into `paywages` (shared columns) for the HRMS reports.
Its attendance is read directly from the web attendance daily_attendance (user, 2026-12-22); the legacy ATTEN
rows are not used. Run the Attendance Process (winsomeAttendanceProcess.py) first: it applies the legacy
DUTY -> OT and one-loom rules to those same rows. Without it the types and hours count as entered. See web_atten_sql for the mapping.

Legacy guard kept: a period whose bank file was generated (PayWagesH row) cannot be re-processed.
ponytail: "Lock Period" (SP_WagesProcessingH, bank file) and the Learner / Staff Salary STypes are not ported.
"""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.staffSalaryProcess import _fill_not_null
from src.hrms.wagesSalaryProcess import EXPORT_COLUMNS, _json_rows

router = APIRouter()

# sidebar branch -> legacy CompCode / Location (Winsome MILL, co 153)
WINSOME_SCOPE = {110: ("WIL", "FACTORY")}
UNIT_CODE = "01"
MIN_FROM_DATE = date(2025, 4, 1)  # only the date branches live from FY 2025-26 are ported
_SQL = Path(__file__).with_name("winsome_wages_process.sql")
RENAME = {"CreateDate": "CreatedDate"}  # legacy PayWages name -> paywages name
# register columns PayWages does not have: no attendance incentive here; the employer PF YTD is YTD_Employer
EXPORT_EXPR = {"Atten_Amt": "0 AS Atten_Amt", "YTD_FPF": "YTD_Employer AS YTD_FPF"}


def _scope(branch_id) -> tuple[str, str]:
    try:
        scope = WINSOME_SCOPE.get(int(branch_id))
    except (TypeError, ValueError):
        scope = None
    if not scope:
        raise HTTPException(status_code=400, detail="Select the Winsome MILL branch in the sidebar")
    return scope


def _cell(v):
    """One PayWages value for the Excel download; blank text becomes an empty cell."""
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return (v.strip() or None) if isinstance(v, str) else v


def _period(db: Session, loc: str, pcode) -> dict:
    row = db.execute(text("""
        SELECT Code, Name, FromDate, ToDate FROM PaySalaryPeriod WHERE Location = :l AND Code = :p
    """), {"l": loc, "p": pcode or ""}).fetchone()
    if not row or not str(row.Code).upper().startswith("P"):
        raise HTTPException(status_code=400, detail="Select a wages (P) period")
    return {"code": row.Code, "name": row.Name or "", "from_date": row.FromDate, "to_date": row.ToDate}


def web_atten_sql(ids: str) -> str:
    """SELECT of approved daily_attendance rows in the legacy ATTEN column names. `ids` is a sub-select returning
    the daily_atten_id values wanted, as column `id`.

    Work_Type = attendance_type (R = DUTY, O = OT), Work_HR = working_hours - idle_hours (as the NBJCL
    wages process), WShift = spell code, Night_HR = 0.5 for a full C shift, dept_code / ocp_code = department of
    the worked designation and the ODPT occupation of that department with the same name. Staff are left out.
    Web columns use other character sets than the legacy mirror, hence the CONVERT ... COLLATEs."""
    def u(x):
        return f"CONVERT({x} USING utf8mb4) COLLATE utf8mb4_unicode_ci"
    return f"""
    SELECT r.*, IFNULL((SELECT MIN(od.OCPCode) FROM ODPT od
                        WHERE od.DeptCode = r.dept_code AND TRIM(od.OCPName) = r.desig), '') AS ocp_code
    FROM (SELECT da.daily_atten_id AS ID, {u("CONCAT('WEB-', da.daily_atten_id)")} AS entry_id,
                 {u("o.emp_code")} AS emp_code, da.attendance_date AS WDate, {u("sp.spell_code")} AS WShift,
                 {u("CASE da.attendance_type WHEN 'R' THEN 'DUTY' WHEN 'O' THEN 'OT' ELSE IFNULL(da.attendance_type, '') END")} AS Work_Type,
                 {u("IFNULL(d.dept_code, '')")} AS dept_code, {u("IFNULL(TRIM(g.desig), '')")} AS desig,
                 {u(f"'{UNIT_CODE}'")} AS WUnit,
                 GREATEST(IFNULL(da.working_hours, 0) - IFNULL(da.idle_hours, 0), 0) AS Work_HR,
                 CAST(IF(sp.spell_code = 'C' AND IFNULL(da.working_hours, 0) - IFNULL(da.idle_hours, 0) = 8, 0.5, 0)
                      AS DECIMAL(10, 2)) AS Night_HR,
                 CAST(0 AS DECIMAL(10, 2)) AS LayOff_HR
          FROM ({ids}) i
          JOIN daily_attendance da ON da.daily_atten_id = i.id
          JOIN hrms_ed_official_details o ON o.eb_id = da.eb_id AND o.active = 1
          JOIN spell_mst sp ON sp.spell_id = da.spell_id
          LEFT JOIN designation_mst g ON g.designation_id = da.worked_designation_id
          LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = da.worked_department_id
          LEFT JOIN dept_mst d ON d.dept_id = IFNULL(g.dept_id, sd.dept_id)) r
    WHERE r.emp_code NOT IN (SELECT ECode FROM PayOEMP WHERE Grade = 'STAFF')"""


# approved rows of the period, the latest one per worker / date / spell
_PERIOD_IDS = """SELECT MAX(x.daily_atten_id) AS id FROM daily_attendance x
                 WHERE x.branch_id = %(b)s AND x.attendance_date BETWEEN %(f)s AND %(t)s AND x.is_active = 1
                   AND CAST(x.status_id AS UNSIGNED) = 3
                 GROUP BY x.eb_id, x.attendance_date, x.spell_id"""
# each worker's last worked row per type up to the period end (ids of one day are never reused, so date then id)
_LAST_IDS = """SELECT CAST(SUBSTRING(MAX(CONCAT(x.attendance_date, LPAD(x.daily_atten_id, 20, '0'))), 11) AS UNSIGNED) AS id
               FROM daily_attendance x
               WHERE x.branch_id = %(b)s AND x.attendance_date <= %(t)s AND x.is_active = 1
                 AND CAST(x.status_id AS UNSIGNED) = 3 AND x.working_hours - IFNULL(x.idle_hours, 0) > 0
               GROUP BY x.eb_id, x.attendance_type"""


def _load_attendance(conn, branch_id: int, f: date, t: date) -> int:
    """Create _wa and _wl (see winsome_wages_process.sql) from daily_attendance. Returns the period's rows."""
    k = {"b": branch_id, "f": f, "t": t}
    conn.exec_driver_sql("DROP TEMPORARY TABLE IF EXISTS _wa, _wl, _wm")
    conn.exec_driver_sql("""CREATE TEMPORARY TABLE _wm (KEY (daily_atten_id)) AS
        SELECT e.daily_atten_id, CONVERT(MIN(m.mech_code) USING utf8mb4) COLLATE utf8mb4_unicode_ci AS code
        FROM daily_ebmc_attendance e JOIN machine_mst m ON m.machine_id = e.mc_id
        WHERE e.attendace_date BETWEEN %(f)s AND %(t)s AND e.is_active = 1 GROUP BY e.daily_atten_id""", k)
    # Job1_code: the web keeps no weaving line, so a Helper (1608) / Line Sardar (1609) gets the line of their
    # latest earlier legacy row (user's choice 2026-12-18); mch1 = first machine, -1 when none / '(NONE)'
    conn.exec_driver_sql(f"""CREATE TEMPORARY TABLE _wa (KEY (emp_code, WDate), KEY (WDate, WShift)) AS
        SELECT a.*,
               IF(m.code IS NULL OR IFNULL((SELECT x.DES FROM OMCH x WHERE x.CODE = m.code AND x.DEPT = a.dept_code
                                            LIMIT 1), '') = '(NONE)', '-1', m.code) AS mch1_code,
               IF(a.ocp_code IN ('1608', '1609'),
                  IFNULL((SELECT y.Job1_code FROM ATTEN y WHERE y.emp_code = a.emp_code AND y.Job1_code <> '-1'
                            AND y.ocp_code IN ('1608', '1609') AND y.WDate < a.WDate
                          ORDER BY y.WDate DESC, y.ID DESC LIMIT 1), '-1'), '-1') AS Job1_code
        FROM ({web_atten_sql(_PERIOD_IDS)}) a LEFT JOIN _wm m ON m.daily_atten_id = a.ID""", k)
    conn.exec_driver_sql(f"""CREATE TEMPORARY TABLE _wl (KEY (emp_code, Work_Type)) AS
        SELECT a.emp_code, a.Work_Type, MAX(a.dept_code) AS dept_code, MAX(a.ocp_code) AS ocp_code
        FROM ({web_atten_sql(_LAST_IDS)}) a WHERE a.dept_code <> '' GROUP BY a.emp_code, a.Work_Type""", k)
    return int(conn.exec_driver_sql("SELECT COUNT(*) FROM _wa WHERE Work_HR > 0").scalar() or 0)


def _sync_paywages(db: Session, k: dict) -> None:
    """Replace the period's rows in `paywages` with the processed PayWages rows (columns both share)."""
    cols = lambda t: [r[0] for r in db.execute(text(  # noqa: E731
        "SELECT column_name FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = :t "
        "ORDER BY ordinal_position"), {"t": t})]
    dst = set(cols("paywages"))
    # paywages column -> PayWages expression; paywages-only NOT NULL columns get 0 / '' / 1900-01-01
    m = _fill_not_null(db, "paywages", {RENAME.get(c, c): f"`{c}`" for c in cols("PayWages") if RENAME.get(c, c) in dst})
    where = "CompCode = :c AND Location = :l AND PCode = :p AND EDate = :t"
    db.execute(text(f"DELETE FROM paywages WHERE {where}"), k)
    db.execute(text("INSERT INTO paywages (%s) SELECT %s FROM PayWages WHERE %s" % (
        ",".join(f"`{c}`" for c in m), ",".join(m.values()), where)), k)


def run_winsome_wages(db: Session, branch_id: int, pcode: str, lwf_amt: float, check_bank_file: bool = True) -> dict:
    """SP_WagesProcessing for one Winsome FN period. Caller commits (or rolls back for a dry run —
    scripts/check_winsome_wages_parity.py passes check_bank_file=False to re-run paid legacy periods)."""
    comp, loc = _scope(branch_id)
    p = _period(db, loc, pcode)
    if p["from_date"] < MIN_FROM_DATE:
        raise HTTPException(status_code=400, detail="Winsome wages process supports periods from 01/04/2025 onwards")
    k = {"c": comp, "l": loc, "u": UNIT_CODE, "p": p["code"], "f": p["from_date"], "t": p["to_date"]}
    if check_bank_file and db.execute(text("""
        SELECT 1 FROM PayWagesH WHERE CompCode = :c AND Location = :l AND UnitCode = :u AND EDate = :t
          AND Grade = 'MILL-WORKMEN' LIMIT 1"""), k).first():
        raise HTTPException(status_code=409, detail="BANK FILE Generated, Unable to do Wages Process..")

    lines = [ln for ln in _SQL.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("--")]
    conn = db.connection()  # one connection: the script uses @variables and temporary tables
    # the legacy mirrors are utf8mb4_unicode_ci; @variables take the connection collation
    prev = conn.exec_driver_sql("SELECT @@collation_connection").scalar()
    conn.exec_driver_sql("SET collation_connection = 'utf8mb4_unicode_ci'")
    try:
        if not _load_attendance(conn, int(branch_id), p["from_date"], p["to_date"]):
            raise HTTPException(status_code=400, detail=(
                f"No approved attendance found in Daily Attendance from {p['from_date']:%d-%m-%Y} to "
                f"{p['to_date']:%d-%m-%Y}. Nothing was processed."))
        conn.exec_driver_sql("SET @c = %s, @l = %s, @u = %s, @p = %s, @f = %s, @t = %s, @lwf = %s",
                             (comp, loc, UNIT_CODE, p["code"], p["from_date"], p["to_date"], lwf_amt))
        for st in "\n".join(lines).split(";"):
            if st.strip():
                conn.exec_driver_sql(st.replace("%", "%%"))  # pymysql %-formats even without params (LIKE 'P%')
    finally:
        conn.exec_driver_sql(f"SET collation_connection = '{prev}'")
    _sync_paywages(db, k)

    s = db.execute(text("""
        SELECT COUNT(*) n, IFNULL(SUM(Wages_Gross), 0) gross, IFNULL(SUM(TotalDeduction), 0) ded,
               IFNULL(SUM(NetPayable), 0) net
        FROM PayWages WHERE CompCode = :c AND Location = :l AND PCode = :p AND EDate = :t
    """), k).fetchone()
    return {"period": p["code"], "employees": int(s.n), "wages_gross": float(s.gross),
            "total_deduction": float(s.ded), "net_payable": float(s.net)}


@router.get("/winsome_wages_setup")
def winsome_wages_setup(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Winsome wages (P) periods (legacy PaySalaryPeriod) with their processed row counts."""
    comp, loc = _scope(request.query_params.get("branch_id"))
    periods = db.execute(text("""
        SELECT pp.Code AS code, pp.Name AS name, pp.FromDate AS from_date, pp.ToDate AS to_date,
               (SELECT COUNT(*) FROM PayWages w WHERE w.CompCode = :c AND w.Location = :l AND w.PCode = pp.Code
                  AND w.EDate = pp.ToDate) AS row_count,
               EXISTS (SELECT 1 FROM PayWagesH h WHERE h.CompCode = :c AND h.Location = :l AND h.UnitCode = :u
                  AND h.EDate = pp.ToDate AND h.Grade = 'MILL-WORKMEN') AS bank_file
        FROM PaySalaryPeriod pp
        WHERE pp.Location = :l AND pp.Code LIKE 'P%' AND pp.FromDate >= :min
        ORDER BY pp.FromDate DESC
    """), {"c": comp, "l": loc, "u": UNIT_CODE, "min": MIN_FROM_DATE})
    return {"data": {"periods": _json_rows(periods)}}


@router.post("/winsome_wages_run")
def winsome_wages_run(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    body = parse_json_body(request)
    try:
        branch_id, pcode = int(body.get("branch_id")), str(body.get("pcode") or "")
        lwf = round(float(body.get("lwf_amt") or 0), 2)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="branch_id, pcode and lwf_amt are required")
    if lwf < 0:
        raise HTTPException(status_code=400, detail="LWF amount cannot be negative")
    try:
        result = run_winsome_wages(db, branch_id, pcode, lwf)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:  # noqa: BLE001 — surfaced to the page
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Wages processing failed: {e}")
    return {"message": "Wages Processed ..", "data": result}


@router.get("/winsome_wages_result")
def winsome_wages_result(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Processed rows of one period (grid under the Process button), WAGES and OT slips."""
    comp, loc = _scope(request.query_params.get("branch_id"))
    p = _period(db, loc, request.query_params.get("pcode"))
    page = max(int(request.query_params.get("page", 1)), 1)
    limit = min(max(int(request.query_params.get("limit", 50)), 1), 500)
    search = (request.query_params.get("search") or "").strip()
    args = {"c": comp, "l": loc, "p": p["code"], "t": p["to_date"], "q": search, "s": f"%{search}%",
            "lim": limit, "off": (page - 1) * limit}
    where = ("CompCode = :c AND Location = :l AND PCode = :p AND EDate = :t "
             "AND (:q = '' OR ECode LIKE :s OR EName LIKE :s)")
    total = db.execute(text(f"SELECT COUNT(*) FROM PayWages WHERE {where}"), args).scalar()
    rows = db.execute(text(f"""
        SELECT CONCAT(ECode, '-', PaySlipType) AS id, ECode AS ecode, EName AS ename, EGroup AS egroup,
               PaySlipType AS slip, DeptCode AS dept_code, Work_HR AS work_hr, OT_HR AS ot_hr, NS_HR AS ns_hr,
               Holiday_HR AS holiday_hr, Wages_Gross AS wages_gross, PFEmployee AS pf, ESI_Amt AS esi,
               HRDeduction AS hrd, TotalDeduction AS total_deduction, NetPayable AS net_payable
        FROM PayWages WHERE {where} ORDER BY PaySlipType DESC, SrlNo, ECode LIMIT :lim OFFSET :off
    """), args)
    totals = db.execute(text(f"""
        SELECT IFNULL(SUM(Wages_Gross), 0) AS wages_gross, IFNULL(SUM(TotalDeduction), 0) AS total_deduction,
               IFNULL(SUM(NetPayable), 0) AS net_payable FROM PayWages WHERE {where}
    """), args)
    return {"data": _json_rows(rows), "total": int(total or 0), "totals": _json_rows(totals)[0]}


def _persons_worked(db: Session, k: dict) -> int:
    """Workers with work or OT hours in the period; one with both a WAGES and an OT slip counts once."""
    return int(db.execute(text("""
        SELECT COUNT(DISTINCT ECode) FROM PayWages
        WHERE CompCode = :c AND Location = :l AND PCode = :p AND EDate = :t AND (Work_HR > 0 OR OT_HR > 0)
    """), k).scalar() or 0)


@router.get("/winsome_wages_export_full")
def winsome_wages_export_full(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Every PayWages column of one period, in table order, for the Excel download (layout of the legacy
    PayWages workbook). Rows are arrays matching `columns`; `date_columns` / `datetime_columns` are ISO text."""
    comp, loc = _scope(request.query_params.get("branch_id"))
    p = _period(db, loc, request.query_params.get("pcode"))
    k = {"c": comp, "l": loc, "p": p["code"], "t": p["to_date"]}
    result = db.execute(text("""
        SELECT * FROM PayWages WHERE CompCode = :c AND Location = :l AND PCode = :p AND EDate = :t
        ORDER BY DeptCode, OccpCode, ECode, PaySlipType
    """), k)
    columns = list(result.keys())
    return {"columns": columns, "data": [[_cell(v) for v in r] for r in result.fetchall()],
            "date_columns": ["EDate", "DoB", "DoJ"], "datetime_columns": ["CreateDate", "UpdatedDate"],
            "persons_worked": _persons_worked(db, k),
            "period": {"code": p["code"], "name": p["name"], "to_date": p["to_date"].isoformat()}}


@router.get("/winsome_wages_export")
def winsome_wages_export(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Every processed row of one period for the PDF wages register (same columns as NBJCL)."""
    comp, loc = _scope(request.query_params.get("branch_id"))
    p = _period(db, loc, request.query_params.get("pcode"))
    k = {"c": comp, "l": loc, "p": p["code"], "t": p["to_date"]}
    rows = db.execute(text(f"""
        SELECT {", ".join(EXPORT_EXPR.get(c, c) for c in EXPORT_COLUMNS)} FROM PayWages
        WHERE CompCode = :c AND Location = :l AND PCode = :p AND EDate = :t
        ORDER BY PaySlipType DESC, SrlNo, ECode
    """), k)
    return {"data": _json_rows(rows), "persons_worked": _persons_worked(db, k), "period": {"code": p["code"], "name": p["name"],
                                                 "from_date": p["from_date"].isoformat(),
                                                 "to_date": p["to_date"].isoformat()}}
