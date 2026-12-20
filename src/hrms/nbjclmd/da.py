"""NBJCL Master Data - DA Rate Setup (FrmDARate) / DA Rate Update (FrmDAUpdate), table PayODARate.
Routes and contract: src/hrms/nbjclMasterData.py.

DA Rate Setup: one entry = FNE Date + E. Group (the worker category, stored in PayODARate.Category; the tenant has
no Grade / EGroup columns). A date earlier than the group's latest DA date is refused (legacy GetLastEffDate).
DA Rate Update: one entry = W.E.F. Date + one employee; saving replaces any DA row of that employee and date,
whatever screen made it (legacy Delete + Insert). Back-dating allowed, as in legacy.
Both: no save into a locked PaySalaryPeriod of the company (legacy PeriodLocked: any period, P or S).
"""

from datetime import date, datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy.sql import text


from src.hrms.nbjclmd.common import (
    PC_NAME, _date, _str, _row, _limits, _value, _workers, _int_ids, _in, _next_doc, _insert, _legacy_row, _wr_set,
)

EARLIER = "Previous Eff.Date is {}\nYou can't make Earlier/Same Day Entry."


# ---------- shared by DA and wages ----------

def _dmy(d) -> str:
    return d.strftime("%d/%m/%Y") if d else ""


def _legacy_ids(lines: list, empty_msg: str) -> list[int]:
    """eb_ids of the lines, with the legacy grid messages."""
    if not lines:
        raise HTTPException(status_code=400, detail=empty_msg)
    seen: dict = {}
    for no, ln in enumerate(lines, 1):
        k = str(ln.get("id") or "").strip()
        if not k:
            raise HTTPException(status_code=400, detail=f"Please Enter Employee Code/Name in Line No - {no}")
        if k in seen:
            raise HTTPException(status_code=400, detail=f"Employee Already Selected in Line No. - {seen[k]}")
        seen[k] = no
    return _int_ids(list(seen))


def _period_locked(db: Session, ctx: dict, d: date) -> str | None:
    """Name of a locked PaySalaryPeriod of the company containing d (legacy PeriodLocked: any Code, any location)."""
    return db.execute(text("""SELECT Name FROM PaySalaryPeriod WHERE CompCode = :c AND FromDate <= :d
        AND ToDate >= :d AND Locked = 'Y' ORDER BY Code LIMIT 1"""), {"c": ctx["c"], "d": d}).scalar()


def _check_lock(db: Session, ctx: dict, d: date) -> None:
    name = _period_locked(db, ctx, d)
    if name:
        raise HTTPException(status_code=400, detail=f"Period {name} is Locked,\nModification NOT Allowed")


# ---------- DA helpers ----------

def _group_last(db: Session, ctx: dict, cat: str):
    """Latest DA date of the E. Group (legacy GetLastEffDate LastEffDate)."""
    return db.execute(text("""SELECT MAX(EffDate) FROM PayODARate WHERE CompCode = :c AND Location = :l
        AND Category = :cat"""), {**ctx, "cat": cat}).scalar()


def _da_old(db: Session, ids: list, d: date, before_only=False) -> dict:
    """eb_id -> (DA_Amt, DA_HR, EffDate) in force on d (legacy Fill: EffDate <= date) or before it."""
    if not ids:
        return {}
    op = "<" if before_only else "<="
    rows = db.execute(_in(f"""SELECT eb_id, DA_Amt, DA_HR, EffDate FROM (SELECT eb_id, DA_Amt, DA_HR, EffDate,
        ROW_NUMBER() OVER (PARTITION BY eb_id ORDER BY EffDate DESC, DocEntry DESC) rn FROM PayODARate
        WHERE EffDate {op} :d AND eb_id IN :ids) x WHERE rn = 1""", ids=1), {"d": d, "ids": ids})
    return {r.eb_id: (float(r.DA_Amt), float(r.DA_HR), r.EffDate) for r in rows}


def _org_codes(db: Session, ids: list) -> dict:
    """eb_id -> OrgE.Code (hrms_ed_official_details.legacy_code)."""
    if not ids:
        return {}
    rows = db.execute(_in("""SELECT eb_id, legacy_code FROM hrms_ed_official_details WHERE active = 1
        AND eb_id IN :ids""", ids=1), {"ids": ids})
    return {r.eb_id: (r.legacy_code or "").strip() for r in rows}


def _da_line(w, old, org: dict) -> dict:
    amt, hr = (old or (0.0, 0.0))[:2]  # legacy: IsNULL(.., 0) for an employee without DA
    return {"id": str(w.eb_id), "ecode": w.ecode, "ename": w.ename, "OrgECode": org.get(w.eb_id, ""),
            "OldDA": amt, "DA_Amt": amt, "DA_HR": hr}


def _employee(src) -> int:
    try:
        return int(_str(src.get("employee"), "Employee"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid employee")


# ---------- endpoints ----------

def da_setup(db, ctx, q, mode):
    if mode == "update":
        return {"employee": [{"value": str(w.eb_id), "label": f"{w.ecode} - {w.ename}"}
                             for w in _workers(db, ctx).values()]}
    cats = db.execute(text("""SELECT DISTINCT c.cata_desc FROM hrms_ed_official_details o
        JOIN hrms_ed_personal_details p ON p.eb_id = o.eb_id AND p.status_id = 35
        JOIN category_mst c ON c.cata_id = o.catagory_id WHERE o.branch_id = :b AND o.active = 1 ORDER BY 1"""), ctx)
    return {"category": [{"value": r[0], "label": r[0]} for r in cats]}


def _locked_periods(db: Session, ctx: dict) -> list:
    return db.execute(text("""SELECT FromDate, ToDate FROM PaySalaryPeriod WHERE CompCode = :c AND Locked = 'Y'"""),
                      ctx).fetchall()


def da_list(db, ctx, pg, mode):
    a = {**ctx, **pg}
    if mode == "update":
        # legacy Find: every PayODARate row, newest first (not the 2021 rows without an employee link: they cannot open)
        base = """FROM PayODARate d LEFT JOIN hrms_ed_official_details o ON o.eb_id = d.eb_id AND o.active = 1
            WHERE d.CompCode = :c AND d.Location = :l AND d.eb_id IS NOT NULL AND (:q IS NULL OR d.EName LIKE :q OR o.emp_code LIKE :q
            OR DATE_FORMAT(d.EffDate, '%d-%m-%Y') LIKE :q)"""
        total = db.execute(text(f"SELECT COUNT(*) {base}"), a).scalar()
        rows = db.execute(text(f"""SELECT d.EffDate AS eff_date, d.eb_id, TRIM(o.emp_code) AS ecode, d.EName AS ename,
            d.DA_Amt AS da_amt, d.DA_HR AS da_hr {base} ORDER BY d.EffDate DESC, o.emp_code, d.DocEntry DESC
            LIMIT :lim OFFSET :off"""), a).fetchall()
        locked = _locked_periods(db, ctx)
        out = []
        for r in rows:
            row = _row(r)
            row.update({"employee": str(r.eb_id), "line_count": 1,
                        "editable": not any(p.FromDate <= r.eff_date <= p.ToDate for p in locked)})
            out.append(row)
        return total, out
    base = """FROM PayODARate WHERE CompCode = :c AND Location = :l
        AND (:q IS NULL OR Category LIKE :q OR DATE_FORMAT(EffDate, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {base} GROUP BY EffDate, Category) x"), a).scalar()
    last = dict(db.execute(text("""SELECT Category, MAX(EffDate) FROM PayODARate WHERE CompCode = :c
        AND Location = :l GROUP BY Category"""), ctx).fetchall())
    rows = db.execute(text(f"""SELECT EffDate AS eff_date, Category AS category, COUNT(*) AS line_count,
        SUM(DA_Amt) AS total {base} GROUP BY EffDate, Category ORDER BY EffDate DESC, Category LIMIT :lim OFFSET :off"""),
                      a)
    return total, [{**_row(r), "editable": r.eff_date >= (last.get(r.category) or r.eff_date)} for r in rows]


def _update_doc(db, ctx, q):
    d, e = _date(q.get("eff_date"), "W.E.F. Date"), _employee(q)
    saved = db.execute(text("""SELECT DA_Amt, DA_HR FROM PayODARate WHERE CompCode = :c AND eb_id = :e
        AND EffDate = :d ORDER BY DocEntry DESC LIMIT 1"""), {**ctx, "e": e, "d": d}).fetchone()
    prev = _da_old(db, [e], d, before_only=True).get(e)
    joined = _workers(db, ctx)
    info = []
    if e not in joined:
        w = _workers(db, ctx, joined_only=False).get(e)
        info.append({"label": "Employee", "value": f"{w.ecode} - {w.ename}" if w else str(e)})
    info += [{"label": "Prev Eff Date", "value": _dmy(prev[2]) if prev else ""},
             {"label": "Prev DA Amt", "value": prev[0] if prev else ""},
             {"label": "Prev DA Hour", "value": prev[1] if prev else ""}]
    lines = [{"id": str(e), "DA_Amt": float(saved.DA_Amt), "DA_HR": float(saved.DA_HR)}] if saved else []
    note = ""
    lock = _period_locked(db, ctx, d)
    if lock:
        note = f"View only: Period {lock} is Locked, Modification NOT Allowed."
    elif e not in joined and not saved:
        note = "View only: not a working employee of this branch."
    return {"lines": lines, "fill": None, "editable": not note, "note": note, "candidates": [], "info": info,
            "newRow": {"DA_HR": float(prev[1])} if prev else {}}


def da_doc(db, ctx, q, mode):
    if mode == "update":
        return _update_doc(db, ctx, q)
    d = _date(q.get("eff_date"), "FNE Date")
    cat = _str(q.get("category"), "E. Group", required=False)
    rows = db.execute(text("""SELECT d.eb_id, d.EName, d.DA_Amt, d.DA_HR, o.emp_code, o.legacy_code
        FROM PayODARate d LEFT JOIN hrms_ed_official_details o ON o.eb_id = d.eb_id AND o.active = 1
        WHERE d.CompCode = :c AND d.Location = :l AND d.EffDate = :d AND d.Category = :cat
        ORDER BY o.emp_code, d.DocEntry"""), {**ctx, "d": d, "cat": cat}).fetchall()
    # an opened entry: Old DA = the saved DA (legacy GetDocDetails), so Revise adds to it
    lines = [{"id": str(r.eb_id), "ecode": (r.emp_code or "").strip(), "ename": r.EName,
              "OrgECode": (r.legacy_code or "").strip(), "OldDA": float(r.DA_Amt), "DA_Amt": float(r.DA_Amt),
              "DA_HR": float(r.DA_HR)} for r in rows]
    workers = _workers(db, ctx)
    if rows and cat:
        # new joiners of the group since the DA date before this entry, never given a DA: appended with DA 0
        since = db.execute(text("""SELECT MAX(EffDate) FROM PayODARate WHERE CompCode = :c AND Location = :l
            AND EffDate < :d"""), {**ctx, "d": d}).scalar()
        have = {r.eb_id for r in rows}
        new = db.execute(text("""SELECT o.eb_id, o.legacy_code FROM hrms_ed_official_details o
            JOIN hrms_ed_personal_details p ON p.eb_id = o.eb_id AND p.status_id = 35
            JOIN category_mst c ON c.cata_id = o.catagory_id
            WHERE o.branch_id = :b AND o.active = 1 AND c.cata_desc = :cat AND o.date_of_join <= :d
            AND (:since IS NULL OR o.date_of_join > :since)
            AND NOT EXISTS (SELECT 1 FROM PayODARate x WHERE x.eb_id = o.eb_id AND x.DA_Amt > 0)"""),
                         {**ctx, "cat": cat, "d": d, "since": since}).fetchall()
        hr = float(rows[0].DA_HR)
        for n in new:
            w = workers.get(n.eb_id)
            if w and n.eb_id not in have:
                lines.append({"id": str(n.eb_id), "ecode": w.ecode, "ename": w.ename,
                              "OrgECode": (n.legacy_code or "").strip(), "OldDA": 0.0, "DA_Amt": 0.0, "DA_HR": hr})
    fill = None
    if cat:
        group = [w for w in workers.values() if w.category == cat]
        ids = [w.eb_id for w in group]
        old, org = _da_old(db, ids, d), _org_codes(db, ids)
        fill = [_da_line(w, old.get(w.eb_id), org) for w in group]
    note = ""
    last = _group_last(db, ctx, cat)
    lock = _period_locked(db, ctx, d)
    if last and last > d:
        note = "View only: " + EARLIER.format(_dmy(last)).replace("\n", " ")
    elif lock:
        note = f"View only: Period {lock} is Locked, Modification NOT Allowed."
    return {"lines": lines, "fill": fill, "editable": not note, "note": note,
            "candidates": [{"value": str(w.eb_id), "label": f"{w.ecode} - {w.ename}"} for w in workers.values()]}


def da_lines(db, ctx, body, mode):
    d = _date(body.get("eff_date"), "FNE Date")
    ids = _int_ids(body.get("ids") or [])
    workers = _workers(db, ctx)
    old, org = _da_old(db, ids, d), _org_codes(db, ids)
    return [_da_line(workers[i], old.get(i), org) for i in ids if i in workers]


def _update_save(db, ctx, body, user):
    d, e = _date(body.get("eff_date"), "W.E.F. Date"), _employee(body)
    lines = body.get("lines") or []
    if len(lines) != 1:
        raise HTTPException(status_code=400, detail="Please Enter the DA Amt")
    _check_lock(db, ctx, d)
    lim = _limits(db, "PayODARate")
    amt = _value(lines[0], "DA_Amt", lim["DA_Amt"], 1)
    hr = _value(lines[0], "DA_HR", lim["DA_HR"], 1)
    if not hr:  # legacy: DA Hour starts as the previous DA Hour
        prev = _da_old(db, [e], d, before_only=True).get(e)
        hr = prev[1] if prev else 0.0
    existing = db.execute(text("""SELECT COUNT(*) FROM PayODARate WHERE CompCode = :c AND eb_id = :e
        AND EffDate = :d"""), {**ctx, "e": e, "d": d}).scalar()
    w = _workers(db, ctx, joined_only=False).get(e)
    if not existing and e not in _workers(db, ctx):
        raise HTTPException(status_code=400, detail="Not a working employee of this branch")
    row = _legacy_row(lim, {
        "CompCode": ctx["c"], "Location": ctx["l"], "DocEntry": _next_doc(db, "PayODARate"), "eb_id": e,
        "branch_id": ctx["b"], "EffDate": d, "SubGroup": "", "Category": ((w.category if w else "") or "")[:50],
        "EName": (w.ename if w else "")[:100], "DA_Amt": amt, "DA_HR": hr, "CreateDate": datetime.now(),
        "PCName": PC_NAME, "UserID": user or None})
    db.execute(text("DELETE FROM PayODARate WHERE CompCode = :c AND eb_id = :e AND EffDate = :d"),
               {**ctx, "e": e, "d": d})
    _insert(db, "PayODARate", [row])
    _wr_set(db, e, d, {"da_rate": amt})
    return "Data Updated Successfully." if existing else "Data Saved Successfully."


def da_save(db, ctx, body, mode, user):
    """Setup: the lines replace the entry (FNE Date + E. Group); no lines = delete the entry. Update: one employee."""
    if mode == "update":
        return _update_save(db, ctx, body, user)
    d = _date(body.get("eff_date"), "FNE Date")
    cat = _str(body.get("category"), "E. Group", required=False)
    k = {"d": d, "cat": cat}
    lines = body.get("lines") or []
    ids = _legacy_ids(lines, "Kindly Enter atleast ONE Employee DA Amount.") if lines else []
    _check_lock(db, ctx, d)
    last = _group_last(db, ctx, cat)
    if last and last > d:
        raise HTTPException(status_code=400, detail=EARLIER.format(_dmy(last)))
    lim = _limits(db, "PayODARate")
    saved = db.execute(text("""SELECT eb_id, DocEntry FROM PayODARate WHERE CompCode = :c AND Location = :l
        AND EffDate = :d AND Category = :cat"""), {**ctx, **k}).fetchall()
    saved_ids = {r.eb_id for r in saved}
    workers = _workers(db, ctx, joined_only=False)
    joined = _workers(db, ctx)
    for no, i in enumerate(ids, 1):
        if i not in joined and i not in saved_ids:
            raise HTTPException(status_code=400, detail=f"Line {no}: not a working employee of this branch")
    other = db.execute(_in("""SELECT eb_id, Category FROM PayODARate WHERE CompCode = :c AND Location = :l
        AND EffDate = :d AND Category <> :cat AND eb_id IN :ids""", ids=1), {**ctx, **k, "ids": ids or [0]}).fetchone()
    if other:
        w = workers.get(other.eb_id)
        raise HTTPException(status_code=400, detail=f"{w.ecode if w else other.eb_id} already has a DA rate of this "
                                                    f"date under '{other.Category or 'legacy entry'}'")
    removed = [e for e in saved_ids if e not in ids]
    doc = int(saved[0].DocEntry) if saved else _next_doc(db, "PayODARate")
    rows = []
    for no, (i, ln) in enumerate(zip(ids, lines), 1):
        amt = _value(ln, "DA_Amt", lim["DA_Amt"], no)
        hr = _value(ln, "DA_HR", lim["DA_HR"], no)
        if amt > 0 and hr <= 0:  # DA 0 allowed (legacy General grid); a DA needs its hours
            raise HTTPException(status_code=400, detail=f"Please Enter DA Amt/HR in Line No - {no}")
        w = workers.get(i)
        rows.append(_legacy_row(lim, {
            "CompCode": ctx["c"], "Location": ctx["l"], "DocEntry": doc, "eb_id": i, "branch_id": ctx["b"],
            "EffDate": d, "SubGroup": "", "Category": cat, "EName": (w.ename if w else "")[:100],
            "DA_Amt": amt, "DA_HR": hr, "CreateDate": datetime.now(), "PCName": PC_NAME, "UserID": user or None}))
    db.execute(text("""DELETE FROM PayODARate WHERE CompCode = :c AND Location = :l AND EffDate = :d
        AND Category = :cat"""), {**ctx, **k})
    _insert(db, "PayODARate", rows)
    for r in rows:
        _wr_set(db, r["eb_id"], d, {"da_rate": r["DA_Amt"]})
    for e in removed:
        _wr_set(db, e, d, None, ("da_rate",))
    return "Data Saved Successfully" if rows else "Entry deleted"
