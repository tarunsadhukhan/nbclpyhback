"""NBJCL Master Data - Staff Salary Setup (PayOSAL), legacy FrmPayOSAL_NJB. Routes and contract:
src/hrms/nbjclMasterData.py.

Key: Location (blank = the branch's legacy location, FACTORY), Grade, Sub Group, Eff. Date - legacy (CompCode,
login Location, Grade, SubGroup, EffDate). PayOSAL is utf8mb4_unicode_ci and PayOEMP utf8mb4_0900_ai_ci: the two are
only ever matched through bind parameters, never joined on their strings.
"""

import calendar
from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.hrms.nbjclmd.common import (
    PC_NAME, STAFF_COLS, _date, _plain, _row, _limits, _value, _locked, _is_locked, _in, _next_doc, _insert,
    _legacy_row,
)

STAFF_WHERE = "CompCode = :c AND Location = :sl AND Grade = :g AND SubGroup = :sg"
STAFF_FLAGS = ("HRA", "Gas", "Coal", "Washing", "Conveyance", "Mobile", "Fooding", "Special", "TA", "NightAllow",
               "OTAllow", "LTA", "Leave", "Bonus", "PF", "ESI", "PTax", "TDS", "ITAX", "HRD", "ELEC", "LIC", "LIP")
# legacy FillIntoGrid: a flag that is not Y clears its amounts
FLAG_AMOUNTS = {"HRA": ("HRARate",), "Gas": ("GasAmt",), "Coal": ("CoalDays", "CoalRate"), "Washing": ("WashingAmt",),
                "Conveyance": ("ConveyanceAmt",), "Mobile": ("MobileAmt",), "Fooding": ("FoodingAmt",),
                "Special": ("SpecialAmt",), "OTAllow": ("OTRate", "OTHR"), "LIC": ("LICAmt",), "LIP": ("LIPAmt",)}
EGROUP = "01 - PERMANENT"  # legacy FillIntoGrid hard-codes it
SAVED = "Data Saved Successfully"


def _staff_key(src, ctx: dict, saving=False) -> dict:
    g, sg = str(src.get("grade") or "").strip(), str(src.get("sub_group") or "").strip()
    if not g:
        raise HTTPException(status_code=400, detail="Grade Can't Be BLank." if saving else "Please Select Grade.")
    if not sg:
        raise HTTPException(status_code=400, detail="SubGroup Can't Be BLank." if saving else "Please Select SubGroup.")
    sl = str(src.get("location") or "").strip() or ctx["l"]
    return {"d": _date(src.get("eff_date")), "sl": sl, "g": g, "sg": sg}


def _last_date(db: Session, ctx: dict, k: dict):
    """Legacy GetLastEffDate: the group's latest Eff. Date."""
    return db.execute(text(f"SELECT MAX(EffDate) FROM PayOSAL WHERE {STAFF_WHERE}"), {**ctx, **k}).scalar()


def _earlier_msg(last) -> str:
    return f"Previous Eff.Date is {last:%d/%m/%Y}\nYou can't make Earlier/Same Day Entry."


def _staff_prev(db: Session, codes: list, d: date) -> dict:
    """Each employee's latest PayOSAL row on or before d (legacy Fill)."""
    if not codes:
        return {}
    rows = db.execute(_in("""SELECT * FROM (SELECT s.*, ROW_NUMBER() OVER (PARTITION BY ECode
        ORDER BY EffDate DESC, DocEntry DESC) rn FROM PayOSAL s WHERE EffDate <= :d AND ECode IN :codes) x
        WHERE rn = 1""", codes=1), {"d": d, "codes": codes})
    return {r.ECode: dict(r._mapping) for r in rows}


def _othr_njb_staff(ctx: dict, k: dict) -> int | None:
    """Legacy Fill: NJB + Sub Group STAFF -> OTHR = days in the month of Eff. Date x 8."""
    if ctx["c"] == "NJB" and k["sg"].upper() == "STAFF":
        return calendar.monthrange(k["d"].year, k["d"].month)[1] * 8
    return None


def _staff_line(code: str, name: str, prev: dict | None) -> dict:
    prev = prev or {}
    line = {"id": code, "ecode": code, "ename": name, "OldBasic": _plain(prev.get("BasicAmt", 0)),
            "OldDA": _plain(prev.get("DAAmt", 0))}
    for c in STAFF_COLS:
        line[c] = _plain(prev.get(c, "N" if c in STAFF_FLAGS else 0))
    return line


def _staff_emps(db: Session, ctx: dict, k: dict) -> dict:
    return {r.ECode: r for r in db.execute(text(f"""SELECT ECode, EName FROM PayOEMP WHERE {STAFF_WHERE}
        AND Active = 'Y' ORDER BY ECode"""), {**ctx, **k})}


def staff_setup(db, ctx, q, mode):
    """Legacy lookups: Grade = every PayEGrade grade; Sub Group = PayOEMP sub groups (option group = grade)."""
    grades = [r[0] for r in db.execute(text("""SELECT GrdName FROM PayEGrade WHERE IFNULL(GrdName, '') <> ''
        ORDER BY GrdName"""))]
    subs: dict = {}
    for g, sg in db.execute(text("""SELECT DISTINCT Grade, SubGroup FROM PayOEMP WHERE CompCode = :c
            AND IFNULL(SubGroup, '') <> '' AND IFNULL(Grade, '') <> '' ORDER BY SubGroup, Grade"""), ctx):
        subs.setdefault(sg, []).append(g)
    locs = [r[0] for r in db.execute(text("""SELECT DISTINCT UPPER(Location) FROM PayOEMP WHERE CompCode = :c
        AND IFNULL(Location, '') <> '' UNION SELECT :l ORDER BY 1"""), ctx)]
    return {
        "location": [{"value": x, "label": x} for x in locs],
        "grade": [{"value": g, "label": g} for g in grades],
        "sub_group": [{"value": sg, "label": f"{sg} ({', '.join(gs)})", "group": ",".join(gs)}
                      for sg, gs in subs.items()],
    }


def staff_list(db, ctx, pg, mode):
    a = {**ctx, **pg}
    base = """FROM PayOSAL s WHERE CompCode = :c AND (:q IS NULL OR SubGroup LIKE :q OR Grade LIKE :q
        OR Location LIKE :q OR DATE_FORMAT(EffDate, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {base} GROUP BY EffDate, Location, Grade, SubGroup) x"),
                       a).scalar()
    rows = db.execute(text(f"""SELECT EffDate AS eff_date, UPPER(Location) AS location, Grade AS grade,
        SubGroup AS sub_group, COUNT(*) AS line_count, SUM(BasicAmt) AS total,
        EffDate >= (SELECT MAX(EffDate) FROM PayOSAL x WHERE x.CompCode = s.CompCode AND x.Location = s.Location
            AND x.Grade = s.Grade AND x.SubGroup = s.SubGroup) AS editable
        {base} GROUP BY EffDate, Location, Grade, SubGroup
        ORDER BY EffDate DESC, Grade, SubGroup LIMIT :lim OFFSET :off"""), a)
    return total, [{**_row(r), "editable": bool(r.editable)} for r in rows]


def staff_doc(db, ctx, q, mode):
    k = _staff_key(q, ctx)
    rows = db.execute(text(f"SELECT * FROM PayOSAL WHERE {STAFF_WHERE} AND EffDate = :d ORDER BY ECode"),
                      {**ctx, **k}).fetchall()
    # legacy GetDocDetails: Old Basic / Old DA of an opened entry are its saved Basic / DA
    lines = [{"id": r.ECode, "ecode": r.ECode, "ename": r.EName, "OldBasic": _plain(r.BasicAmt),
              "OldDA": _plain(r.DAAmt), **{c: _plain(getattr(r, c)) for c in STAFF_COLS}} for r in rows]
    emps = _staff_emps(db, ctx, k)
    fill = None
    if not rows:  # legacy Fill: active employees of the group that have a salary row on or before the date
        prev = _staff_prev(db, list(emps), k["d"])
        othr = _othr_njb_staff(ctx, k)
        fill = []
        for e in emps.values():
            if e.ECode in prev:
                ln = _staff_line(e.ECode, e.EName, prev[e.ECode])
                if othr is not None:
                    ln["OTHR"] = othr
                fill.append(ln)
    last = _last_date(db, ctx, k)
    note = ""
    if last and last > k["d"]:
        note = "View only: " + _earlier_msg(last)
    elif _is_locked(db, {"c": ctx["c"], "l": k["sl"]}, k["d"], "S"):
        note = "View only: this date is in a locked salary month."
    return {"lines": lines, "editable": not note, "note": note, "fill": fill,
            "candidates": [{"value": e.ECode, "label": f"{e.ECode} - {e.EName}"} for e in emps.values()]}


def staff_lines(db, ctx, body, mode):
    k = _staff_key(body, ctx)
    emps = _staff_emps(db, ctx, k)
    codes = [str(i) for i in body.get("ids") or [] if str(i) in emps]
    prev = _staff_prev(db, codes, k["d"])
    return [_staff_line(c, emps[c].EName, prev.get(c)) for c in codes]


def _check_lines(lines: list, grade: str) -> list:
    """Legacy btnSave_Click line checks, in its order; returns the employee codes."""
    if not lines:
        raise HTTPException(status_code=400, detail="Kindly Enter atleast ONE Employee Wages Rate.")
    codes, seen = [], {}
    for no, ln in enumerate(lines, 1):
        c = str(ln.get("id") or ln.get("ecode") or "").strip()
        if not c:
            raise HTTPException(status_code=400, detail=f"Please Enter Employee Code/Name in Line No - {no}")
        try:
            basic, basic_hr = float(ln.get("BasicAmt") or 0), float(ln.get("BasicHR") or 0)
        except (TypeError, ValueError):
            basic, basic_hr = 0.0, 0.0
        if basic == 0 or (basic_hr == 0 and grade != "STAFF"):
            raise HTTPException(status_code=400, detail=f"Please Enter Basic Rate/HR in Line No - {no}")
        if c in seen:
            raise HTTPException(status_code=400, detail=f"Employee Already Selected in Line No. - {seen[c]}")
        seen[c] = no
        codes.append(c)
    return codes


def staff_save(db, ctx, body, mode, user):
    k = _staff_key(body, ctx, saving=True)
    sctx = {"c": ctx["c"], "l": k["sl"]}
    lines = body.get("lines") or []
    codes = _check_lines(lines, k["g"])
    last = _last_date(db, ctx, k)
    if last and last > k["d"]:
        raise HTTPException(status_code=400, detail=_earlier_msg(last))
    _locked(db, sctx, k["d"], "S")
    lim = _limits(db, "PayOSAL")
    saved = {r.ECode: dict(r._mapping) for r in db.execute(
        text(f"SELECT * FROM PayOSAL WHERE {STAFF_WHERE} AND EffDate = :d"), {**ctx, **k})}
    emps = _staff_emps(db, ctx, k)
    for no, c in enumerate(codes, 1):
        if c not in emps and c not in saved:
            raise HTTPException(status_code=400, detail=f"Line {no}: {c} is not an active employee of this group")
    # same date: the entry keeps its DocEntry (legacy ODE), else MAX + 1
    doc = int(next(iter(saved.values()))["DocEntry"]) if saved else _next_doc(db, "PayOSAL")
    prev = _staff_prev(db, codes, k["d"])
    now = datetime.now()
    rows = []
    for no, (c, ln) in enumerate(zip(codes, lines), 1):
        vals = {col: _value(ln, col, lim[col], no) for col in STAFF_COLS}
        if vals["HRARate"] > 100:
            raise HTTPException(status_code=400, detail=f"Line {no}: HRA Rate must be between 0 and 100")
        for fl, amts in FLAG_AMOUNTS.items():
            if vals[fl] != "Y":
                vals.update({a: 0 for a in amts})
        e = emps.get(c)
        base = saved.get(c) or prev.get(c) or {}
        rows.append(_legacy_row(lim, base, vals, {
            "CompCode": ctx["c"], "Location": k["sl"], "UnitCode": "01", "DocEntry": doc, "Grade": k["g"],
            "EGroup": EGROUP, "SubGroup": k["sg"], "EffDate": k["d"], "ECode": c,
            "EName": e.EName if e else base.get("EName", ""),
            "CreatedDate": base.get("CreatedDate") if c in saved else now, "UpdatedDate": now,
            "PCName": PC_NAME, "UserID": user}))
    db.execute(text(f"DELETE FROM PayOSAL WHERE {STAFF_WHERE} AND EffDate = :d"), {**ctx, **k})
    _insert(db, "PayOSAL", rows)
    return SAVED


def staff_delete(db, ctx, q, user, mode):
    """Web extra (legacy has no delete): the group's latest entry only, outside a locked month."""
    k = _staff_key(q, ctx, saving=True)
    last = _last_date(db, ctx, k)
    if last and last > k["d"]:
        raise HTTPException(status_code=400, detail=_earlier_msg(last))
    _locked(db, {"c": ctx["c"], "l": k["sl"]}, k["d"], "S")
    db.execute(text(f"DELETE FROM PayOSAL WHERE {STAFF_WHERE} AND EffDate = :d"), {**ctx, **k})
    return "Entry deleted"
