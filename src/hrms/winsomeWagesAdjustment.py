"""
Winsome Entries > Wages Adjustment — port of the legacy Smart-Eye Winsome form FrmMAdj_ANG onto the mirrored
table PayM_Adjustment, which the Winsome wages process (winsome_wages_process.sql) reads by FNEDate.

As in legacy, an entry is a document keyed by (FNEDate, DeptCode, WShift) holding employee lines; saving deletes
the document and re-inserts its lines, and a fortnight earlier than the latest one entered is refused ("You can't
make Earlier/Same Day Entry" — the legacy compare lets the same date through, which is how a document is edited).
FNEDate is the to-date of a wages (P) period.

Only AdjPF (-> PFEarnAdj, WAGES slip) and AdjNPF (-> NPFEarnAdj, OT slip) reach the wages. Adj_HR and Adj_Amt are
kept because the legacy form has them, but no wages step reads them from this table.

Not in legacy: deleting a document, and moving one (`orig`) — legacy left the old copy behind, paid twice.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import bindparam
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.winsomeWagesProcess import UNIT_CODE, _scope

router = APIRouter()

DOC_KEY = "CompCode = :c AND Location = :l AND FNEDate = :fne AND DeptCode = :dept AND WShift = :shift"
# payload key -> (column, label, limit of the column: Adj_HR 18,2 / Adj_Amt 6,3 / AdjNPF, AdjPF 7,2)
AMOUNTS = {
    "adj_hr": ("Adj_HR", "Adj HR", 999.99, 2),
    "adj_amt": ("Adj_Amt", "Adj Amt", 999.999, 3),
    "npf_amt": ("AdjNPF", "NPF Amt", 99999.99, 2),
    "pf_amt": ("AdjPF", "PF Amt", 99999.99, 2),
}
AMOUNT_COLS = ", ".join(f"{col} AS {key}" for key, (col, *_) in AMOUNTS.items())

EMPLOYEES_SQL = text("""
    SELECT e.ECode, MAX(e.EName) AS EName, MAX(e.Active) AS Active FROM PayOEMP e
    WHERE e.CompCode = :c AND e.ECode IN :codes GROUP BY e.ECode
""").bindparams(bindparam("codes", expanding=True))


def _iso(v, name: str = "fne_date") -> date:
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{name} must be a date (YYYY-MM-DD)")


def _doc_key(scope: tuple[str, str], src) -> dict:
    """Key of one document from a dict-like (query params or the `orig` object)."""
    k = {"c": scope[0], "l": scope[1], "fne": _iso(src.get("fne_date")),
         "dept": str(src.get("dept_code") or "").strip(), "shift": str(src.get("wshift") or "").strip()}
    if not k["dept"]:
        raise HTTPException(status_code=400, detail="Department can't be blank")
    if not k["shift"]:
        raise HTTPException(status_code=400, detail="Shift can't be blank")
    return k


def _last_fne(db: Session, scope: tuple[str, str]) -> date | None:
    return db.execute(text("SELECT MAX(FNEDate) FROM PayM_Adjustment WHERE CompCode = :c AND Location = :l"),
                      {"c": scope[0], "l": scope[1]}).scalar()


def _check_open(last: date | None, fne: date) -> None:
    if last and last > fne:
        raise HTTPException(status_code=409, detail=f"Previous FNE date is {last:%d/%m/%Y}. "
                                                    "You can't make or change an earlier entry.")


def _amount(line: dict, key: str, no: int) -> float:
    _, label, limit, digits = AMOUNTS[key]
    try:
        n = round(float(line.get(key) or 0), digits)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"Line {no}: {label} must be a number")
    if not abs(n) <= limit:  # also catches nan
        raise HTTPException(status_code=400, detail=f"Line {no}: {label} must be between -{limit:g} and {limit:g}")
    return n


@router.get("/wages_adj_setup")
def wages_adj_setup(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Fortnights still open for entry, departments, shifts and active employees."""
    scope = _scope(request.query_params.get("branch_id"))
    try:
        last = _last_fne(db, scope)
        periods = db.execute(text("""
            SELECT ToDate, MAX(Name) AS Name FROM PaySalaryPeriod
            WHERE Location = :l AND Code LIKE 'P%' AND ToDate >= :last GROUP BY ToDate ORDER BY ToDate DESC
        """), {"l": scope[1], "last": last or date(1900, 1, 1)}).fetchall()
        depts = db.execute(text("""
            SELECT DeptCode, MAX(DeptName) AS DeptName FROM ODPT GROUP BY DeptCode ORDER BY DeptCode
        """)).fetchall()
        shifts = db.execute(text("SELECT SHIFTID, ShiftHrs FROM Shift ORDER BY StartTime, SHIFTID")).fetchall()
        employees = db.execute(text("""
            SELECT ECode, MAX(EName) AS EName FROM PayOEMP WHERE CompCode = :c AND Active = 'Y'
            GROUP BY ECode ORDER BY ECode
        """), {"c": scope[0]}).fetchall()
        return {"data": {
            "last_fne": last.isoformat() if last else None,
            "periods": [{"value": r.ToDate.isoformat(), "label": f"{r.ToDate:%d-%m-%Y} ({r.Name})"} for r in periods],
            "depts": [{"value": r.DeptCode, "label": f"{r.DeptCode} - {(r.DeptName or '').strip()}"} for r in depts],
            "shifts": [{"value": r.SHIFTID, "label": f"{r.SHIFTID} ({float(r.ShiftHrs or 0):g} hrs)"} for r in shifts],
            "employees": [{"value": r.ECode, "label": f"{r.ECode} - {(r.EName or '').strip()}"} for r in employees],
        }}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/wages_adj_list")
def wages_adj_list(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Documents, newest fortnight first. `editable` = not earlier than the latest fortnight entered."""
    scope = _scope(request.query_params.get("branch_id"))
    try:
        page = max(int(request.query_params.get("page") or 1), 1)
        limit = min(max(int(request.query_params.get("limit") or 10), 1), 500)
    except ValueError:
        raise HTTPException(status_code=400, detail="page and limit must be integers")
    search = (request.query_params.get("search") or "").strip()
    try:
        last = _last_fne(db, scope)
        args = {"c": scope[0], "l": scope[1], "s": f"%{search}%" if search else None,
                "lim": limit, "off": (page - 1) * limit}
        docs = """
            FROM PayM_Adjustment WHERE CompCode = :c AND Location = :l
              AND (:s IS NULL OR DeptCode LIKE :s OR DeptName LIKE :s OR DATE_FORMAT(FNEDate, '%d-%m-%Y') LIKE :s)
            GROUP BY FNEDate, DeptCode, WShift
        """
        total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {docs}) d"), args).scalar()
        rows = db.execute(text(f"""
            SELECT FNEDate AS fne_date, DeptCode AS dept_code, MAX(DeptName) AS dept_name, WShift AS wshift,
                   COUNT(*) AS line_count, SUM(Adj_HR) AS adj_hr, SUM(Adj_Amt) AS adj_amt,
                   SUM(AdjNPF) AS npf_amt, SUM(AdjPF) AS pf_amt
            {docs} ORDER BY FNEDate DESC, DeptCode, WShift LIMIT :lim OFFSET :off
        """), args).fetchall()
        return {"data": [
            {**dict(r._mapping), **{k: float(getattr(r, k) or 0) for k in AMOUNTS},
             "id": f"{r.fne_date}|{r.dept_code}|{r.wshift}", "editable": r.fne_date >= last}
            for r in rows
        ], "total": int(total or 0), "page": page, "limit": limit}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/wages_adj_doc")
def wages_adj_doc(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Lines of one document (empty = no such document)."""
    scope = _scope(request.query_params.get("branch_id"))
    k = _doc_key(scope, request.query_params)
    try:
        # bulk-loaded documents carry LineID 1 on every line, hence the ECode tie-break
        rows = db.execute(text(f"""
            SELECT ECode AS ecode, EName AS ename, {AMOUNT_COLS}
            FROM PayM_Adjustment WHERE {DOC_KEY} ORDER BY LineID, ECode
        """), k).fetchall()
        last = _last_fne(db, scope)
        return {"data": [{**dict(r._mapping), **{a: float(getattr(r, a) or 0) for a in AMOUNTS}} for r in rows],
                "editable": not last or k["fne"] >= last}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/wages_adj_save")
def wages_adj_save(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Replace one document. Body: {branch_id, fne_date, dept_code, wshift,
    orig?: {fne_date, dept_code, wshift} (key of the document being edited),
    lines: [{ecode, adj_hr, adj_amt, npf_amt, pf_amt}]}."""
    body = parse_json_body(request)
    scope = _scope(body.get("branch_id"))
    k = _doc_key(scope, body)
    orig = _doc_key(scope, body["orig"]) if body.get("orig") else None
    lines = body.get("lines") or []
    if not lines:
        raise HTTPException(status_code=400, detail="Kindly enter at least one employee entry")
    try:
        last = _last_fne(db, scope)
        _check_open(last, k["fne"])
        if orig:
            _check_open(last, orig["fne"])
        if not db.execute(text("SELECT 1 FROM PaySalaryPeriod WHERE Location = :l AND Code LIKE 'P%' "
                               "AND ToDate = :fne LIMIT 1"), k).first():
            raise HTTPException(status_code=400, detail=f"{k['fne']:%d/%m/%Y} is not the end of a wages fortnight")
        dept_name = db.execute(text("SELECT MAX(DeptName) FROM ODPT WHERE DeptCode = :dept"), k).scalar()
        if dept_name is None:
            raise HTTPException(status_code=400, detail=f"Department {k['dept']} not found")
        if not db.execute(text("SELECT 1 FROM Shift WHERE SHIFTID = :shift LIMIT 1"), k).first():
            raise HTTPException(status_code=400, detail=f"Shift {k['shift']} not found")

        existing = {r.ECode for r in db.execute(
            text(f"SELECT ECode FROM PayM_Adjustment WHERE {DOC_KEY}"), orig or k)}
        # a new entry (or a move) must not silently wipe out another document
        if orig != k and db.execute(text(f"SELECT 1 FROM PayM_Adjustment WHERE {DOC_KEY} LIMIT 1"), k).first():
            raise HTTPException(status_code=409, detail="An entry already exists for this fortnight, department "
                                                        "and shift. Open that entry to change it.")
        codes = [str(ln.get("ecode") or "").strip() for ln in lines]
        emps = {r.ECode: r for r in db.execute(EMPLOYEES_SQL, {"c": scope[0], "codes": codes})}
        rows, seen = [], {}
        for no, (ln, code) in enumerate(zip(lines, codes), 1):
            if not code:
                raise HTTPException(status_code=400, detail=f"Kindly enter Employee Code/Name, in line no. {no}")
            if code in seen:
                raise HTTPException(status_code=400, detail=f"Line {no}: employee {code} already selected in line "
                                                            f"no. {seen[code]}")
            seen[code] = no
            emp = emps.get(code)
            if emp is None or (emp.Active != "Y" and code not in existing):
                raise HTTPException(status_code=400, detail=f"Line {no}: {code} is not an active employee")
            rows.append({**k, "unit": UNIT_CODE, "dept_name": dept_name, "line": no, "ecode": code,
                         "ename": emp.EName or "", "user": str((token_data or {}).get("user_id") or ""),
                         **{a: _amount(ln, a, no) for a in AMOUNTS}})

        db.execute(text(f"DELETE FROM PayM_Adjustment WHERE {DOC_KEY}"), orig or k)
        # ShiftHR is not written by the legacy form either (0 in every row)
        db.execute(text("""
            INSERT INTO PayM_Adjustment (CompCode, Location, UnitCode, FNEDate, DeptCode, DeptName, WShift, ShiftHR,
                LineID, ECode, EName, Adj_HR, Adj_Amt, AdjNPF, AdjPF, EffDate, CreateDate, UpdatedDate, PCName, UserID)
            VALUES (:c, :l, :unit, :fne, :dept, :dept_name, :shift, 0, :line, :ecode, :ename, :adj_hr, :adj_amt,
                :npf_amt, :pf_amt, :fne, NOW(), '1900-01-01', 'VOWERP', :user)
        """), rows)
        db.commit()
        return {"message": "Data Saved Successfully", "data": {"lines": len(rows)}}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/wages_adj_delete")
def wages_adj_delete(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Delete one whole document of the latest fortnight entered (or later)."""
    scope = _scope(request.query_params.get("branch_id"))
    k = _doc_key(scope, request.query_params)
    try:
        _check_open(_last_fne(db, scope), k["fne"])
        n = db.execute(text(f"DELETE FROM PayM_Adjustment WHERE {DOC_KEY}"), k).rowcount
        if not n:
            raise HTTPException(status_code=404, detail="Entry not found")
        db.commit()
        return {"message": f"Deleted {n} line(s)"}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
