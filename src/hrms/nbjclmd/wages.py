"""NBJCL Master Data - Wages Rate Setup (FrmWagesRate, PayOWagesRate). Routes and contract: src/hrms/nbjclMasterData.py.

One entry = Eff. Date (CompCode + Location). A date earlier than the latest wages date of the location is refused
(legacy GetLastEffDate is company-wide). The locked-period guard is a web addition (design section 4).
"""

from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy.sql import text


from src.hrms.nbjclmd.common import (
    PC_NAME, WAGES_TO_WR, WAGES_COLS, _date, _plain, _row, _limits, _value, _locked, _is_locked, _workers, _int_ids,
    _in, _next_doc, _insert, _legacy_row, _wr_set,
)
from src.hrms.nbjclmd.da import EARLIER, _dmy, _legacy_ids


# ---------- Wages Rate Setup (PayOWagesRate) ----------

def _wages_prev(db: Session, ids: list, d: date, before_only=True) -> dict:
    if not ids:
        return {}
    op = "<" if before_only else "<="
    rows = db.execute(_in(f"""SELECT * FROM (SELECT w.*, ROW_NUMBER() OVER (PARTITION BY eb_id
        ORDER BY EffDate DESC, DocEntry DESC) rn FROM PayOWagesRate w WHERE EffDate {op} :d AND eb_id IN :ids) x
        WHERE rn = 1""", ids=1), {"d": d, "ids": ids})
    return {r.eb_id: dict(r._mapping) for r in rows}


def _wages_line(w, prev: dict | None) -> dict:
    prev = prev or {}
    line = {"id": str(w.eb_id), "ecode": w.ecode, "ename": w.ename}
    for c in WAGES_COLS:
        line[c] = prev.get(c, 208.0 if c == "FBasic_HR" else 0 if "HR" in c or c in ("FBasic", "HRA_Rate") else "N")
    return line


def _last(db: Session, ctx: dict):
    return db.execute(text("SELECT MAX(EffDate) FROM PayOWagesRate WHERE CompCode = :c AND Location = :l"),
                      ctx).scalar()


def wages_list(db, ctx, pg, mode):
    a = {**ctx, **pg}
    base = """FROM PayOWagesRate WHERE CompCode = :c AND Location = :l
        AND (:q IS NULL OR DATE_FORMAT(EffDate, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(DISTINCT EffDate) {base}"), a).scalar()
    last = _last(db, ctx)
    rows = db.execute(text(f"""SELECT EffDate AS eff_date, COUNT(*) AS line_count, SUM(FBasic) AS total {base}
        GROUP BY EffDate ORDER BY EffDate DESC LIMIT :lim OFFSET :off"""), a)
    return total, [{**_row(r), "editable": r.eff_date >= last} for r in rows]


def wages_doc(db, ctx, q, mode):
    d = _date(q.get("eff_date"))
    rows = db.execute(text("""SELECT w.*, o.emp_code, TRIM(CONCAT_WS(' ', p.first_name, NULLIF(p.middle_name, ''),
            p.last_name)) AS ename FROM PayOWagesRate w
        LEFT JOIN hrms_ed_official_details o ON o.eb_id = w.eb_id AND o.active = 1
        LEFT JOIN hrms_ed_personal_details p ON p.eb_id = w.eb_id
        WHERE w.CompCode = :c AND w.Location = :l AND w.EffDate = :d ORDER BY o.emp_code"""), {**ctx, "d": d}).fetchall()
    lines = [{"id": str(r.eb_id), "ecode": (r.emp_code or "").strip(), "ename": r.ename or "",
              **{c: _plain(getattr(r, c)) for c in WAGES_COLS}} for r in rows]
    last = _last(db, ctx)
    note = ""
    if last and last > d:
        note = "View only: " + EARLIER.format(_dmy(last)).replace("\n", " ")
    elif _is_locked(db, ctx, d, "P"):
        note = "View only: this date is in a locked wages period."
    workers = _workers(db, ctx)
    return {"lines": lines, "fill": None, "editable": not note, "note": note,
            "candidates": [{"value": str(w.eb_id), "label": f"{w.ecode} - {w.ename}"} for w in workers.values()]}


def wages_lines(db, ctx, body, mode):
    d = _date(body.get("eff_date"))
    ids = _int_ids(body.get("ids") or [])
    workers = _workers(db, ctx)
    prev = _wages_prev(db, ids, d, before_only=False)
    return [_wages_line(workers[i], prev.get(i)) for i in ids if i in workers]


def wages_save(db, ctx, body, mode, user):
    """The lines replace the entry of the date; no lines = delete the entry."""
    d = _date(body.get("eff_date"))
    lines = body.get("lines") or []
    ids = _legacy_ids(lines, "Kindly Enter atleast ONE Employee Wages Rate.") if lines else []
    _locked(db, ctx, d, "P")
    last = _last(db, ctx)
    if last and last > d:
        raise HTTPException(status_code=400, detail=EARLIER.format(_dmy(last)))
    lim = _limits(db, "PayOWagesRate")
    saved = db.execute(text("""SELECT * FROM PayOWagesRate WHERE CompCode = :c AND Location = :l AND EffDate = :d"""),
                       {**ctx, "d": d}).fetchall()
    saved_by = {r.eb_id: dict(r._mapping) for r in saved}
    doc = int(saved[0].DocEntry) if saved else _next_doc(db, "PayOWagesRate")
    joined = _workers(db, ctx)
    for no, i in enumerate(ids, 1):
        if i not in joined and i not in saved_by:
            raise HTTPException(status_code=400, detail=f"Line {no}: not a working employee of this branch")
    removed = [e for e in saved_by if e not in ids]
    prev = _wages_prev(db, ids, d)
    rows = []
    for no, (i, ln) in enumerate(zip(ids, lines), 1):
        vals = {c: _value(ln, c, lim[c], no) for c in WAGES_COLS}
        # hidden columns (Basic, Basic_HR, RateType, ...) are carried from the saved or previous rate
        base = saved_by.get(i) or prev.get(i) or {"FBasicInc_HR": 208}
        basic, basic_hr = float(base.get("Basic") or 0), float(base.get("Basic_HR") or 0)
        if basic + vals["FBasic"] == 0 or basic_hr + vals["FBasic_HR"] == 0:
            raise HTTPException(status_code=400, detail=f"Please Enter Basic Rate/HR in Line No - {no}")
        if vals["HRA_Rate"] > 100:
            raise HTTPException(status_code=400, detail=f"Line {no}: HRA Rate must be between 0 and 100")
        rows.append(_legacy_row(lim, base, vals, {
            "CompCode": ctx["c"], "Location": ctx["l"], "DocEntry": doc, "eb_id": i, "branch_id": ctx["b"],
            "EffDate": d, "RateType": "P" if str(base.get("RateType") or "").strip().upper() == "P" else "T",
            "CreateDate": (saved_by.get(i) or {}).get("CreateDate") or datetime.now(),
            "UpdatedDate": datetime.now(), "PCName": PC_NAME, "UserID": int(user) if user.isdigit() else None}))
    db.execute(text("DELETE FROM PayOWagesRate WHERE CompCode = :c AND Location = :l AND EffDate = :d"),
               {**ctx, "d": d})
    _insert(db, "PayOWagesRate", rows)
    for r in rows:
        _wr_set(db, r["eb_id"], d, {WAGES_TO_WR[c]: r[c] for c in WAGES_TO_WR})
    for e in removed:
        _wr_set(db, e, d, None, tuple(WAGES_TO_WR.values()))
    return "Data Saved Successfully" if rows else "Entry deleted"
