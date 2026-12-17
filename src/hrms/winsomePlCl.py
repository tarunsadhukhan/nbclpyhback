"""
Winsome Entries > PL / CL — port of the legacy Smart-Eye Winsome form FrmLeaveCLPL_WIL onto the mirrored table
PayJOLeave (LeaveType 'PL/CL'). The Winsome wages process pays the lines whose FNEDate is its fortnight, and the
attendance process reads the dates.

As in legacy: an entry (DocEntry) holds one line per worker for one fortnight, the days are paid at 8 hours of
basic + increment + DA, the basic rate can be typed over on the line, PL / CL can't exceed the balance, and no
fortnight that is locked or earlier than the latest one entered can be changed. Only MILL-WORKMEN: staff have no
wages rate, so the legacy form could not take them either. Amounts and balances are worked out here, never taken
from the client; a line that is not changed keeps its saved figures.

Not in legacy: a worker can't get leave twice for the same dates, and an entry can be deleted. A line is either PL
or CL, for every day from From to To (legacy forced the same by checking the typed days).
"""

from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.winsomeAttendanceProcess import _date
from src.hrms.winsomeWagesProcess import _scope

router = APIRouter()

GRADE = "MILL-WORKMEN"
FORM = "FrmLeaveCLPL_WIL"
DOC = "CompCode = :c AND Location = :l AND FrmName = 'FrmLeaveCLPL_WIL' AND DocEntry = :doc"
# a fortnight open for entry: not locked, and none later has been entered (over every leave form, as legacy)
OPEN_PERIODS = """
    SELECT p.Code, p.Name, p.FromDate, p.ToDate FROM PaySalaryPeriod p
    WHERE p.CompCode = :c AND p.Location = :l AND p.Code LIKE 'P%' AND p.Locked = 'N'
      AND p.ToDate >= (SELECT IFNULL(MAX(FNEDate), '1900-01-01') FROM PayJOLeave)
"""
AMOUNTS = ("FBasicRate_48", "FBasicRate", "BasicAmt", "FBasicInc", "BasicInc", "DARate", "DAAmt", "TotalEarn",
           "PF_833", "FPF_167", "ESI_0075", "TotalDed", "NETPay", "ROff", "NETPayable")


def _pay(days: int, rate48: Decimal, w) -> dict:
    """The form's Calculation(): pay of `days` leave days for worker rates `w`."""
    def r(x, places="0.01"):
        return Decimal(x).quantize(Decimal(places), ROUND_HALF_UP)

    hours = days * 8
    # multiply first: 78.35 * 72 / 48 is exactly 117.525, the rounded rate is not
    basic, inc, da = (r(amt * hours / hr) if hr else Decimal(0) for amt, hr in (
        (rate48, w["basic_hr"]), (w["inc"], w["inc_hr"]), (w["da"], w["da_hr"])))
    earn = basic + inc + da
    retired = w["egroup"].upper() == "RETIRE"
    pf = Decimal(0) if retired else r(earn * Decimal("0.0833"), "1")
    fpf = Decimal(0) if retired else r(earn * Decimal("0.0167"), "1")
    esi = (earn * Decimal("0.0075")).quantize(Decimal(1), ROUND_CEILING)
    net = earn - pf - fpf - esi
    payable = r(net, "1")
    return dict(zip(AMOUNTS, (
        rate48, r(rate48 / w["basic_hr"], "0.000001"), basic,
        r(w["inc"] / w["inc_hr"], "0.000001") if w["inc_hr"] else Decimal(0), inc,
        r(w["da"] / w["da_hr"], "0.000001") if w["da_hr"] else Decimal(0), da,
        earn, pf, fpf, esi, pf + fpf + esi, net, payable - net, payable)))


def _workers(db: Session, scope, fne: date, doc: int) -> dict[str, dict]:
    """Active workmen (plus those already on entry `doc`) with today's rates and the PL / CL balance as of
    fortnight `fne`, leaving out what entry `doc` itself takes."""
    rows = db.execute(text("""
        WITH m AS (SELECT ECode, MAX(EDate) d FROM PayLeaveDetails WHERE EDate <= :t GROUP BY ECode),
        bal AS (SELECT ECode, SUM(PL) PL, SUM(CL) CL FROM (
            SELECT x.ECode, x.ClPL PL, x.ClCL CL FROM PayLeaveDetails x JOIN m ON m.ECode = x.ECode AND m.d = x.EDate
            UNION ALL
            SELECT x.ECode, -x.PL, -x.CL FROM PayJOLeave x JOIN m ON m.ECode = x.ECode
            WHERE x.FNEDate >= m.d AND x.FNEDate <= :t AND x.DocEntry <> :doc
            UNION ALL
            SELECT x.ECode, -x.PL, -x.CL FROM PayLeaveAdj x JOIN m ON m.ECode = x.ECode
            WHERE x.AdjDate >= m.d AND x.AdjDate <= :t) u GROUP BY ECode)
        SELECT e.ECode AS ecode, e.ORGECode AS org, e.EName AS ename, e.EGroup AS egroup, e.DeptCode AS dept_code,
               e.DeptName AS dept_name, IFNULL(bal.PL, 0) AS pl, IFNULL(bal.CL, 0) AS cl,
               w.FBasic AS basic, w.FBasic_HR AS basic_hr, w.FBasicInc AS inc, w.FBasicInc_HR AS inc_hr,
               IFNULL(d.DA_Amt, 0) AS da, IFNULL(d.DA_HR, 0) AS da_hr
        FROM PayOEMP e
        JOIN PayOWagesRate w ON w.ECode = e.ECode AND w.FBasic_HR > 0 AND w.EffDate =
            (SELECT MAX(x.EffDate) FROM PayOWagesRate x WHERE x.ECode = e.ECode AND x.EffDate <= CURDATE())
        LEFT JOIN PayODARate d ON d.ECode = e.ECode AND d.EffDate =
            (SELECT MAX(x.EffDate) FROM PayODARate x WHERE x.ECode = e.ECode AND x.EffDate <= CURDATE())
        LEFT JOIN bal ON bal.ECode = e.ECode
        WHERE e.CompCode = :c AND e.Location = :l AND e.Grade = :g
          AND (e.Active = 'Y' OR e.ECode IN (SELECT ECode FROM PayJOLeave WHERE DocEntry = :doc))
        ORDER BY e.ECode
    """), {"c": scope[0], "l": scope[1], "g": GRADE, "t": fne, "doc": doc}).fetchall()
    return {r.ecode: {**dict(r._mapping), "egroup": r.egroup or ""} for r in rows}


def _int(v, name: str) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{name} must be an integer")


def _open_period(db: Session, scope, fne: date):
    p = db.execute(text(OPEN_PERIODS + " AND p.ToDate = :t"), {"c": scope[0], "l": scope[1], "t": fne}).first()
    if not p:
        raise HTTPException(status_code=409, detail=f"Fortnight {fne:%d-%m-%Y} is locked, or leave was already entered "
                                                    "for a later one. Entry or modification is not allowed.")
    return p


def _saved(db: Session, args: dict):
    return db.execute(text(f"SELECT * FROM PayJOLeave WHERE {DOC} ORDER BY DocLineID"), args).fetchall()


@router.get("/plcl_setup")
def plcl_setup(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Fortnights open for entry, oldest first."""
    scope = _scope(request.query_params.get("branch_id"))
    try:
        rows = db.execute(text(OPEN_PERIODS + " ORDER BY p.ToDate LIMIT 5"), {"c": scope[0], "l": scope[1]}).fetchall()
        return {"data": {"periods": [{
            "value": r.ToDate.isoformat(), "from": r.FromDate.isoformat(),
            "label": f"{r.ToDate:%d-%m-%Y} ({r.Name})"} for r in rows]}}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/plcl_workers")
def plcl_workers(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Workers with balance and rates for a fortnight; `doc_entry` = the entry being edited."""
    q = request.query_params
    scope, fne, doc = _scope(q.get("branch_id")), _date(q.get("fne_date"), "fne_date"), _int(q.get("doc_entry"), "doc_entry")
    try:
        return {"data": [{k: float(v) if isinstance(v, Decimal) else v for k, v in w.items() if k != "org"}
                         for w in _workers(db, scope, fne, doc).values()]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/plcl_list")
def plcl_list(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Entries, newest fortnight and date first."""
    q = request.query_params
    scope = _scope(q.get("branch_id"))
    page, limit = max(_int(q.get("page"), "page"), 1), min(max(_int(q.get("limit") or 10, "limit"), 1), 500)
    search = (q.get("search") or "").strip()
    args = {"c": scope[0], "l": scope[1], "q": f"%{search}%" if search else None,
            "lim": limit, "off": (page - 1) * limit}
    docs = """
        FROM PayJOLeave WHERE CompCode = :c AND Location = :l AND FrmName = 'FrmLeaveCLPL_WIL' AND DocEntry IN (
            SELECT DocEntry FROM PayJOLeave WHERE FrmName = 'FrmLeaveCLPL_WIL' AND (:q IS NULL OR ECode LIKE :q
                OR EName LIKE :q OR PName LIKE :q OR DocEntry LIKE :q OR DATE_FORMAT(FNEDate, '%d-%m-%Y') LIKE :q
                OR DATE_FORMAT(DocDate, '%d-%m-%Y') LIKE :q))
        GROUP BY DocEntry
    """
    try:
        total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {docs}) x"), args).scalar()
        is_open = {p.ToDate for p in db.execute(text(OPEN_PERIODS), args)}
        rows = db.execute(text(f"""
            SELECT DocEntry AS doc_entry, MAX(FNEDate) AS fne_date, MAX(PName) AS pname, MAX(DocDate) AS doc_date,
                   COUNT(*) AS line_count, SUM(PL) AS pl, SUM(CL) AS cl, SUM(NETPayable) AS net
            {docs} ORDER BY fne_date DESC, doc_date DESC, DocEntry DESC LIMIT :lim OFFSET :off
        """), args).fetchall()
        return {"data": [{**dict(r._mapping), "id": int(r.doc_entry), "doc_entry": int(r.doc_entry), "pl": float(r.pl),
                          "cl": float(r.cl), "net": float(r.net), "editable": r.fne_date in is_open} for r in rows],
                "total": int(total or 0), "page": page, "limit": limit}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/plcl_doc")
def plcl_doc(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """One entry with its saved figures."""
    q = request.query_params
    scope, doc = _scope(q.get("branch_id")), _int(q.get("doc_entry"), "doc_entry")
    args = {"c": scope[0], "l": scope[1], "doc": doc}
    try:
        rows = _saved(db, args)
        if not rows:
            raise HTTPException(status_code=404, detail="Leave entry not found")
        h = rows[0]
        return {"data": {
            "doc_entry": doc, "fne_date": h.FNEDate.isoformat(), "pname": h.PName, "doc_date": h.DocDate.isoformat(),
            "editable": h.FNEDate in {p.ToDate for p in db.execute(text(OPEN_PERIODS), args)},
            "lines": [{
                "ecode": r.ECode, "ename": r.EName, "egroup": r.EGroup, "dept_name": r.DeptName,
                "op_pl": float(r.OP_PL), "op_cl": float(r.OP_CL), "from_date": r.FromDate.isoformat(),
                "to_date": r.ToDate.isoformat(), "leave": "PL" if r.PL > 0 else "CL", "days": float(r.LeaveDays),
                "rate": float(r.FBasicRate_48), "earn": float(r.TotalEarn), "ded": float(r.TotalDed),
                "net": float(r.NETPayable)} for r in rows]}}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/plcl_save")
def plcl_save(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Create (no doc_entry) or replace an entry. Body: {branch_id, doc_entry, fne_date, doc_date,
    lines: [{ecode, from_date, to_date, leave: 'PL' | 'CL', rate}]}. The fortnight of a saved entry is fixed."""
    body = parse_json_body(request)
    scope = _scope(body.get("branch_id"))
    doc = _int(body.get("doc_entry"), "doc_entry")
    fne, doc_date = _date(body.get("fne_date"), "fne_date"), _date(body.get("doc_date"), "doc_date")
    lines = body.get("lines") or []
    if not lines:
        raise HTTPException(status_code=400, detail="Kindly enter at least one employee entry")
    args = {"c": scope[0], "l": scope[1], "doc": doc}
    try:
        # Locks the table's rows, so two users saving at once can't get the same DocEntry or spend a balance twice.
        # Must stay the first read of the transaction.
        last = db.execute(text("SELECT IFNULL(MAX(DocEntry), 0) FROM PayJOLeave FOR UPDATE")).scalar()
        period = _open_period(db, scope, fne)
        old = {r.ECode: r for r in _saved(db, args)} if doc else {}
        if doc and not old:
            raise HTTPException(status_code=404, detail="Leave entry not found")
        if any(r.FNEDate != fne for r in old.values()):
            raise HTTPException(status_code=400, detail="The fortnight of a saved entry can't be changed")
        workers = _workers(db, scope, fne, doc)
        others = {}
        for r in db.execute(text("""SELECT ECode, FromDate, ToDate, DocEntry FROM PayJOLeave
                WHERE FrmName = 'FrmLeaveCLPL_WIL' AND DocEntry <> :doc AND ToDate >= :f AND FromDate <= :t"""),
                            {"doc": doc, "f": period.FromDate, "t": fne}):
            others.setdefault(r.ECode, []).append(r)

        rows, seen = [], {}
        for no, ln in enumerate(lines, 1):
            def bad(msg):
                return HTTPException(status_code=400, detail=f"Line {no}: {msg}")

            code = str(ln.get("ecode") or "").strip()
            w = workers.get(code)
            if w is None:
                raise bad(f"{code or 'employee'} is not an active mill workman with a wages rate")
            if code in seen:
                raise bad(f"{code} is already entered in line {seen[code]}")
            seen[code] = no
            f, t = _date(ln.get("from_date"), f"Line {no}: from_date"), _date(ln.get("to_date"), f"Line {no}: to_date")
            if not period.FromDate <= f <= t <= fne:
                raise bad(f"dates must be from {period.FromDate:%d-%m-%Y} to {fne:%d-%m-%Y}, From not after To")
            leave = ln.get("leave")
            if leave not in ("PL", "CL"):
                raise bad("select PL or CL")
            try:
                rate = Decimal(str(ln.get("rate"))).quantize(Decimal("0.01"), ROUND_HALF_UP)
            except InvalidOperation:
                raise bad("Basic Rate must be a number")
            if not rate.is_finite() or not 0 < rate < 10000:
                raise bad("Basic Rate must be more than 0 and less than 10000")
            days = (t - f).days + 1
            o = old.get(code)
            if o and (o.FromDate, o.ToDate, getattr(o, leave), o.FBasicRate_48) == (f, t, days, rate):
                keep = {**{a: getattr(o, a) for a in AMOUNTS}, "op_pl": o.OP_PL, "op_cl": o.OP_CL, "op_ml": o.OP_ML}
            else:
                balance = w[leave.lower()]
                if days > balance:
                    raise bad(f"{days} day(s) {leave} taken by {code}, balance {leave} is {balance:g}")
                for x in others.get(code, []):
                    if x.FromDate <= t and x.ToDate >= f:
                        raise bad(f"{code} already has leave from {x.FromDate:%d-%m-%Y} to {x.ToDate:%d-%m-%Y} "
                                  f"in entry {int(x.DocEntry)}")
                keep = {**_pay(days, rate, w), "op_pl": w["pl"], "op_cl": w["cl"], "op_ml": 0}
            rows.append({
                **args, **keep, "doc": doc or int(last) + 1, "no": no, "form": FORM, "doc_date": doc_date,
                "pcode": period.Code, "pname": period.Name, "fne": fne, "org": w["org"] or code, "ecode": code,
                "ename": w["ename"] or "", "grade": GRADE, "egroup": w["egroup"], "dept": w["dept_code"] or "",
                "dept_name": w["dept_name"] or "", "f": f, "t": t, "pl": days if leave == "PL" else 0,
                "cl": days if leave == "CL" else 0, "days": days, "remarks": o.Remarks if o else "",
                "created": o.CreatedDate if o else None, "user": str((token_data or {}).get("user_id") or "")})
        if doc:
            db.execute(text(f"DELETE FROM PayJOLeave WHERE {DOC}"), args)
        # the columns the form leaves to their legacy defaults come last
        insert = text(f"""
            INSERT INTO PayJOLeave (CompCode, Location, DocEntry, DocLineID, FrmName, Series, DocNum, DocDate, LeaveType,
                PCode, PName, FNEDate, DocStatus, DocMode, OrgECode, ECode, EName, Grade, EGroup, DeptCode, DeptName,
                OP_PL, OP_CL, OP_ML, FromDate, FromTime, ToDate, ToTime, PL, CL, ML, LeaveDays, {', '.join(AMOUNTS)},
                Remarks, CreatedDate, UpdatedDate, PCName, UserID,
                ESINo, StartDate, StartTime, JoinDate, FitCertificateNo, DOff, RestDays, Holidays, STLDays, STLHrs,
                BasicRate, FortNightDed, STLAmt, STLPayableAmt, STLNetAmt, Reason, Adhoc)
            VALUES (:c, :l, :doc, :no, :form, '', '', :doc_date, 'PL/CL',
                :pcode, :pname, :fne, 'OPEN', 'APPROVED', :org, :ecode, :ename, :grade, :egroup, :dept, :dept_name,
                :op_pl, :op_cl, :op_ml, :f, '', :t, '', :pl, :cl, 0, :days, {', '.join(':' + a for a in AMOUNTS)},
                :remarks, IFNULL(:created, NOW()), NOW(), 'VOWERP', :user,
                '', '1900-01-01', '', '1900-01-01', '', '', 0, 0, 0, 0,
                0, '', 0, 0, 0, '', 0)
        """)
        for r in rows:  # one by one: pymysql's executemany regex never finishes on a VALUES list like this one
            db.execute(insert, r)
        db.commit()
        return {"message": "Data Saved Successfully", "data": {"doc_entry": rows[0]["doc"], "lines": len(rows)}}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/plcl_delete")
def plcl_delete(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Delete one whole entry of an open fortnight."""
    q = request.query_params
    scope, doc = _scope(q.get("branch_id")), _int(q.get("doc_entry"), "doc_entry")
    args = {"c": scope[0], "l": scope[1], "doc": doc}
    try:
        rows = _saved(db, args)
        if not rows:
            raise HTTPException(status_code=404, detail="Leave entry not found")
        _open_period(db, scope, rows[0].FNEDate)
        db.execute(text(f"DELETE FROM PayJOLeave WHERE {DOC}"), args)
        db.commit()
        return {"message": f"Deleted {len(rows)} line(s)"}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
