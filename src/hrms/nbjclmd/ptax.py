"""NBJCL Master Data - PTAX Rate Setup (PayOMiscRate, All_Type PTAX), legacy FrmPTaxRate. Routes and contract:
src/hrms/nbjclMasterData.py.

Key: Location (blank = the branch's legacy location, FACTORY) + Eff. Date. Same date replaces, earlier refused.
"""


from fastapi import HTTPException
from sqlalchemy.sql import text


from src.hrms.nbjclmd.common import (
    _date, _row, _limits, _value, _insert,
)


PTAX_WHERE = "CompCode = :c AND Location = :pl AND All_Type = 'PTAX'"
SAVED = "Data Saved Successfully"


def _ptax_key(src, ctx: dict) -> dict:
    return {"pl": str(src.get("location") or "").strip() or ctx["l"], "d": _date(src.get("eff_date"))}


def _last(db, ctx, k):
    return db.execute(text(f"SELECT MAX(EffDate) FROM PayOMiscRate WHERE {PTAX_WHERE}"), {**ctx, **k}).scalar()


def _earlier_msg(last) -> str:
    return f"Previous Eff.Date is {last:%d/%m/%Y}\nYou can't make Earlier/Same Day Entry."


def ptax_setup(db, ctx, q, mode):
    locs = [r[0] for r in db.execute(text("""SELECT DISTINCT UPPER(Location) FROM PayOMiscRate WHERE CompCode = :c
        AND All_Type = 'PTAX' UNION SELECT :l ORDER BY 1"""), ctx)]
    return {"location": [{"value": x, "label": x} for x in locs]}


def ptax_list(db, ctx, pg, mode):
    a = {**ctx, **pg}
    base = """FROM PayOMiscRate s WHERE CompCode = :c AND All_Type = 'PTAX'
        AND (:q IS NULL OR Location LIKE :q OR DATE_FORMAT(EffDate, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {base} GROUP BY Location, EffDate) x"), a).scalar()
    rows = db.execute(text(f"""SELECT UPPER(Location) AS location, EffDate AS eff_date, COUNT(*) AS line_count,
        MAX(FRate_HR) AS total, EffDate >= (SELECT MAX(EffDate) FROM PayOMiscRate x WHERE x.CompCode = s.CompCode
            AND x.Location = s.Location AND x.All_Type = 'PTAX') AS editable
        {base} GROUP BY Location, EffDate ORDER BY EffDate DESC, Location LIMIT :lim OFFSET :off"""), a)
    return total, [{**_row(r), "editable": bool(r.editable)} for r in rows]


def ptax_doc(db, ctx, q, mode):
    k = _ptax_key(q, ctx)
    rows = db.execute(text(f"""SELECT FRate, SRate, FRate_HR FROM PayOMiscRate WHERE {PTAX_WHERE} AND EffDate = :d
        ORDER BY FRate"""), {**ctx, **k}).fetchall()
    last = _last(db, ctx, k)
    lines = [_row(r) for r in rows]
    fill = None
    if not rows and last:  # legacy Fill: the slabs of the latest date
        fill = [_row(r) for r in db.execute(text(f"""SELECT FRate, SRate, FRate_HR FROM PayOMiscRate WHERE {PTAX_WHERE}
            AND EffDate = :last ORDER BY FRate"""), {**ctx, **k, "last": last})]
    editable = last is None or k["d"] >= last
    return {"lines": lines, "fill": fill, "editable": editable,
            "note": "" if editable else "View only: " + _earlier_msg(last)}


def _check(lines: list, lim: dict) -> list:
    """Legacy btnSave_Click checks (Amt from line 2, then Rate1 / Rate2), then the web's Rate1 <= Rate2 and overlap.
    'Line 1' (Amt may be 0) is the lowest slab, so a lower slab typed at the bottom of the grid is not refused."""
    if not lines:
        raise HTTPException(status_code=400, detail="Kindly Enter atleast ONE Employee DA Amount.")
    vals = [tuple(_value(ln, c, lim[c], no) for c in ("FRate", "SRate", "FRate_HR")) for no, ln in enumerate(lines, 1)]
    lowest = min(range(len(vals)), key=lambda i: vals[i][0])
    for i, (f, s, amt) in enumerate(vals):
        no = i + 1
        if i != lowest and amt == 0:
            raise HTTPException(status_code=400, detail=f"Please Enter Amt in Line No - {no}")
        if f == 0 or s == 0:
            raise HTTPException(status_code=400, detail=f"Please Enter Rate1 and Rate2 in Line No - {no}")
        if f > s:
            raise HTTPException(status_code=400, detail=f"Line {no}: Rate1 can't be more than Rate2")
    slabs = sorted(vals)
    for a, b in zip(slabs, slabs[1:]):
        if b[0] <= a[1]:
            raise HTTPException(status_code=400, detail=f"Slabs {a[0]:g}-{a[1]:g} and {b[0]:g}-{b[1]:g} overlap")
    return slabs


def ptax_save(db, ctx, body, mode, user):
    k = _ptax_key(body, ctx)
    slabs = _check(body.get("lines") or [], _limits(db, "PayOMiscRate"))
    last = _last(db, ctx, k)
    if last and k["d"] < last:
        raise HTTPException(status_code=400, detail=_earlier_msg(last))
    db.execute(text(f"DELETE FROM PayOMiscRate WHERE {PTAX_WHERE} AND EffDate = :d"), {**ctx, **k})
    _insert(db, "PayOMiscRate", [{"CompCode": ctx["c"], "Location": k["pl"], "UnitCode": "01", "EffDate": k["d"],
                                  "DeptCode": "", "DeptName": "", "OcpCode": "", "OcpName": "", "FRate": f,
                                  "FRate_HR": amt, "SRate": s, "All_Type": "PTAX"} for f, s, amt in slabs])
    return SAVED


def ptax_delete(db, ctx, q, user, mode):
    """Web extra (legacy has no delete): the location's latest date only."""
    k = _ptax_key(q, ctx)
    last = _last(db, ctx, k)
    if last and k["d"] < last:
        raise HTTPException(status_code=400, detail=_earlier_msg(last))
    db.execute(text(f"DELETE FROM PayOMiscRate WHERE {PTAX_WHERE} AND EffDate = :d"), {**ctx, **k})
    return "Entry deleted"
