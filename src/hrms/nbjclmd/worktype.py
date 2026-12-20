"""NBJCL Master Data - Work Type Master (WType, legacy FrmWorkTypeMst) / Work Type Allocation (WType1, legacy
FrmWorkTypeAllocation). Routes and contract: src/hrms/nbjclMasterData.py.

Work Type Master is append-only as in legacy: saved rows are locked (the frontend sets lockSaved), a save only adds the
new rows and leaves the saved ones as they are. Work Type Allocation is replaced as a whole on save.
"""


from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy.sql import text


from src.hrms.nbjclmd.common import (
    _str, _insert,
)


# ---------- Work Type Master (WType) / Work Type Allocation (WType1) ----------

def _wtypes(db: Session) -> list:
    return [{"value": str(int(r.SLNO)), "label": r.WType} for r in db.execute(text("SELECT SLNO, WType FROM WType "
                                                                                    "ORDER BY SLNO"))]


def one_list(table: str, label: str):
    def fn(db, ctx, pg, mode):
        n = db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
        return 1, [{"name": label, "line_count": n, "editable": True}]
    return fn


def work_type_doc(db, ctx, q, mode):
    return {"lines": [{"SLNO": int(r.SLNO), "WType": r.WType} for r in
                      db.execute(text("SELECT SLNO, WType FROM WType ORDER BY SLNO"))], "editable": True, "note": ""}


def work_type_save(db, ctx, body, mode, user):
    """Insert the lines whose SLNO is not saved yet; saved rows can't be changed or removed (legacy locks them)."""
    saved = {int(r.SLNO): r.WType for r in db.execute(text("SELECT SLNO, WType FROM WType"))}
    names = {str(n).strip().upper() for n in saved.values()}
    rows, seen = [], set()
    for no, ln in enumerate(body.get("lines") or [], 1):
        try:
            sl = int(float(ln.get("SLNO")))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"Line {no}: please enter the SLNO")
        name = _str(ln.get("WType"), f"Line {no}: WTYPE", max_len=20)
        if sl in seen:
            raise HTTPException(status_code=400, detail=f"Line {no}: SLNO {sl} is already used")
        seen.add(sl)
        if sl in saved:
            if name != str(saved[sl] or "").strip():
                raise HTTPException(status_code=400, detail=f"Line {no}: SLNO {sl} is already used")
            continue  # a saved row, unchanged
        if not 1 <= sl <= 999:
            raise HTTPException(status_code=400, detail=f"Line {no}: SLNO must be between 1 and 999")
        if name.upper() in names:
            raise HTTPException(status_code=400, detail=f"Line {no}: Work Type {name} is already entered")
        names.add(name.upper())
        rows.append({"SLNO": sl, "WType": name})
    _insert(db, "WType", rows)
    return "Data Saved."


def _grades(db: Session, active_only: bool) -> list:
    """PayEGrade grades plus any grade already saved in WType1 (legacy F5 lists WType1's own grades)."""
    where = " WHERE Active = 'Y'" if active_only else ""
    out = [r[0] for r in db.execute(text(f"SELECT GrdName FROM PayEGrade{where} ORDER BY SlNo"))]
    out += [g for g in db.execute(text("SELECT DISTINCT Grade FROM WType1 ORDER BY 1")).scalars() if g not in out]
    return out


def work_alloc_setup(db, ctx, q, mode):
    return {"WTypeId": _wtypes(db), "Grade": [{"value": g, "label": g} for g in _grades(db, True)]}


def work_alloc_doc(db, ctx, q, mode):
    return {"lines": [{"WTypeId": str(int(r.WTypeId)), "Grade": r.Grade, "RestDay": r.RestDay, "Leave": r.Leave}
                      for r in db.execute(text("SELECT * FROM WType1 ORDER BY WTypeId, Grade"))],
            "editable": True, "note": ""}


def work_alloc_save(db, ctx, body, mode, user):
    wtypes = {o["value"] for o in _wtypes(db)}
    grades = set(_grades(db, False))
    rows, seen = [], set()
    for no, ln in enumerate(body.get("lines") or [], 1):
        wt, g = str(ln.get("WTypeId") or ""), str(ln.get("Grade") or "")
        if wt not in wtypes:
            raise HTTPException(status_code=400, detail=f"Line {no}: please select the Work Type")
        if g not in grades:
            raise HTTPException(status_code=400, detail=f"Line {no}: please select the Grade")
        if (wt, g) in seen:
            raise HTTPException(status_code=400, detail=f"Line {no}: this Work Type and Grade are already entered")
        seen.add((wt, g))
        rows.append({"WTypeId": int(wt), "Grade": g, "RestDay": "Y" if ln.get("RestDay") == "Y" else "N",
                     "Leave": "Y" if ln.get("Leave") == "Y" else "N"})
    if not rows:
        raise HTTPException(status_code=400, detail="Grid Can't Empty.")
    db.execute(text("DELETE FROM WType1"))
    _insert(db, "WType1", rows)
    return "Data Saved Successfully"
