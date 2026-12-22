"""
Winsome Entries > Layoff Entry — port of the legacy Smart-Eye Winsome form FrmLayOff onto the mirrored table
Atten_LayOff. The Winsome wages process (winsome_wages_process.sql) matches Layoff_HR to the attendance by
WDate + WShift + ECode and pays those hours at half rate instead of full.

As in legacy, an entry is a document keyed by (WDate, WShift, DeptCode, OcpCode): Fill lists the workers of the
web attendance (daily_attendance, user 2026-12-22) with the LOF Hr typed on top, the hours are adjusted per worker, and saving deletes
the document and re-inserts its lines. Everything but the hours is read here from daily_attendance, never from the client.

Not in legacy: layoff hours can't exceed the hours worked (legacy gave layoff to workers out on gate pass), dates
in a locked wages period are refused (same check as the Attendance Process), and an entry can be deleted.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.winsomeAttendanceProcess import _date, _locked
from src.hrms.winsomeWagesProcess import _scope, web_atten_sql

router = APIRouter()

DOC_KEY = "CompCode = :c AND Location = :l AND WDate = :d AND WShift = :s AND DeptCode = :dept AND OcpCode = :ocp"
IS_LOCKED = """EXISTS (SELECT 1 FROM PaySalaryPeriod p WHERE p.Code LIKE 'P%' AND p.Locked = 'Y'
               AND p.FromDate <= {d} AND p.ToDate >= {d})"""

# legacy view AttendanceReport, the columns Fill reads (its inner joins drop unmapped rows)
_DAY_IDS = """SELECT MAX(x.daily_atten_id) AS id FROM daily_attendance x JOIN spell_mst s ON s.spell_id = x.spell_id
              WHERE x.branch_id = :b AND x.attendance_date = :d AND s.spell_code = :s AND x.is_active = 1
                AND CAST(x.status_id AS UNSIGNED) = 3 GROUP BY x.eb_id"""
ATTEN_SQL = text(f"""
    SELECT a.entry_id, a.emp_code AS ecode, e.EName AS ename, e.Grade AS grade, a.Work_Type AS work_type, a.Work_HR AS work_hr,
           o.DeptName AS dept_name, o.OCPName AS ocp_name
    FROM ({web_atten_sql(_DAY_IDS)}) a
    JOIN PayOEMP e ON e.ECode = a.emp_code
    JOIN ODPT o ON o.DeptCode = a.dept_code AND o.OCPCode = a.ocp_code
    JOIN OUNIT u ON u.UCode = a.WUnit
    WHERE a.WDate = :d AND a.WShift = :s AND a.dept_code = :dept AND a.ocp_code = :ocp
    ORDER BY a.emp_code
""")


def _key(scope: tuple[str, str], src) -> dict:
    k = {"c": scope[0], "l": scope[1], "d": _date(src.get("wdate"), "wdate")}
    for name, field, label in (("s", "wshift", "Shift"), ("dept", "dept_code", "Department"),
                               ("ocp", "ocp_code", "Occupation")):
        k[name] = str(src.get(field) or "").strip()
        if not k[name]:
            raise HTTPException(status_code=400, detail=f"{label} can't be blank")
    return k


def _lines(rows) -> list[dict]:
    return [{**dict(r._mapping), **{h: float(r._mapping[h] or 0) for h in ("work_hr", "layoff_hr") if h in r._mapping}}
            for r in rows]


@router.get("/layoff_setup")
def layoff_setup(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Shifts, departments and the occupations of each department."""
    _scope(request.query_params.get("branch_id"))
    try:
        shifts = db.execute(text("SELECT SHIFTID, ShiftHrs FROM Shift ORDER BY StartTime, SHIFTID")).fetchall()
        ocps = db.execute(text("""
            SELECT DeptCode, MAX(DeptName) AS DeptName, OCPCode, MAX(OCPName) AS OCPName FROM ODPT
            GROUP BY DeptCode, OCPCode ORDER BY DeptCode, OCPCode
        """)).fetchall()
        depts = {r.DeptCode: (r.DeptName or "").strip() for r in ocps}
        return {"data": {
            "shifts": [{"value": r.SHIFTID, "label": f"{r.SHIFTID} ({float(r.ShiftHrs or 0):g} hrs)"} for r in shifts],
            "depts": [{"value": c, "label": f"{c} - {n}"} for c, n in depts.items()],
            "ocps": [{"dept_code": r.DeptCode, "value": r.OCPCode,
                      "label": f"{r.OCPCode} - {(r.OCPName or '').strip()}"} for r in ocps],
        }}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/layoff_list")
def layoff_list(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Documents, newest date first. `editable` = the date is not in a locked wages period."""
    scope = _scope(request.query_params.get("branch_id"))
    try:
        page = max(int(request.query_params.get("page") or 1), 1)
        limit = min(max(int(request.query_params.get("limit") or 10), 1), 500)
    except ValueError:
        raise HTTPException(status_code=400, detail="page and limit must be integers")
    search = (request.query_params.get("search") or "").strip()
    args = {"c": scope[0], "l": scope[1], "q": f"%{search}%" if search else None,
            "lim": limit, "off": (page - 1) * limit}
    docs = """
        FROM Atten_LayOff WHERE CompCode = :c AND Location = :l
          AND (:q IS NULL OR DeptName LIKE :q OR OcpName LIKE :q OR WShift LIKE :q
               OR DATE_FORMAT(WDate, '%d-%m-%Y') LIKE :q)
        GROUP BY WDate, WShift, DeptCode, OcpCode
    """
    try:
        total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {docs}) x"), args).scalar()
        rows = db.execute(text(f"""
            SELECT x.*, {IS_LOCKED.format(d='x.wdate')} AS locked FROM (
                SELECT WDate AS wdate, WShift AS wshift, DeptCode AS dept_code, MAX(DeptName) AS dept_name,
                       OcpCode AS ocp_code, MAX(OcpName) AS ocp_name, COUNT(*) AS line_count,
                       SUM(Layoff_HR) AS layoff_hr
                {docs} ORDER BY WDate DESC, WShift DESC, DeptCode, OcpCode LIMIT :lim OFFSET :off) x
            ORDER BY x.wdate DESC, x.wshift DESC, x.dept_code, x.ocp_code
        """), args).fetchall()
        data = []
        for r in rows:
            d = dict(r._mapping)
            d.update(layoff_hr=float(r.layoff_hr or 0), editable=not d.pop("locked"),
                     id=f"{r.wdate}|{r.wshift}|{r.dept_code}|{r.ocp_code}")
            data.append(d)
        return {"data": data, "total": int(total or 0), "page": page, "limit": limit}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/layoff_doc")
def layoff_doc(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Saved lines of one document (empty = no such document)."""
    k = _key(_scope(request.query_params.get("branch_id")), request.query_params)
    try:
        rows = db.execute(text(f"""
            SELECT Entry_ID AS entry_id, ECode AS ecode, EName AS ename,
                   IFNULL((SELECT MAX(e.Grade) FROM PayOEMP e WHERE e.ECode = Atten_LayOff.ECode), '') AS grade,
                   Work_Type AS work_type, Work_HR AS work_hr, Layoff_HR AS layoff_hr
            FROM Atten_LayOff WHERE {DOC_KEY} ORDER BY ECode
        """), k).fetchall()
        locked = db.execute(text(f"SELECT {IS_LOCKED.format(d=':d')}"), k).scalar()
        return {"data": _lines(rows), "editable": not locked}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/layoff_fill")
def layoff_fill(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Fill button: workers of the approved daily attendance for a date, shift, department and occupation."""
    k = {**_key(_scope(request.query_params.get("branch_id")), request.query_params),
         "b": int(request.query_params["branch_id"])}
    try:
        rows = [{c: ln[c] for c in ("entry_id", "ecode", "ename", "grade", "work_type", "work_hr")}
                for ln in _lines(db.execute(ATTEN_SQL, k))]
        return {"data": rows}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/layoff_save")
def layoff_save(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Replace one document. Body: {branch_id, wdate, wshift, dept_code, ocp_code, edit: bool,
    lines: [{ecode, layoff_hr}]}. Without `edit` an existing document is not overwritten."""
    body = parse_json_body(request)
    k = {**_key(_scope(body.get("branch_id")), body), "b": int(body["branch_id"])}
    lines = body.get("lines") or []
    if not lines:
        raise HTTPException(status_code=400, detail="Kindly enter at least one employee entry")
    try:
        _locked(db, k["d"])
        if not body.get("edit") and db.execute(text(f"SELECT 1 FROM Atten_LayOff WHERE {DOC_KEY} LIMIT 1"), k).first():
            raise HTTPException(status_code=409, detail="A layoff entry already exists for this date, shift, "
                                                        "department and occupation. Open that entry to change it.")
        workers = {r.ecode: r for r in db.execute(ATTEN_SQL, k)}
        rows, seen = [], set()
        for no, ln in enumerate(lines, 1):
            code = str(ln.get("ecode") or "").strip()
            w = workers.get(code)
            if w is None:
                raise HTTPException(status_code=400, detail=f"Line {no}: {code} is not in the approved daily attendance of "
                                                            "this date, shift, department and occupation")
            if code in seen:
                raise HTTPException(status_code=400, detail=f"Line {no}: {code} is entered twice")
            seen.add(code)
            try:
                hr = round(float(ln.get("layoff_hr") or 0), 2)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail=f"Line {no}: LOF Hr must be a number")
            if not 0 <= hr <= float(w.work_hr or 0):  # also catches nan
                raise HTTPException(status_code=400, detail=f"Line {no}: LOF Hr of {code} must be between 0 and the "
                                                            f"{float(w.work_hr or 0):g} hours worked")
            rows.append({**k, "entry": w.entry_id or "", "ecode": code, "ename": w.ename or "",
                         "dept_name": w.dept_name or "", "ocp_name": w.ocp_name or "", "work": w.work_hr or 0,
                         "hr": hr, "wtype": w.work_type, "user": str((token_data or {}).get("user_id") or "")})
        db.execute(text(f"DELETE FROM Atten_LayOff WHERE {DOC_KEY}"), k)
        # the legacy form leaves UnitCode to its column default, '1'
        db.execute(text("""
            INSERT INTO Atten_LayOff (CompCode, Location, UnitCode, Entry_ID, WDate, WShift, ECode, EName, DeptCode,
                DeptName, OcpCode, OcpName, Work_HR, Layoff_HR, Work_Type, CreatedDate, UserID, PCName)
            VALUES (:c, :l, '1', :entry, :d, :s, :ecode, :ename, :dept, :dept_name, :ocp, :ocp_name, :work, :hr,
                :wtype, NOW(), :user, 'VOWERP')
        """), rows)
        db.commit()
        return {"message": "Data Saved Successfully", "data": {"lines": len(rows)}}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/layoff_delete")
def layoff_delete(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Delete one whole document."""
    k = _key(_scope(request.query_params.get("branch_id")), request.query_params)
    try:
        _locked(db, k["d"])
        n = db.execute(text(f"DELETE FROM Atten_LayOff WHERE {DOC_KEY}"), k).rowcount
        if not n:
            raise HTTPException(status_code=404, detail="Layoff entry not found")
        db.commit()
        return {"message": f"Deleted {n} line(s)"}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
