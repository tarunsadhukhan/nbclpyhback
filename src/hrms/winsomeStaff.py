"""
STAFF menu of Winsome — ports of two legacy Smart-Eye Winsome forms onto the mirrored tables:
  Salary Rate Setup  FrmPayOSAL_WIL    PayOSAL    monthly rates per effective date (M. End Date)
  Staff Attendance   FrmPayMAtten_WIL  PayMAtten  days and adjustments per salary month

As in legacy, an entry is a document for one date / salary month and one E-Group + Sub Group of Grade STAFF; saving
deletes the document and re-inserts its lines. Rates can't be entered or changed earlier than the latest date entered
for the group; attendance can't be changed once its salary month is locked. Names, departments, absent and payable
days are worked out here, never taken from the client.

Left out: leave days from PayOLAP and the P.Tax slabs (both tables are empty) and the Holiday column (always 0, and
the legacy calculation ignores it). Not in legacy: an entry can be deleted, and days over the month are refused at
save (legacy only checked them while typing).
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.winsomeAttendanceProcess import _date
from src.hrms.winsomeWagesProcess import _scope

router = APIRouter()

GROUP = "CompCode = :c AND Location = :l AND Grade = 'STAFF' AND EGroup = :eg AND SubGroup = :sg"
RATE_NUMS = {"BasicAmt": 9999999.99, "DAAmt": 9999999.99, "HRAPer": 100, "HRD": 9999999.99, "FRent": 999.99}
RATE_FLAGS = ("PF", "PFC", "FPC", "ESI", "PTax", "TDS", "PF12")
DAYS = ("PresentDay", "RestDay", "PLDay", "CLDay", "SLDay")
AMOUNTS = {"PFAdj": 99999.99, "NPFAdj": 99999.99, "Chanda": 99999.99, "TDSAmt": 99999.99, "Advance": 99999.99,
           "SH_PAY": 99999.99, "EXCESS": 99999.99, "OT_Hrs": 999.99}
# latest salary rate of each employee on or before :t
LATEST_RATE = """(SELECT x.* FROM PayOSAL x JOIN (SELECT ECode, MAX(EDate) d FROM PayOSAL WHERE EDate <= :t
                  GROUP BY ECode) m ON m.ECode = x.ECode AND m.d = x.EDate)"""


def _key(src) -> dict:
    scope = _scope(src.get("branch_id"))
    k = {"c": scope[0], "l": scope[1], "eg": str(src.get("egroup") or "").strip(),
         "sg": str(src.get("sub_group") or "").strip()}
    if not k["eg"] or not k["sg"]:
        raise HTTPException(status_code=400, detail="Sub Group can't be blank")
    return k


def _paging(q) -> dict:
    try:
        page, limit = max(int(q.get("page") or 1), 1), min(max(int(q.get("limit") or 10), 1), 500)
    except ValueError:
        raise HTTPException(status_code=400, detail="page and limit must be integers")
    search = (q.get("search") or "").strip()
    return {"page": page, "lim": limit, "off": (page - 1) * limit, "q": f"%{search}%" if search else None}


def _num(line: dict, field: str, lo: float, hi: float, no: int, places: int = 2) -> float:
    try:
        v = round(float(line.get(field) or 0), places)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"Line {no}: {field} must be a number")
    if not lo <= v <= hi:  # also catches nan
        raise HTTPException(status_code=400, detail=f"Line {no}: {field} must be between {lo:g} and {hi:g}")
    return v


def _employees(db: Session, k: dict) -> dict:
    """Active employees of the group."""
    return {r.ECode: r for r in db.execute(text(f"""
        SELECT ECode, EName, DeptCode, OcpCode FROM PayOEMP WHERE {GROUP} AND Active = 'Y' ORDER BY DeptCode, ECode
    """), k)}


def _codes(lines: list, known, what: str) -> list[str]:
    """Employee code of each line: known and not repeated."""
    if not lines:
        raise HTTPException(status_code=400, detail=f"Kindly enter at least one employee {what}")
    seen: dict[str, int] = {}
    for no, ln in enumerate(lines, 1):
        code = str(ln.get("ecode") or "").strip()
        if code not in known:
            raise HTTPException(status_code=400, detail=f"Line {no}: {code or 'employee'} is not an active employee "
                                                        "of this group" + (" with a salary rate" if what == "entry" else ""))
        if code in seen:
            raise HTTPException(status_code=400, detail=f"Line {no}: {code} is already entered in line {seen[code]}")
        seen[code] = no
    return list(seen)


def _plain(r) -> dict:
    return {c: float(v) if hasattr(v, "quantize") else v for c, v in r._mapping.items()}


def _run(db: Session, fn):
    """Run a write: commit, or roll back and report."""
    try:
        out = fn()
        db.commit()
        return out
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


def _user(token_data) -> str:
    return str((token_data or {}).get("user_id") or "")


@router.get("/staff_setup")
def staff_setup(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Staff groups that have active employees, and the salary months open for entry (oldest first)."""
    scope = _scope(request.query_params.get("branch_id"))
    a = {"c": scope[0], "l": scope[1]}
    try:
        groups = db.execute(text("""SELECT EGroup, SubGroup, COUNT(*) AS n FROM PayOEMP WHERE CompCode = :c
            AND Location = :l AND Grade = 'STAFF' AND Active = 'Y' GROUP BY EGroup, SubGroup ORDER BY 1, 2"""), a)
        periods = db.execute(text("""SELECT Code, Name, FromDate, ToDate FROM PaySalaryPeriod WHERE CompCode = :c
            AND Location = :l AND Code LIKE 'S%' AND Locked = 'N' ORDER BY FromDate LIMIT 5"""), a)
        return {"data": {
            "groups": [{"value": f"{g.EGroup}|{g.SubGroup}", "label": f"{g.EGroup} / {g.SubGroup} ({g.n})"}
                       for g in groups],
            "periods": [{"value": p.ToDate.isoformat(), "label": f"{p.ToDate:%d-%m-%Y} ({p.Name})"} for p in periods]}}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ---------- Salary Rate Setup ----------

def _last_rate_date(db: Session, k: dict):
    return db.execute(text(f"SELECT MAX(EDate) FROM PayOSAL WHERE {GROUP}"), k).scalar()


def _check_rate_date(db: Session, k: dict) -> None:
    last = _last_rate_date(db, k)
    if last and k["d"] < last:
        raise HTTPException(status_code=409, detail=f"Rates of this group are entered up to {last:%d-%m-%Y}. "
                                                    "An earlier date can't be entered or changed.")


@router.get("/rate_list")
def rate_list(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Rate entries, newest first. Only the latest date of each group is editable."""
    scope = _scope(request.query_params.get("branch_id"))
    p = _paging(request.query_params)
    a = {**p, "c": scope[0], "l": scope[1]}
    docs = """FROM PayOSAL s WHERE CompCode = :c AND Location = :l AND Grade = 'STAFF' AND (:q IS NULL
        OR SubGroup LIKE :q OR EGroup LIKE :q OR DATE_FORMAT(EDate, '%d-%m-%Y') LIKE :q) GROUP BY EDate, EGroup, SubGroup"""
    try:
        total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {docs}) x"), a).scalar()
        last = {(r.EGroup, r.SubGroup): r.d for r in db.execute(text("""SELECT EGroup, SubGroup, MAX(EDate) d
            FROM PayOSAL WHERE CompCode = :c AND Location = :l AND Grade = 'STAFF' GROUP BY EGroup, SubGroup"""), a)}
        rows = db.execute(text(f"""SELECT EDate AS edate, EGroup AS egroup, SubGroup AS sub_group, COUNT(*) AS line_count,
            SUM(BasicAmt) AS basic, SUM(DAAmt) AS da {docs} ORDER BY EDate DESC, EGroup, SubGroup LIMIT :lim OFFSET :off"""), a)
        return {"data": [{**_plain(r), "id": f"{r.edate}|{r.egroup}|{r.sub_group}",
                          "editable": r.edate == last[r.egroup, r.sub_group]} for r in rows],
                "total": int(total or 0), "page": p["page"], "limit": p["lim"]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/rate_doc")
def rate_doc(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Saved lines of one entry (empty = none), and the employees of the group with the rate in force on the date."""
    q = request.query_params
    k = {**_key(q), "d": _date(q.get("edate"), "edate")}
    cols = ", ".join((*RATE_NUMS, *RATE_FLAGS))
    try:
        lines = db.execute(text(f"""SELECT ECode AS ecode, IFNULL((SELECT MAX(EName) FROM PayOEMP e
            WHERE e.ECode = PayOSAL.ECode), '') AS ename, {cols} FROM PayOSAL WHERE {GROUP} AND EDate = :d
            ORDER BY ECode"""), k).fetchall()
        staff = db.execute(text(f"""SELECT e.ECode AS ecode, e.EName AS ename,
            {', '.join(f'IFNULL(r.{c}, 0) AS {c}' for c in RATE_NUMS)}, {', '.join(f"IFNULL(r.{c}, 'N') AS {c}" for c in RATE_FLAGS)}
            FROM PayOEMP e LEFT JOIN {LATEST_RATE} r ON r.ECode = e.ECode
            WHERE e.CompCode = :c AND e.Location = :l AND e.Grade = 'STAFF' AND e.EGroup = :eg AND e.SubGroup = :sg
              AND e.Active = 'Y' ORDER BY e.ECode"""), {**k, "t": k["d"]}).fetchall()
        last = _last_rate_date(db, k)
        return {"data": {"lines": [_plain(r) for r in lines], "staff": [_plain(r) for r in staff],
                         "editable": not last or k["d"] >= last, "last_date": last.isoformat() if last else None}}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/rate_save")
def rate_save(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Replace one rate entry. Body: {branch_id, edate, egroup, sub_group, edit, lines: [{ecode, BasicAmt, DAAmt,
    HRAPer, HRD, FRent, PF, PFC, FPC, ESI, PTax, TDS, PF12}]}. Without `edit` an existing entry is not overwritten."""
    body = parse_json_body(request)
    k = {**_key(body), "d": _date(body.get("edate"), "edate")}
    lines = body.get("lines") or []

    def write():
        _check_rate_date(db, k)
        old = {r.ECode: r.CreateDate for r in db.execute(text(
            f"SELECT ECode, CreateDate FROM PayOSAL WHERE {GROUP} AND EDate = :d"), k)}
        if old and not body.get("edit"):
            raise HTTPException(status_code=409, detail="Rates are already entered for this date and group. "
                                                        "Open that entry to change it.")
        rows = []
        for no, (code, ln) in enumerate(zip(_codes(lines, {**_employees(db, k), **old}, "salary rate"), lines), 1):
            nums = {f: _num(ln, f, 0, hi, no) for f, hi in RATE_NUMS.items()}
            if nums["BasicAmt"] <= 0:
                raise HTTPException(status_code=400, detail=f"Line {no}: please enter the Basic Amount")
            rows.append({**k, **nums, **{f: "Y" if ln.get(f) == "Y" else "N" for f in RATE_FLAGS}, "e": code,
                         "fr": k["d"].replace(day=1), "created": old.get(code), "user": _user(token_data)})
        cols = (*RATE_NUMS, *RATE_FLAGS)
        db.execute(text(f"DELETE FROM PayOSAL WHERE {GROUP} AND EDate = :d"), k)
        db.execute(text(f"""INSERT INTO PayOSAL (CompCode, Location, SType, Grade, EGroup, SubGroup, ECode, EDate,
            FromDate, {', '.join(cols)}, CreateDate, UpdatedDate, PCName, UserID)
            VALUES (:c, :l, 'SALARY', 'STAFF', :eg, :sg, :e, :d, :fr, {', '.join(':' + c for c in cols)},
            IFNULL(:created, NOW()), NOW(), 'VOWERP', :user)"""), rows)
        return {"message": "Data Saved Successfully", "data": {"lines": len(rows)}}

    return _run(db, write)


@router.delete("/rate_delete")
def rate_delete(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Delete the latest rate entry of a group; the rates before it apply again."""
    q = request.query_params
    k = {**_key(q), "d": _date(q.get("edate"), "edate")}

    def write():
        _check_rate_date(db, k)
        n = db.execute(text(f"DELETE FROM PayOSAL WHERE {GROUP} AND EDate = :d"), k).rowcount
        if not n:
            raise HTTPException(status_code=404, detail="Salary rate entry not found")
        return {"message": f"Deleted {n} line(s)"}

    return _run(db, write)


# ---------- Staff Attendance ----------

def _period(db: Session, k: dict):
    p = db.execute(text("""SELECT Code, Name, FromDate, ToDate, Locked FROM PaySalaryPeriod
        WHERE CompCode = :c AND Location = :l AND Code LIKE 'S%' AND ToDate = :d"""), k).first()
    if not p:
        raise HTTPException(status_code=400, detail="Please select the salary month")
    return p


def _check_month(db: Session, k: dict):
    p = _period(db, k)
    if p.Locked == "Y":
        raise HTTPException(status_code=409, detail=f"Salary month {p.Name} is locked, modification is not allowed.")
    return p


@router.get("/attn_list")
def attn_list(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Attendance entries, newest month first."""
    scope = _scope(request.query_params.get("branch_id"))
    p = _paging(request.query_params)
    a = {**p, "c": scope[0], "l": scope[1]}
    docs = """FROM PayMAtten WHERE CompCode = :c AND Location = :l AND Grade = 'STAFF' AND (:q IS NULL
        OR SubGroup LIKE :q OR EGroup LIKE :q OR DATE_FORMAT(EDate, '%d-%m-%Y') LIKE :q) GROUP BY EDate, EGroup, SubGroup"""
    try:
        total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {docs}) x"), a).scalar()
        is_open = {r.ToDate for r in db.execute(text("""SELECT ToDate FROM PaySalaryPeriod WHERE CompCode = :c
            AND Location = :l AND Code LIKE 'S%' AND Locked = 'N'"""), a)}
        rows = db.execute(text(f"""SELECT EDate AS edate, EGroup AS egroup, SubGroup AS sub_group, COUNT(*) AS line_count,
            SUM(PresentDay) AS present, SUM(AbsentDay) AS absent, SUM(PayableDay) AS payable, SUM(OT_Hrs) AS ot
            {docs} ORDER BY EDate DESC, EGroup, SubGroup LIMIT :lim OFFSET :off"""), a)
        return {"data": [{**_plain(r), "id": f"{r.edate}|{r.egroup}|{r.sub_group}", "editable": r.edate in is_open}
                         for r in rows], "total": int(total or 0), "page": p["page"], "limit": p["lim"]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/attn_doc")
def attn_doc(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Saved lines of one entry (empty = none), and the employees Fill lists: active, in the group, with a salary rate.
    Their TDS starts from the last month entered, as legacy."""
    q = request.query_params
    k = {**_key(q), "d": _date(q.get("edate"), "edate")}
    try:
        p = _period(db, k)
        lines = db.execute(text(f"""SELECT ECode AS ecode, IFNULL((SELECT MAX(EName) FROM PayOEMP e
            WHERE e.ECode = PayMAtten.ECode), '') AS ename, {', '.join((*DAYS, 'AdjDay', *AMOUNTS))}, CalculativeDay
            FROM PayMAtten WHERE {GROUP} AND EDate = :d ORDER BY DeptCode, OcpCode, ECode"""), k).fetchall()
        staff = db.execute(text(f"""SELECT e.ECode AS ecode, e.EName AS ename, IFNULL((SELECT a.TDSAmt FROM PayMAtten a
                WHERE a.ECode = e.ECode AND a.EDate <= :t ORDER BY a.EDate DESC LIMIT 1), 0) AS TDSAmt
            FROM PayOEMP e JOIN {LATEST_RATE} r ON r.ECode = e.ECode
            WHERE e.CompCode = :c AND e.Location = :l AND e.Grade = 'STAFF' AND e.EGroup = :eg AND e.SubGroup = :sg
              AND e.Active = 'Y' ORDER BY e.DeptCode, e.ECode"""), {**k, "t": k["d"]}).fetchall()
        return {"data": {"lines": [_plain(r) for r in lines], "staff": [_plain(r) for r in staff],
                         "editable": p.Locked != "Y", "days": p.ToDate.day}}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/attn_save")
def attn_save(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Replace one attendance entry. Body: {branch_id, edate, egroup, sub_group, cal_days, edit, lines: [{ecode,
    PresentDay, RestDay, PLDay, CLDay, SLDay, AdjDay, PFAdj, NPFAdj, Chanda, TDSAmt, Advance, SH_PAY, EXCESS, OT_Hrs}]}."""
    body = parse_json_body(request)
    k = {**_key(body), "d": _date(body.get("edate"), "edate")}
    lines = body.get("lines") or []

    def write():
        p = _check_month(db, k)
        month = p.ToDate.day
        try:
            cal = round(float(body.get("cal_days") or 0), 3)
        except (TypeError, ValueError):
            cal = 0
        if not 0 < cal <= 31:
            raise HTTPException(status_code=400, detail="Please enter Calculative Days (1 to 31)")
        old = {r.ECode: r for r in db.execute(text(
            f"SELECT ECode, DeptCode, OcpCode, CreateDate FROM PayMAtten WHERE {GROUP} AND EDate = :d"), k)}
        if old and not body.get("edit"):
            raise HTTPException(status_code=409, detail="Attendance is already entered for this month and group. "
                                                        "Open that entry to change it.")
        rated = {r[0] for r in db.execute(text("SELECT DISTINCT ECode FROM PayOSAL WHERE EDate <= :d"), k)}
        staff = {**old, **{c: e for c, e in _employees(db, k).items() if c in rated}}
        rows = []
        for no, (code, ln) in enumerate(zip(_codes(lines, staff, "entry"), lines), 1):
            days = {f: _num(ln, f, 0, month, no, 3 if f == "PresentDay" else 2) for f in DAYS}
            absent = round(month - sum(days.values()), 3)
            if absent < 0:
                raise HTTPException(status_code=400, detail=f"Line {no}: days of {code} can't be more than the {month} "
                                                            "days of the month")
            adj = _num(ln, "AdjDay", -31, 31, no)
            payable = round(month + adj - absent, 3)
            if payable < 0:
                raise HTTPException(status_code=400, detail=f"Line {no}: payable days of {code} can't be negative")
            rows.append({
                **k, **days, **{f: _num(ln, f, -hi, hi, no) for f, hi in AMOUNTS.items()}, "AdjDay": adj,
                "TotalDay": month, "AbsentDay": absent, "PayableDay": payable, "CalculativeDay": cal, "no": no,
                "pc": p.Code, "e": code, "dept": staff[code].DeptCode or "", "ocp": staff[code].OcpCode or "",
                "fy": f"{(y := k['d'].year - (k['d'].month < 4))}-{(y + 1) % 100:02d}",
                "created": old[code].CreateDate if code in old else None, "user": _user(token_data)})
        cols = (*DAYS, "AdjDay", "TotalDay", "AbsentDay", "PayableDay", "CalculativeDay", *AMOUNTS)
        db.execute(text(f"DELETE FROM PayMAtten WHERE {GROUP} AND EDate = :d"), k)
        db.execute(text(f"""INSERT INTO PayMAtten (CompCode, Location, FYear, PCode, EDate, LineID, WType, Grade, EGroup,
            SubGroup, DeptCode, OcpCode, ECode, DayOff, Holiday, {', '.join(cols)}, CreateDate, UpdatedDate, PCName, UserID)
            VALUES (:c, :l, :fy, :pc, :d, :no, 'DUTY', 'STAFF', :eg, :sg, :dept, :ocp, :e, '', 0,
            {', '.join(':' + c for c in cols)}, IFNULL(:created, NOW()), NOW(), 'VOWERP', :user)"""), rows)
        return {"message": "Data Saved Successfully", "data": {"lines": len(rows)}}

    return _run(db, write)


@router.delete("/attn_delete")
def attn_delete(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Delete one attendance entry of an open salary month."""
    q = request.query_params
    k = {**_key(q), "d": _date(q.get("edate"), "edate")}

    def write():
        _check_month(db, k)
        n = db.execute(text(f"DELETE FROM PayMAtten WHERE {GROUP} AND EDate = :d"), k).rowcount
        if not n:
            raise HTTPException(status_code=404, detail="Attendance entry not found")
        return {"message": f"Deleted {n} line(s)"}

    return _run(db, write)
