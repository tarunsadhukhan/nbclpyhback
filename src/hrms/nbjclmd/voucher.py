"""NBJCL Master Data - Dept. Voucher Rate (PayDptVchRate, legacy FrmDptVchRate_NBJCL) / Emp. Voucher Rate (PayVchRate,
legacy FrmEmpVchRate_Dept_Ocp). Routes and contract: src/hrms/nbjclMasterData.py.

Dept. Voucher Rate: one entry = Eff. Date + Department + Shift (legacy document key); the list is every active
department x active shift with its latest date (blank when never rated), as the legacy left-hand grid. A date earlier
than the latest one of the department and shift is refused; every line needs a Rate. No delete (legacy has none).

Emp. Voucher Rate: one entry = Eff. Date (whole date, all employees). The Rate column is hidden in legacy and always 0,
so Final Rate = Sp.Rate. A future date, or one earlier than the company's latest date, is refused (same day allowed).
Lines without an employee are skipped. No delete (legacy has none).
"""

from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy.sql import text


from src.hrms.nbjclmd.common import (
    PC_NAME, _date, _str, _row, _limits, _value, _workers, _insert,
)

NO_RATE = "Kindly Enter atleast ONE Occupation Rate."
SAVED = "Data Saved Successfully."


# ---------- shared ----------

def _odpt(db: Session) -> list:
    """Every occupation of ODPT, plus ones legacy voucher rates use that ODPT no longer has: saved rates must stay
    readable and savable (Fill only adds active ones)."""
    return db.execute(text("""SELECT DeptCode, DeptName, OCPCode, OCPName, Active FROM ODPT
        UNION ALL
        SELECT v.DeptCode, MAX(v.DeptName), v.OcpCode, MAX(v.Designation), 'N' FROM PayDptVchRate v
        WHERE v.DeptCode <> '' AND v.OcpCode <> '' AND NOT EXISTS (SELECT 1 FROM ODPT o WHERE o.DeptCode = v.DeptCode
            AND o.OCPCode = v.OcpCode) GROUP BY v.DeptCode, v.OcpCode
        ORDER BY 1, 3""")).fetchall()


def _shift_codes(db: Session, active_only: bool) -> list:
    """SHIFT.DES values: the dept form lists the active ones, the employee form every one (legacy F5 has no filter)."""
    where = " WHERE Active = 'Y'" if active_only else ""
    return [r[0] for r in db.execute(text(f"SELECT DISTINCT DES FROM Shift{where} ORDER BY 1")) if r[0]]


def vch_setup(db, ctx, q, mode):
    odpt = _odpt(db)
    depts = {r.DeptCode: r.DeptName for r in odpt}
    out = {"DeptCode": [{"value": c, "label": f"{c} - {n}"} for c, n in depts.items()],
           "OcpCode": [{"value": r.OCPCode, "group": r.DeptCode,
                        "label": f"{r.OCPCode} - {r.OCPName}" + ("" if r.Active == "Y" else " (inactive)")}
                       for r in odpt]}
    if mode == "dept":
        out["dept"] = list(out["DeptCode"])  # key fields
        out["shift"] = [{"value": s, "label": s} for s in _shift_codes(db, True)]
    else:
        out["WShift"] = [{"value": "", "label": "-"}] + [{"value": s, "label": s} for s in _shift_codes(db, False)]
        out["OcpCode"].insert(0, {"value": "", "label": "-", "group": "*"})
        out["DeptCode"].insert(0, {"value": "", "label": "-"})
        out["ecode"] = [{"value": w.ecode, "label": f"{w.ecode} - {w.ename}"} for w in _workers(db, ctx).values()]
    return out


# ---------- Dept. Voucher Rate (PayDptVchRate) ----------

DEPT_WHERE = "CompCode = :c AND Location = :l AND DeptCode = :dept AND WShift = :shift"


def _dept_key(src) -> dict:
    return {"d": _date(src.get("eff_date")),
            "dept": _str(src.get("dept"), "Department"),
            "shift": _str(src.get("shift"), "Shift", max_len=10)}


def _dept_last(db, ctx, k):
    return db.execute(text(f"SELECT MAX(EffDate) FROM PayDptVchRate WHERE {DEPT_WHERE}"), {**ctx, **k}).scalar()


def dept_list(db, ctx, pg, mode):
    """Legacy GetGrdData: every active department x active shift with its latest Eff. Date."""
    a = {**ctx, **pg}
    base = """FROM (SELECT d.DeptCode AS dept, d.DeptName AS dept_name, s.DES AS shift,
            (SELECT MAX(v.EffDate) FROM PayDptVchRate v WHERE v.CompCode = :c AND v.Location = :l
                AND v.DeptCode = d.DeptCode AND v.WShift = s.DES) AS eff_date
        FROM (SELECT DeptCode, MAX(DeptName) AS DeptName FROM ODPT WHERE Active = 'Y' GROUP BY DeptCode) d
        CROSS JOIN (SELECT DISTINCT DES FROM Shift WHERE Active = 'Y' AND DES <> '') s) x
        WHERE (:q IS NULL OR dept LIKE :q OR dept_name LIKE :q OR shift LIKE :q
            OR DATE_FORMAT(eff_date, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(*) {base}"), a).scalar()
    rows = db.execute(text(f"SELECT eff_date, dept, dept_name, shift {base} ORDER BY eff_date DESC, dept, shift "
                           "LIMIT :lim OFFSET :off"), a)
    return total, [{**_row(r), "editable": True} for r in rows]


def dept_doc(db, ctx, q, mode):
    k = _dept_key(q)
    cols = "OcpCode, WShift, Rate, RestRate, SRate"
    rows = db.execute(text(f"SELECT {cols} FROM PayDptVchRate WHERE {DEPT_WHERE} AND EffDate = :d ORDER BY OcpCode"),
                      {**ctx, **k}).fetchall()
    last = _dept_last(db, ctx, k)
    fill = None
    if not rows:
        # legacy: the latest entry of the department and shift, plus the department's occupations never rated
        prev = [_row(r) for r in db.execute(text(f"""SELECT {cols} FROM PayDptVchRate WHERE {DEPT_WHERE}
            AND EffDate = (SELECT MAX(EffDate) FROM PayDptVchRate WHERE {DEPT_WHERE} AND EffDate < :d)
            ORDER BY OcpCode"""), {**ctx, **k})] if last else []
        rated = {r[0] for r in db.execute(text("""SELECT DISTINCT OcpCode FROM PayDptVchRate
            WHERE CompCode = :c AND Location = :l AND DeptCode = :dept"""), {**ctx, **k})}
        have = {p["OcpCode"] for p in prev}
        fill = [{**p, "WShift": k["shift"]} for p in prev] + [
            {"OcpCode": r.OCPCode, "WShift": k["shift"], "Rate": 0, "RestRate": 0, "SRate": 0}
            for r in _odpt(db) if r.DeptCode == k["dept"] and r.Active == "Y" and r.OCPCode not in have
            and r.OCPCode not in rated]
    editable = last is None or k["d"] >= last
    return {"lines": [_row(r) for r in rows], "fill": fill, "editable": editable,
            "note": "" if editable else "View only: rates of a later date exist for this department and shift."}


def dept_save(db, ctx, body, mode, user):
    if not str(body.get("dept") or "").strip():
        raise HTTPException(status_code=400, detail="Department Can't Be BLank.")
    k = _dept_key(body)
    lines = body.get("lines") or []
    if not lines:
        raise HTTPException(status_code=400, detail=NO_RATE)
    last = _dept_last(db, ctx, k)
    if last and last > k["d"]:
        raise HTTPException(status_code=400, detail=f"Previous Eff.Date is {last:%d/%m/%Y}\n"
                                                    "You can't make Earlier Entry.")
    lim = _limits(db, "PayDptVchRate")
    values = []
    for no, ln in enumerate(lines, 1):
        v = {c: _value(ln, c, lim[c], no) for c in ("Rate", "RestRate", "SRate")}
        if v["Rate"] == 0:
            raise HTTPException(status_code=400, detail=f"Kindly, Enter Rate in Line No. - {no}")
        values.append(v)
    odpt = {r.OCPCode: r for r in _odpt(db) if r.DeptCode == k["dept"]}
    if not odpt:
        raise HTTPException(status_code=400, detail="Department Can't Be BLank.")
    if k["shift"] not in _shift_codes(db, False):
        raise HTTPException(status_code=400, detail=f"Unknown shift {k['shift']}")
    rows, seen = [], {}
    for no, (ln, v) in enumerate(zip(lines, values), 1):
        ocp = str(ln.get("OcpCode") or "")
        if ocp not in odpt:
            raise HTTPException(status_code=400, detail=f"Line {no}: please select an occupation of the department")
        if ocp in seen:
            raise HTTPException(status_code=400, detail=f"Line {no}: occupation {ocp} is already in line {seen[ocp]}")
        seen[ocp] = no
        o = odpt[ocp]
        rows.append({"CompCode": ctx["c"], "Location": ctx["l"], "EffDate": k["d"], "DeptCode": k["dept"],
                     "DeptName": (o.DeptName or "")[:50], "OcpCode": ocp, "Designation": (o.OCPName or "")[:50],
                     **v, "WShift": k["shift"], "CreateDate": datetime.now(), "PCName": PC_NAME, "UserID": user})
    db.execute(text(f"DELETE FROM PayDptVchRate WHERE {DEPT_WHERE} AND EffDate = :d"), {**ctx, **k})
    _insert(db, "PayDptVchRate", rows)
    return SAVED


# ---------- Emp. Voucher Rate (PayVchRate) ----------

def _emp_last(db, ctx):
    return db.execute(text("SELECT MAX(EffDate) FROM PayVchRate WHERE CompCode = :c AND Location = :l"), ctx).scalar()


def emp_list(db, ctx, pg, mode):
    a = {**ctx, **pg}
    last = _emp_last(db, ctx)
    base = """FROM PayVchRate WHERE CompCode = :c AND Location = :l AND (:q IS NULL OR ECode LIKE :q
        OR EName LIKE :q OR DATE_FORMAT(EffDate, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(DISTINCT EffDate) {base}"), a).scalar()
    rows = db.execute(text(f"""SELECT EffDate AS eff_date, COUNT(*) AS line_count, SUM(FinalRate) AS total {base}
        GROUP BY EffDate ORDER BY EffDate DESC LIMIT :lim OFFSET :off"""), a)
    return total, [{**_row(r), "editable": last is None or r.eff_date >= last} for r in rows]


def emp_doc(db, ctx, q, mode):
    d = _date(q.get("eff_date"))
    sql = text("""SELECT ECode AS ecode, DeptCode, OcpCode, WShift, SpRate, RestDayRate, FinalRate
        FROM PayVchRate WHERE CompCode = :c AND Location = :l AND EffDate = :d ORDER BY SlNo""")
    lines = [_row(r) for r in db.execute(sql, {**ctx, "d": d})]
    last = _emp_last(db, ctx)
    editable = last is None or d >= last
    # legacy: Find a date, change Eff. Date, Save copies its lines; here Fill brings the latest entry's lines
    fill = [_row(r) for r in db.execute(sql, {**ctx, "d": last})] if editable and not lines and last else None
    return {"lines": lines, "fill": fill, "editable": editable,
            "note": "" if editable else f"View only: Previous Eff.Date is {last:%d/%m/%Y}."}


def emp_save(db, ctx, body, mode, user):
    d = _date(body.get("eff_date"))
    lines = body.get("lines") or []
    if not lines:
        raise HTTPException(status_code=400, detail=NO_RATE)
    if d > date.today():
        raise HTTPException(status_code=400, detail="Post Date Entry Not Allowed.")
    last = _emp_last(db, ctx)
    if last and last > d:
        raise HTTPException(status_code=400, detail=f"Previous Eff.Date is {last:%d/%m/%Y}\n"
                                                    "You can't make Earlier/Same Day Entry.")
    workers = {w.ecode: w for w in _workers(db, ctx, joined_only=False).values()}
    joined = {w.ecode for w in _workers(db, ctx).values()}
    saved = {r[0] for r in db.execute(text("""SELECT ECode FROM PayVchRate WHERE CompCode = :c AND Location = :l
        AND EffDate = :d"""), {**ctx, "d": d})}
    odpt = _odpt(db)
    depts = {r.DeptCode: r.DeptName for r in odpt}
    ocps = {(r.DeptCode, r.OCPCode): r.OCPName for r in odpt}
    shifts = set(_shift_codes(db, False)) | {""}
    lim = _limits(db, "PayVchRate")
    rows, seen = [], {}
    for no, ln in enumerate(lines, 1):
        code = str(ln.get("ecode") or "").strip()
        if not code:  # legacy skips lines without an employee; SlNo keeps the grid line number
            continue
        dept, ocp, sh = (str(ln.get(c) or "") for c in ("DeptCode", "OcpCode", "WShift"))
        if code not in joined and not (code in saved and code in workers):
            raise HTTPException(status_code=400, detail=f"Line {no}: please select a working employee")
        if dept and dept not in depts:
            raise HTTPException(status_code=400, detail=f"Line {no}: unknown department {dept}")
        if ocp and (dept, ocp) not in ocps:
            raise HTTPException(status_code=400, detail=f"Line {no}: occupation {ocp} is not of the department")
        if sh not in shifts:
            raise HTTPException(status_code=400, detail=f"Line {no}: unknown shift {sh}")
        k = (code, dept, ocp, sh)
        if k in seen:
            raise HTTPException(status_code=400, detail=f"Employee Already Selected in Line No. - {seen[k]}")
        seen[k] = no
        sp = _value(ln, "SpRate", lim["SpRate"], no, lo=-lim["SpRate"][1])
        w = workers[code]
        rows.append({"CompCode": ctx["c"], "Location": ctx["l"], "SlNo": no, "EffDate": d, "DeptCode": dept,
                     "DeptName": (depts.get(dept) or "")[:50], "OcpCode": ocp,
                     "Designation": (ocps.get((dept, ocp)) or "")[:50], "WShift": sh, "ECode": code,
                     "EName": (w.ename or "")[:100], "Rate": 0, "SpRate": sp,
                     "RestDayRate": _value(ln, "RestDayRate", lim["RestDayRate"], no), "FinalRate": sp,
                     "CreateDate": datetime.now(), "PCName": PC_NAME, "UserID": user, "eb_id": w.eb_id,
                     "branch_id": ctx["b"]})
    if not rows:
        raise HTTPException(status_code=400, detail=NO_RATE)
    db.execute(text("DELETE FROM PayVchRate WHERE CompCode = :c AND Location = :l AND EffDate = :d"), {**ctx, "d": d})
    _insert(db, "PayVchRate", rows)
    return SAVED
