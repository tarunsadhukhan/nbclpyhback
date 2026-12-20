"""
NBJCL "Master Data" menu: ports of the legacy Smart-Eye Northbrook Master_Data forms onto the legacy tables
mirrored in the tenant DB (nbjcl). One contract for every screen, so one frontend component drives them all:

    GET    /{screen}/setup   options of the selects (key fields and grid columns)
    GET    /{screen}/list    entries: page, limit, search
    GET    /{screen}/doc     one entry by its key: saved lines, Fill lines, Add candidates, editable
    POST   /{screen}/lines   default lines for employees picked with Add Employee
    POST   /{screen}/save    the whole entry: its lines replace what was saved under the key
    DELETE /{screen}/delete  the whole entry

Screens (legacy form -> table):
    da_setup   DA Rate Setup        FrmDARate              PayODARate     date + category (Category column)
    da_update  DA Rate Update       FrmDAUpdate            PayODARate     date (Category 'DA UPDATE')
    wages      Wages Rate Setup     FrmWagesRate           PayOWagesRate  date
    staff      Staff Salary Setup   FrmPayOSAL_NJB         PayOSAL        date + location / grade / sub group
    ptax       PTAX Rate Setup      FrmPTaxRate            PayOMiscRate   location + date (All_Type 'PTAX')
    work_type  Work Type Master     FrmWorkTypeMst         WType          one list
    work_alloc Work Type Allocation FrmWorkTypeAllocation  WType1         one list
    dept_vch   Dept. Voucher Rate   FrmDptVchRate_NBJCL    PayDptVchRate  date + department
    emp_vch    Emp. Voucher Rate    FrmEmpVchRate_Dept_Ocp PayVchRate     date
(Holiday Master is the existing HRMS Master page, holidayMaster.py.)

Workers are the tenant's employees (hrms_ed_*, status 35 JOINED, branch 87); PayODARate / PayOWagesRate /
PayVchRate carry eb_id. Staff stay on PayOEMP / PayOSAL ECode, as staffSalaryProcess.py reads them.

The web wages process takes DA, basic and the flags from worker_rate_mst, so DA and wages rate saves also write it
(the rule of dbqueries/migrations/migrate_worker_rates.py): the worker's row of that effective date gets the new
values, or a copy of the rate in force before it is added; deleting a line puts the earlier values back. The newest
row stays the active one. A rate can't be changed once the employee has a later one (legacy: "You can't make
Earlier/Same Day Entry"), and nothing can be saved into a locked salary period (PaySalaryPeriod.Locked).
"""

from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import bindparam
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.loanTransactions import LEGACY_SCOPE

router = APIRouter()

PC_NAME = "VOWERP"
DA_UPDATE = "DA UPDATE"
WR_FIELDS = ("fbasic", "fbasic_hr", "da_all", "da_rate", "hra", "hrd", "quarter", "pf", "esi", "ptax")
# PayOWagesRate column -> worker_rate_mst column
WAGES_TO_WR = {"FBasic": "fbasic", "FBasic_HR": "fbasic_hr", "DA_All": "da_all", "HRA": "hra", "HRD": "hrd",
               "Quarter": "quarter", "PF": "pf", "ESI": "esi", "PTax": "ptax"}
WAGES_COLS = ("FBasic", "FBasic_HR", "VBasic", "VBasic_HR", "DA_All", "NS_All", "OT_All", "BeamChange_All",
              "Incentive", "Extra_All", "Oil_All", "HRA", "HRA_Rate", "PF", "ESI", "PTax", "LWF", "Quarter", "HRD")
STAFF_COLS = ("BasicAmt", "BasicHR", "DAAmt", "DAHR", "HRA", "HRARate", "Gas", "GasAmt", "Coal", "CoalDays",
              "CoalRate", "Washing", "WashingAmt", "Conveyance", "ConveyanceAmt", "Mobile", "MobileAmt", "Fooding",
              "FoodingAmt", "Special", "SpecialAmt", "TA", "NightAllow", "OTAllow", "OTRate", "OTHR", "LTA", "Leave",
              "Bonus", "PF", "ESI", "PTax", "TDS", "ITAX", "HRD", "ELEC", "LIC", "LICAmt", "LIP", "LIPAmt")
WORKERS = """
    SELECT p.eb_id, TRIM(o.emp_code) AS ecode, c.cata_desc AS category,
           TRIM(CONCAT_WS(' ', p.first_name, NULLIF(p.middle_name, ''), p.last_name)) AS ename
    FROM hrms_ed_official_details o
    JOIN hrms_ed_personal_details p ON p.eb_id = o.eb_id
    LEFT JOIN category_mst c ON c.cata_id = o.catagory_id
    WHERE o.branch_id = :b AND o.active = 1 AND IFNULL(o.emp_code, '') <> ''
"""


# ---------- helpers ----------

def _ctx(src) -> dict:
    try:
        scope = LEGACY_SCOPE.get(int(src.get("branch_id")))
    except (TypeError, ValueError):
        scope = None
    if not scope:
        raise HTTPException(status_code=400, detail="Select the NBJCL MILL branch in the sidebar")
    return {"c": scope[0], "l": scope[1], "b": int(src.get("branch_id"))}


def _date(v, what="Eff. Date") -> date:
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Please enter the {what}")


def _str(v, what: str, required=True, max_len=50) -> str:
    s = str(v or "").strip()
    if required and not s:
        raise HTTPException(status_code=400, detail=f"{what} can't be blank")
    if len(s) > max_len:
        raise HTTPException(status_code=400, detail=f"{what} can't be longer than {max_len} characters")
    return s


def _paging(q) -> dict:
    try:
        page, limit = max(int(q.get("page") or 1), 1), min(max(int(q.get("limit") or 10), 1), 500)
    except ValueError:
        raise HTTPException(status_code=400, detail="page and limit must be integers")
    search = (q.get("search") or "").strip()
    return {"lim": limit, "off": (page - 1) * limit, "q": f"%{search}%" if search else None}


def _plain(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:10]
    return v


def _row(r) -> dict:
    return {k: _plain(v) for k, v in r._mapping.items()}


def _user(token_data) -> str:
    return str((token_data or {}).get("user_id") or "")


def _limits(db: Session, table: str) -> dict:
    """column -> ('flag' | 'num' | 'text' | 'other', max value / length, decimals) from the table definition."""
    out = {}
    # (Row.t is a Row property: the aliases must not be t)
    for name, dtype, length, prec, scale in db.execute(text("""SELECT column_name, data_type,
            character_maximum_length, numeric_precision, numeric_scale FROM information_schema.columns
            WHERE table_schema = DATABASE() AND table_name = :tb"""), {"tb": table}):
        if dtype in ("varchar", "char"):
            out[name] = ("flag", 1, 0) if length == 1 else ("text", length, 0)
        elif dtype in ("decimal", "int", "double", "bigint"):
            p, s = int(prec or 18), int(scale or 0)
            out[name] = ("num", float(10 ** (p - s)) - 10 ** -s if s else float(10 ** min(p, 15)) - 1, s)
        else:
            out[name] = ("other", None, 0)
    return out


def _value(line: dict, col: str, lim: tuple, no: int, lo: float = 0.0):
    kind, hi, places = lim
    v = line.get(col)
    if kind == "flag":
        return "Y" if str(v or "").strip().upper() == "Y" else "N"
    if kind == "num":
        try:
            x = round(float(v or 0), places)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"Line {no}: {col} must be a number")
        if not lo <= x <= hi:  # also catches nan
            raise HTTPException(status_code=400, detail=f"Line {no}: {col} must be between {lo:g} and {hi:g}")
        return x
    return _str(v, f"Line {no}: {col}", required=False, max_len=hi or 255)


def _blank(lim: tuple):
    return {"flag": "N", "num": 0, "text": ""}.get(lim[0])


def _locked(db: Session, ctx: dict, d: date, kind: str) -> None:
    """Refuse a date inside a locked salary period (kind 'P' wages, 'S' salary)."""
    p = db.execute(text("""SELECT Name FROM PaySalaryPeriod WHERE CompCode = :c AND Location = :l AND Code LIKE :k
        AND FromDate <= :d AND ToDate >= :d AND Locked = 'Y' LIMIT 1"""),
                   {**ctx, "k": f"{kind}%", "d": d}).fetchone()
    if p:
        raise HTTPException(status_code=400, detail=f"Period {p.Name} is Locked, Modification NOT Allowed")


def _is_locked(db: Session, ctx: dict, d: date, kind: str) -> bool:
    try:
        _locked(db, ctx, d, kind)
        return False
    except HTTPException:
        return True


def _workers(db: Session, ctx: dict, joined_only=True) -> dict:
    sql = WORKERS + (" AND p.status_id = 35" if joined_only else "") + " ORDER BY o.emp_code"
    return {r.eb_id: r for r in db.execute(text(sql), ctx)}


def _ids(lines: list, what="employee") -> list:
    if not lines:
        raise HTTPException(status_code=400, detail=f"Kindly enter at least one {what}")
    seen: dict = {}
    for no, ln in enumerate(lines, 1):
        k = str(ln.get("id") or "").strip()
        if not k:
            raise HTTPException(status_code=400, detail=f"Line {no}: please select the {what}")
        if k in seen:
            raise HTTPException(status_code=400, detail=f"Line {no}: already entered in line {seen[k]}")
        seen[k] = no
    return list(seen)


def _int_ids(ids) -> list[int]:
    try:
        return [int(i) for i in ids]
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid employee")


def _in(sql: str, **params):
    return text(sql).bindparams(*(bindparam(k, expanding=True) for k in params))


def _later(db: Session, table: str, col: str, ids: list, d: date, ctx: dict, extra: str = "") -> list:
    """Employees of the list that already have a rate dated after d."""
    if not ids:
        return []
    return [r[0] for r in db.execute(_in(f"""SELECT DISTINCT {col} FROM {table} WHERE CompCode = :c
        AND Location = :l AND EffDate > :d AND {col} IN :ids {extra}""", ids=1), {**ctx, "d": d, "ids": ids})]


def _next_doc(db: Session, table: str) -> int:
    return int(db.execute(text(f"SELECT IFNULL(MAX(DocEntry), 0) + 1 FROM {table}")).scalar())


def _insert(db: Session, table: str, rows: list[dict]) -> None:
    for r in rows:  # one by one: executemany on long mixed VALUES lists hangs in pymysql
        cols = list(r)
        db.execute(text(f"INSERT INTO {table} ({', '.join(f'`{c}`' for c in cols)}) "
                        f"VALUES ({', '.join(f':{c}' for c in cols)})"), r)


def _legacy_row(lim: dict, *sources: dict) -> dict:
    """A full legacy row: blanks for every column, overlaid by the sources (later wins), only known columns."""
    row = {c: _blank(v) for c, v in lim.items() if _blank(v) is not None}
    for s in sources:
        row.update({k: v for k, v in s.items() if k in lim})
    return row


# ---------- worker_rate_mst ----------

def _wr_base(db: Session, eb: int, d: date) -> dict:
    """Values for a worker without any worker_rate_mst row: the latest legacy basic, flags and DA on or before d."""
    w = db.execute(text("""SELECT FBasic, FBasic_HR, DA_All, HRA, HRD, Quarter, PF, ESI, PTax FROM PayOWagesRate
        WHERE eb_id = :e AND EffDate <= :d ORDER BY EffDate DESC, DocEntry DESC LIMIT 1"""), {"e": eb, "d": d}).fetchone()
    da = db.execute(text("""SELECT DA_Amt FROM PayODARate WHERE eb_id = :e AND EffDate <= :d
        ORDER BY EffDate DESC, DocEntry DESC LIMIT 1"""), {"e": eb, "d": d}).scalar()
    base = {f: "N" for f in WR_FIELDS}
    base.update({"fbasic": 0.0, "fbasic_hr": 208.0, "da_rate": float(da or 0)})
    if w:
        base.update({WAGES_TO_WR[k]: (float(v) if isinstance(v, Decimal) else (v or "N"))
                     for k, v in w._mapping.items()})
    return base


def _wr_set(db: Session, eb: int, d: date, values: dict | None, revert: tuple = ()) -> None:
    """Write values into the worker's rate of date d (a new row copied from the rate before it if needed), or with
    values None put the revert fields back to the rate before d. Then only the newest row is active."""
    rows = db.execute(text(f"""SELECT worker_rate_id, effective_date, {', '.join(WR_FIELDS)} FROM worker_rate_mst
        WHERE eb_id = :e ORDER BY effective_date, worker_rate_id"""), {"e": eb}).fetchall()
    same = [r for r in rows if r.effective_date == d]
    prev = [r for r in rows if r.effective_date < d]
    before = ({f: _plain(getattr(prev[-1], f)) for f in WR_FIELDS} if prev else _wr_base(db, eb, d))
    if values is not None:
        if same:
            db.execute(text(f"UPDATE worker_rate_mst SET {', '.join(f'{k} = :{k}' for k in values)} "
                            "WHERE worker_rate_id = :id"), {**values, "id": same[-1].worker_rate_id})
        else:
            row = {**before, **values}
            db.execute(text(f"""INSERT INTO worker_rate_mst (eb_id, effective_date, {', '.join(WR_FIELDS)}, is_active)
                VALUES (:e, :d, {', '.join(f':{f}' for f in WR_FIELDS)}, 0)"""), {**row, "e": eb, "d": d})
    elif same:
        cur = {f: _plain(getattr(same[-1], f)) for f in WR_FIELDS}
        new = {**cur, **{f: before[f] for f in revert}}
        if prev and all(new[f] == before[f] or (isinstance(new[f], float) and abs(new[f] - (before[f] or 0)) < 0.005)
                        for f in WR_FIELDS):
            db.execute(text("DELETE FROM worker_rate_mst WHERE worker_rate_id = :id"), {"id": same[-1].worker_rate_id})
        else:
            db.execute(text(f"UPDATE worker_rate_mst SET {', '.join(f'{f} = :{f}' for f in revert)} "
                            "WHERE worker_rate_id = :id"), {**{f: new[f] for f in revert}, "id": same[-1].worker_rate_id})
    db.execute(text("""UPDATE worker_rate_mst w JOIN (SELECT worker_rate_id AS id FROM worker_rate_mst WHERE eb_id = :e
        ORDER BY effective_date DESC, worker_rate_id DESC LIMIT 1) x
        SET w.is_active = (w.worker_rate_id = x.id) WHERE w.eb_id = :e"""), {"e": eb})


# ---------- DA Rate Setup / DA Rate Update (PayODARate) ----------

def _da_key(src, mode: str) -> dict:
    d = _date(src.get("eff_date"))
    cat = DA_UPDATE if mode == "update" else _str(src.get("category"), "Category", required=False)
    return {"d": d, "cat": cat}


def _da_old(db: Session, ids: list, d: date) -> dict:
    """eb_id -> (DA_Amt, DA_HR) in force before d."""
    if not ids:
        return {}
    rows = db.execute(_in("""SELECT eb_id, DA_Amt, DA_HR FROM (SELECT eb_id, DA_Amt, DA_HR, ROW_NUMBER() OVER
        (PARTITION BY eb_id ORDER BY EffDate DESC, DocEntry DESC) rn FROM PayODARate WHERE EffDate < :d AND eb_id IN :ids)
        x WHERE rn = 1""", ids=1), {"d": d, "ids": ids})
    return {r.eb_id: (float(r.DA_Amt), float(r.DA_HR)) for r in rows}


def _da_line(w, old) -> dict:
    amt, hr = old or (0.0, 208.0)
    return {"id": str(w.eb_id), "ecode": w.ecode, "ename": w.ename, "OldDA": amt, "DA_Amt": amt, "DA_HR": hr}


def da_setup(db, ctx, q, mode):
    if mode == "update":
        return {}
    cats = db.execute(text("""SELECT DISTINCT c.cata_desc FROM hrms_ed_official_details o
        JOIN hrms_ed_personal_details p ON p.eb_id = o.eb_id AND p.status_id = 35
        JOIN category_mst c ON c.cata_id = o.catagory_id WHERE o.branch_id = :b AND o.active = 1 ORDER BY 1"""), ctx)
    return {"category": [{"value": r[0], "label": r[0]} for r in cats]}


def da_list(db, ctx, pg, mode):
    where = "Category = :u" if mode == "update" else "Category <> :u"
    a = {**ctx, **pg, "u": DA_UPDATE}
    base = f"""FROM PayODARate WHERE CompCode = :c AND Location = :l AND {where}
        AND (:q IS NULL OR Category LIKE :q OR DATE_FORMAT(EffDate, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {base} GROUP BY EffDate, Category) x"), a).scalar()
    last = db.execute(text("SELECT MAX(EffDate) FROM PayODARate WHERE CompCode = :c AND Location = :l"), ctx).scalar()
    rows = db.execute(text(f"""SELECT EffDate AS eff_date, Category AS category, COUNT(*) AS line_count,
        SUM(DA_Amt) AS total {base} GROUP BY EffDate, Category ORDER BY EffDate DESC, Category LIMIT :lim OFFSET :off"""),
                      a)
    return total, [{**_row(r), "editable": last is None or r.eff_date >= last} for r in rows]


def da_doc(db, ctx, q, mode):
    k = _da_key(q, mode)
    rows = db.execute(text("""SELECT d.eb_id, d.EName, d.DA_Amt, d.DA_HR, o.emp_code FROM PayODARate d
        LEFT JOIN hrms_ed_official_details o ON o.eb_id = d.eb_id AND o.active = 1
        WHERE d.CompCode = :c AND d.Location = :l AND d.EffDate = :d AND d.Category = :cat
        ORDER BY o.emp_code, d.DocEntry"""), {**ctx, **k}).fetchall()
    ids = [r.eb_id for r in rows if r.eb_id is not None]
    old = _da_old(db, ids, k["d"])
    lines = [{"id": str(r.eb_id), "ecode": (r.emp_code or "").strip(), "ename": r.EName,
              "OldDA": (old.get(r.eb_id) or (0.0,))[0], "DA_Amt": float(r.DA_Amt), "DA_HR": float(r.DA_HR)}
             for r in rows]
    later = _later(db, "PayODARate", "eb_id", ids, k["d"], ctx)
    workers = _workers(db, ctx)
    fill = None
    if mode != "update" and k["cat"]:
        group = [w for w in workers.values() if w.category == k["cat"]]
        old = _da_old(db, [w.eb_id for w in group], k["d"])
        fill = [_da_line(w, old.get(w.eb_id)) for w in group]
    note = ""
    if later:
        note = f"View only: {len(later)} of these employees already have a later DA rate."
    elif _is_locked(db, ctx, k["d"], "P"):
        note = "View only: this date is in a locked wages period."
    return {"lines": lines, "fill": fill, "editable": not note, "note": note,
            "candidates": [{"value": str(w.eb_id), "label": f"{w.ecode} - {w.ename}"} for w in workers.values()]}


def da_lines(db, ctx, body, mode):
    k = _da_key(body, mode)
    ids = _int_ids(body.get("ids") or [])
    workers = _workers(db, ctx)
    old = _da_old(db, ids, k["d"])
    return [_da_line(workers[i], old.get(i)) for i in ids if i in workers]


def da_save(db, ctx, body, mode, user):
    k = _da_key(body, mode)
    lines = body.get("lines") or []
    ids = _int_ids(_ids(lines) if lines else [])
    _locked(db, ctx, k["d"], "P")
    lim = _limits(db, "PayODARate")
    saved = db.execute(text("""SELECT eb_id, DocEntry FROM PayODARate WHERE CompCode = :c AND Location = :l
        AND EffDate = :d AND Category = :cat"""), {**ctx, **k}).fetchall()
    saved_doc = {r.eb_id: int(r.DocEntry) for r in saved}
    workers = _workers(db, ctx, joined_only=False)
    joined = _workers(db, ctx)
    for no, i in enumerate(ids, 1):
        if i not in joined and i not in saved_doc:
            raise HTTPException(status_code=400, detail=f"Line {no}: not a working employee of this branch")
    other = db.execute(_in("""SELECT eb_id, Category FROM PayODARate WHERE CompCode = :c AND Location = :l
        AND EffDate = :d AND Category <> :cat AND eb_id IN :ids""", ids=1), {**ctx, **k, "ids": ids or [0]}).fetchone()
    if other:
        w = workers.get(other.eb_id)
        raise HTTPException(status_code=400, detail=f"{w.ecode if w else other.eb_id} already has a DA rate of this "
                                                    f"date under '{other.Category or 'legacy entry'}'")
    removed = [e for e in saved_doc if e not in ids]
    later = _later(db, "PayODARate", "eb_id", ids + removed, k["d"], ctx)
    if later:
        w = workers.get(later[0])
        raise HTTPException(status_code=400, detail=f"{w.ecode if w else later[0]} already has a later DA rate. "
                                                    "You can't make an Earlier/Same Day Entry.")
    new_doc = _next_doc(db, "PayODARate")
    rows = []
    for no, (i, ln) in enumerate(zip(ids, lines), 1):
        amt = _value(ln, "DA_Amt", lim["DA_Amt"], no)
        hr = _value(ln, "DA_HR", lim["DA_HR"], no)
        if amt <= 0 or hr <= 0:
            raise HTTPException(status_code=400, detail=f"Line {no}: please enter DA Amt/HR")
        w = workers.get(i)
        rows.append(_legacy_row(lim, {
            "CompCode": ctx["c"], "Location": ctx["l"], "DocEntry": saved_doc.get(i, new_doc), "eb_id": i,
            "branch_id": ctx["b"], "EffDate": k["d"], "Category": k["cat"], "EName": (w.ename if w else "")[:100],
            "DA_Amt": amt, "DA_HR": hr, "CreateDate": datetime.now(), "PCName": PC_NAME, "UserID": user or None}))
    db.execute(text("""DELETE FROM PayODARate WHERE CompCode = :c AND Location = :l AND EffDate = :d
        AND Category = :cat"""), {**ctx, **k})
    _insert(db, "PayODARate", rows)
    for r in rows:
        _wr_set(db, r["eb_id"], k["d"], {"da_rate": r["DA_Amt"]})
    for e in removed:
        _wr_set(db, e, k["d"], None, ("da_rate",))
    return f"DA rates saved for {len(rows)} employees" if rows else "Entry deleted"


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
    line = {"id": str(w.eb_id), "ecode": w.ecode, "ename": w.ename, "OldBasic": prev.get("FBasic", 0)}
    for c in WAGES_COLS:
        line[c] = prev.get(c, 208.0 if c == "FBasic_HR" else 0 if "HR" in c or c in ("FBasic", "HRA_Rate") else "N")
    return line


def wages_list(db, ctx, pg, mode):
    a = {**ctx, **pg}
    base = """FROM PayOWagesRate WHERE CompCode = :c AND Location = :l
        AND (:q IS NULL OR DATE_FORMAT(EffDate, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(DISTINCT EffDate) {base}"), a).scalar()
    last = db.execute(text("SELECT MAX(EffDate) FROM PayOWagesRate WHERE CompCode = :c AND Location = :l"),
                      ctx).scalar()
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
    ids = [r.eb_id for r in rows]
    prev = _wages_prev(db, ids, d)
    lines = [{"id": str(r.eb_id), "ecode": (r.emp_code or "").strip(), "ename": r.ename or "",
              "OldBasic": (prev.get(r.eb_id) or {}).get("FBasic", 0),
              **{c: _plain(getattr(r, c)) for c in WAGES_COLS}} for r in rows]
    later = _later(db, "PayOWagesRate", "eb_id", ids, d, ctx)
    note = ""
    if later:
        note = f"View only: {len(later)} of these employees already have a later wages rate."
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
    d = _date(body.get("eff_date"))
    lines = body.get("lines") or []
    ids = _int_ids(_ids(lines) if lines else [])
    _locked(db, ctx, d, "P")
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
    later = _later(db, "PayOWagesRate", "eb_id", ids + removed, d, ctx)
    if later:
        w = _workers(db, ctx, joined_only=False).get(later[0])
        raise HTTPException(status_code=400, detail=f"{w.ecode if w else later[0]} already has a later wages rate. "
                                                    "You can't make an Earlier/Same Day Entry.")
    prev = _wages_prev(db, ids, d)
    rows = []
    for no, (i, ln) in enumerate(zip(ids, lines), 1):
        vals = {c: _value(ln, c, lim[c], no) for c in WAGES_COLS}
        if vals["FBasic"] <= 0 or vals["FBasic_HR"] <= 0:
            raise HTTPException(status_code=400, detail=f"Line {no}: please enter Basic Rate/HR")
        if vals["HRA_Rate"] > 100:
            raise HTTPException(status_code=400, detail=f"Line {no}: HRA Rate must be between 0 and 100")
        base = saved_by.get(i) or prev.get(i) or {"RateType": "T", "FBasicInc_HR": 208}
        rows.append(_legacy_row(lim, base, vals, {
            "CompCode": ctx["c"], "Location": ctx["l"], "DocEntry": doc, "eb_id": i, "branch_id": ctx["b"],
            "EffDate": d, "CreateDate": (saved_by.get(i) or {}).get("CreateDate") or datetime.now(),
            "UpdatedDate": datetime.now(), "PCName": PC_NAME, "UserID": int(user) if user.isdigit() else None}))
    db.execute(text("DELETE FROM PayOWagesRate WHERE CompCode = :c AND Location = :l AND EffDate = :d"),
               {**ctx, "d": d})
    _insert(db, "PayOWagesRate", rows)
    for r in rows:
        _wr_set(db, r["eb_id"], d, {WAGES_TO_WR[c]: r[c] for c in WAGES_TO_WR})
    for e in removed:
        _wr_set(db, e, d, None, tuple(WAGES_TO_WR.values()))
    return f"Wages rates saved for {len(rows)} employees" if rows else "Entry deleted"


# ---------- Staff Salary Setup (PayOSAL) ----------

def _staff_key(src) -> dict:
    parts = str(src.get("group") or "").split("|")
    if len(parts) != 3 or not all(p.strip() for p in parts):
        raise HTTPException(status_code=400, detail="Please select Grade and SubGroup")
    return {"d": _date(src.get("eff_date")), "sl": parts[0], "g": parts[1], "sg": parts[2]}


STAFF_WHERE = "CompCode = :c AND Location = :sl AND Grade = :g AND SubGroup = :sg"


def _staff_prev(db: Session, codes: list, d: date, before_only=True) -> dict:
    if not codes:
        return {}
    op = "<" if before_only else "<="
    rows = db.execute(_in(f"""SELECT * FROM (SELECT s.*, ROW_NUMBER() OVER (PARTITION BY ECode
        ORDER BY EffDate DESC, DocEntry DESC) rn FROM PayOSAL s WHERE EffDate {op} :d AND ECode IN :codes) x
        WHERE rn = 1""", codes=1), {"d": d, "codes": codes})
    return {r.ECode: dict(r._mapping) for r in rows}


def _staff_line(code: str, name: str, prev: dict | None) -> dict:
    prev = prev or {}
    line = {"id": code, "ecode": code, "ename": name, "OldBasic": prev.get("BasicAmt", 0),
            "OldDA": prev.get("DAAmt", 0)}
    for c in STAFF_COLS:
        line[c] = prev.get(c, "N" if c in ("HRA", "Gas", "Coal", "Washing", "Conveyance", "Mobile", "Fooding",
                                           "Special", "TA", "NightAllow", "OTAllow", "LTA", "Leave", "Bonus", "PF",
                                           "ESI", "PTax", "TDS", "ITAX", "HRD", "ELEC", "LIC", "LIP") else 0)
    return line


def _staff_emps(db: Session, ctx: dict, k: dict) -> dict:
    return {r.ECode: r for r in db.execute(text(f"""SELECT ECode, EName, EGroup FROM PayOEMP WHERE {STAFF_WHERE}
        AND Active = 'Y' ORDER BY ECode"""), {**ctx, **k})}


def staff_setup(db, ctx, q, mode):
    rows = db.execute(text("""SELECT Location, Grade, SubGroup, COUNT(*) n FROM PayOEMP WHERE CompCode = :c
        AND Active = 'Y' AND Grade IN (SELECT GrdName FROM PayEGrade WHERE EType = 'STAFF') AND SubGroup <> ''
        GROUP BY Location, Grade, SubGroup ORDER BY 1, 2, 3"""), ctx)
    return {"group": [{"value": f"{r.Location}|{r.Grade}|{r.SubGroup}",
                       "label": f"{r.Location} / {r.Grade} / {r.SubGroup} ({r.n})"} for r in rows]}


def staff_list(db, ctx, pg, mode):
    a = {**ctx, **pg}
    base = """FROM PayOSAL WHERE CompCode = :c AND (:q IS NULL OR SubGroup LIKE :q OR Grade LIKE :q
        OR Location LIKE :q OR DATE_FORMAT(EffDate, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {base} GROUP BY EffDate, Location, Grade, SubGroup) x"),
                       a).scalar()
    rows = db.execute(text(f"""SELECT EffDate AS eff_date, CONCAT(Location, '|', Grade, '|', SubGroup) AS `group`,
        Location AS location, Grade AS grade, SubGroup AS sub_group, COUNT(*) AS line_count, SUM(BasicAmt) AS total,
        EffDate >= (SELECT MAX(EffDate) FROM PayOSAL x WHERE x.CompCode = s.CompCode AND x.Location = s.Location
            AND x.Grade = s.Grade AND x.SubGroup = s.SubGroup) AS editable
        {base.replace('FROM PayOSAL', 'FROM PayOSAL s')} GROUP BY EffDate, Location, Grade, SubGroup
        ORDER BY EffDate DESC, 2 LIMIT :lim OFFSET :off"""), a)
    return total, [{**_row(r), "editable": bool(r.editable)} for r in rows]


def staff_doc(db, ctx, q, mode):
    k = _staff_key(q)
    rows = db.execute(text(f"SELECT * FROM PayOSAL WHERE {STAFF_WHERE} AND EffDate = :d ORDER BY ECode"),
                      {**ctx, **k}).fetchall()
    codes = [r.ECode for r in rows]
    prev = _staff_prev(db, codes, k["d"])
    lines = [{"id": r.ECode, "ecode": r.ECode, "ename": r.EName, "OldBasic": (prev.get(r.ECode) or {}).get("BasicAmt", 0),
              "OldDA": (prev.get(r.ECode) or {}).get("DAAmt", 0), **{c: _plain(getattr(r, c)) for c in STAFF_COLS}}
             for r in rows]
    emps = _staff_emps(db, ctx, k)
    prev_all = _staff_prev(db, list(emps), k["d"], before_only=False)
    later = _later(db, "PayOSAL", "ECode", codes, k["d"], {"c": ctx["c"], "l": k["sl"]})
    note = ""
    if later:
        note = f"View only: {len(later)} of these employees already have a later salary rate."
    elif _is_locked(db, {"c": ctx["c"], "l": k["sl"]}, k["d"], "S"):
        note = "View only: this date is in a locked salary month."
    return {"lines": lines, "editable": not note, "note": note,
            "fill": [_staff_line(e.ECode, e.EName, prev_all.get(e.ECode)) for e in emps.values()],
            "candidates": [{"value": e.ECode, "label": f"{e.ECode} - {e.EName}"} for e in emps.values()]}


def staff_lines(db, ctx, body, mode):
    k = _staff_key(body)
    emps = _staff_emps(db, ctx, k)
    codes = [str(i) for i in body.get("ids") or [] if str(i) in emps]
    prev = _staff_prev(db, codes, k["d"], before_only=False)
    return [_staff_line(c, emps[c].EName, prev.get(c)) for c in codes]


def staff_save(db, ctx, body, mode, user):
    k = _staff_key(body)
    sctx = {"c": ctx["c"], "l": k["sl"]}
    lines = body.get("lines") or []
    codes = _ids(lines) if lines else []
    _locked(db, sctx, k["d"], "S")
    lim = _limits(db, "PayOSAL")
    saved = {r.ECode: dict(r._mapping) for r in db.execute(text(f"SELECT * FROM PayOSAL WHERE {STAFF_WHERE} AND EffDate = :d"),
                                                  {**ctx, **k})}
    emps = _staff_emps(db, ctx, k)
    for no, c in enumerate(codes, 1):
        if c not in emps and c not in saved:
            raise HTTPException(status_code=400, detail=f"Line {no}: {c} is not an active employee of this group")
    removed = [c for c in saved if c not in codes]
    later = _later(db, "PayOSAL", "ECode", codes + removed, k["d"], sctx)
    if later:
        raise HTTPException(status_code=400, detail=f"{later[0]} already has a later salary rate. "
                                                    "You can't make an Earlier/Same Day Entry.")
    doc = int(next(iter(saved.values()))["DocEntry"]) if saved else _next_doc(db, "PayOSAL")
    prev = _staff_prev(db, codes, k["d"])
    rows = []
    for no, (c, ln) in enumerate(zip(codes, lines), 1):
        vals = {col: _value(ln, col, lim[col], no) for col in STAFF_COLS}
        if vals["HRARate"] > 100:
            raise HTTPException(status_code=400, detail=f"Line {no}: HRA Rate must be between 0 and 100")
        e = emps.get(c)
        base = saved.get(c) or prev.get(c) or {}
        rows.append(_legacy_row(lim, base, vals, {
            "CompCode": ctx["c"], "Location": k["sl"], "UnitCode": "01", "DocEntry": doc, "Grade": k["g"],
            "EGroup": e.EGroup if e else base.get("EGroup", ""), "SubGroup": k["sg"], "EffDate": k["d"], "ECode": c,
            "EName": e.EName if e else base.get("EName", ""), "CreatedDate": base.get("CreatedDate") if c in saved
            else datetime.now(), "UpdatedDate": datetime.now(), "PCName": PC_NAME, "UserID": user}))
    db.execute(text(f"DELETE FROM PayOSAL WHERE {STAFF_WHERE} AND EffDate = :d"), {**ctx, **k})
    _insert(db, "PayOSAL", rows)
    return f"Salary rates saved for {len(rows)} employees" if rows else "Entry deleted"


# ---------- PTAX Rate Setup (PayOMiscRate, All_Type PTAX) ----------

PTAX_WHERE = "CompCode = :c AND Location = :pl AND All_Type = 'PTAX'"


def _ptax_key(src) -> dict:
    return {"pl": _str(src.get("location"), "Location"), "d": _date(src.get("eff_date"))}


def ptax_setup(db, ctx, q, mode):
    locs = [r[0] for r in db.execute(text("""SELECT DISTINCT Location FROM PayOMiscRate WHERE CompCode = :c
        AND All_Type = 'PTAX' UNION SELECT :l ORDER BY 1"""), ctx)]
    return {"location": [{"value": x, "label": x} for x in locs]}


def ptax_list(db, ctx, pg, mode):
    a = {**ctx, **pg}
    base = """FROM PayOMiscRate s WHERE CompCode = :c AND All_Type = 'PTAX'
        AND (:q IS NULL OR Location LIKE :q OR DATE_FORMAT(EffDate, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {base} GROUP BY Location, EffDate) x"), a).scalar()
    rows = db.execute(text(f"""SELECT Location AS location, EffDate AS eff_date, COUNT(*) AS line_count,
        MAX(FRate_HR) AS total, EffDate >= (SELECT MAX(EffDate) FROM PayOMiscRate x WHERE x.CompCode = s.CompCode
            AND x.Location = s.Location AND x.All_Type = 'PTAX') AS editable
        {base} GROUP BY Location, EffDate ORDER BY EffDate DESC, Location LIMIT :lim OFFSET :off"""), a)
    return total, [{**_row(r), "editable": bool(r.editable)} for r in rows]


def ptax_doc(db, ctx, q, mode):
    k = _ptax_key(q)
    rows = db.execute(text(f"""SELECT FRate, SRate, FRate_HR FROM PayOMiscRate WHERE {PTAX_WHERE} AND EffDate = :d
        ORDER BY FRate"""), {**ctx, **k}).fetchall()
    last = db.execute(text(f"SELECT MAX(EffDate) FROM PayOMiscRate WHERE {PTAX_WHERE}"), {**ctx, **k}).scalar()
    lines = [_row(r) for r in rows]
    fill = None
    if not rows and last:  # a new date starts from the slabs in force
        fill = [_row(r) for r in db.execute(text(f"""SELECT FRate, SRate, FRate_HR FROM PayOMiscRate WHERE {PTAX_WHERE}
            AND EffDate = :last ORDER BY FRate"""), {**ctx, **k, "last": last})]
    editable = last is None or k["d"] >= last
    return {"lines": lines, "fill": fill, "editable": editable,
            "note": "" if editable else "View only: slabs of a later date exist for this location."}


def ptax_save(db, ctx, body, mode, user):
    k = _ptax_key(body)
    last = db.execute(text(f"SELECT MAX(EffDate) FROM PayOMiscRate WHERE {PTAX_WHERE}"), {**ctx, **k}).scalar()
    if last and k["d"] < last:
        raise HTTPException(status_code=400, detail=f"Previous Eff.Date is {last:%d/%m/%Y}. "
                                                    "You can't make an Earlier Day Entry.")
    lim = _limits(db, "PayOMiscRate")
    lines = body.get("lines") or []
    slabs = []
    for no, ln in enumerate(lines, 1):
        f, s, amt = (_value(ln, c, lim[c], no) for c in ("FRate", "SRate", "FRate_HR"))
        if f > s:
            raise HTTPException(status_code=400, detail=f"Line {no}: Rate1 can't be more than Rate2")
        slabs.append((f, s, amt))
    slabs.sort()
    for a, b in zip(slabs, slabs[1:]):
        if b[0] <= a[1]:
            raise HTTPException(status_code=400, detail=f"Slabs {a[0]:g}-{a[1]:g} and {b[0]:g}-{b[1]:g} overlap")
    db.execute(text(f"DELETE FROM PayOMiscRate WHERE {PTAX_WHERE} AND EffDate = :d"), {**ctx, **k})
    _insert(db, "PayOMiscRate", [{"CompCode": ctx["c"], "Location": k["pl"], "UnitCode": "01", "EffDate": k["d"],
                                  "DeptCode": "", "DeptName": "", "OcpCode": "", "OcpName": "", "FRate": f,
                                  "FRate_HR": amt, "SRate": s, "All_Type": "PTAX"} for f, s, amt in slabs])
    return f"{len(slabs)} PTAX slabs saved" if slabs else "Entry deleted"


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
    lines = body.get("lines") or []
    rows, seen = [], set()
    for no, ln in enumerate(lines, 1):
        try:
            sl = int(float(ln.get("SLNO")))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"Line {no}: please enter the SlNo")
        if not 1 <= sl <= 999:
            raise HTTPException(status_code=400, detail=f"Line {no}: SlNo must be between 1 and 999")
        if sl in seen:
            raise HTTPException(status_code=400, detail=f"Line {no}: SlNo {sl} is already used")
        seen.add(sl)
        rows.append({"SLNO": sl, "WType": _str(ln.get("WType"), f"Line {no}: Work Type", max_len=20).upper()})
    if len({r["WType"] for r in rows}) < len(rows):
        raise HTTPException(status_code=400, detail="A Work Type is entered twice")
    used = db.execute(text("SELECT DISTINCT WTypeId FROM WType1")).scalars().all()
    gone = [int(u) for u in used if int(u) not in seen]
    if gone:
        raise HTTPException(status_code=400, detail=f"Work Type {gone[0]} is used in Work Type Allocation")
    db.execute(text("DELETE FROM WType"))
    _insert(db, "WType", rows)
    return "Data Saved."


def work_alloc_setup(db, ctx, q, mode):
    return {"WTypeId": _wtypes(db), "Grade": [{"value": r[0], "label": r[0]} for r in db.execute(text(
        "SELECT GrdName FROM PayEGrade WHERE Active = 'Y' ORDER BY SlNo"))]}


def work_alloc_doc(db, ctx, q, mode):
    return {"lines": [{"WTypeId": str(int(r.WTypeId)), "Grade": r.Grade, "RestDay": r.RestDay, "Leave": r.Leave}
                      for r in db.execute(text("SELECT * FROM WType1 ORDER BY WTypeId, Grade"))],
            "editable": True, "note": ""}


def work_alloc_save(db, ctx, body, mode, user):
    wtypes = {o["value"] for o in _wtypes(db)}
    grades = {r[0] for r in db.execute(text("SELECT GrdName FROM PayEGrade"))}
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


# ---------- Dept. Voucher Rate (PayDptVchRate) / Emp. Voucher Rate (PayVchRate) ----------

def _odpt(db: Session) -> list:
    """Every occupation of ODPT, plus ones legacy voucher rates use that ODPT no longer has: saved rates must stay
    readable and savable (Fill only adds active ones)."""
    return db.execute(text("""SELECT DeptCode, DeptName, OCPCode, OCPName, Active FROM ODPT
        UNION ALL
        SELECT v.DeptCode, MAX(v.DeptName), v.OcpCode, MAX(v.Designation), 'N' FROM PayDptVchRate v
        WHERE v.DeptCode <> '' AND v.OcpCode <> '' AND NOT EXISTS (SELECT 1 FROM ODPT o WHERE o.DeptCode = v.DeptCode
            AND o.OCPCode = v.OcpCode) GROUP BY v.DeptCode, v.OcpCode
        ORDER BY 1, 3""")).fetchall()


def _shifts(db: Session) -> list:
    return [{"value": "", "label": "-"}] + [{"value": r[0], "label": r[0]} for r in db.execute(text(
        "SELECT DISTINCT DES FROM Shift WHERE Active = 'Y' ORDER BY 1"))]


def vch_setup(db, ctx, q, mode):
    odpt = _odpt(db)
    depts = {r.DeptCode: r.DeptName for r in odpt}
    out = {"DeptCode": [{"value": c, "label": f"{c} - {n}"} for c, n in depts.items()],
           "OcpCode": [{"value": r.OCPCode, "group": r.DeptCode,
                        "label": f"{r.OCPCode} - {r.OCPName}" + ("" if r.Active == "Y" else " (inactive)")}
                       for r in odpt],
           "WShift": _shifts(db)}
    out["dept"] = list(out["DeptCode"])  # the key field of Dept. Voucher Rate
    if mode == "emp":
        out["OcpCode"].insert(0, {"value": "", "label": "-", "group": "*"})
        out["DeptCode"].insert(0, {"value": "", "label": "-"})
        out["ecode"] = [{"value": w.ecode, "label": f"{w.ecode} - {w.ename}"} for w in _workers(db, ctx).values()]
    return out


DEPT_WHERE = "CompCode = :c AND Location = :l AND DeptCode = :dept"


def _dept_key(src) -> dict:
    return {"d": _date(src.get("eff_date")), "dept": _str(src.get("dept"), "Department")}


def dept_list(db, ctx, pg, mode):
    a = {**ctx, **pg}
    base = """FROM PayDptVchRate s WHERE CompCode = :c AND Location = :l AND (:q IS NULL OR DeptName LIKE :q
        OR DeptCode LIKE :q OR DATE_FORMAT(EffDate, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(*) FROM (SELECT 1 {base} GROUP BY EffDate, DeptCode) x"), a).scalar()
    rows = db.execute(text(f"""SELECT EffDate AS eff_date, DeptCode AS dept, MAX(DeptName) AS dept_name,
        COUNT(*) AS line_count, SUM(Rate) AS total, EffDate >= (SELECT MAX(EffDate) FROM PayDptVchRate x
            WHERE x.CompCode = s.CompCode AND x.Location = s.Location AND x.DeptCode = s.DeptCode) AS editable
        {base} GROUP BY EffDate, DeptCode ORDER BY EffDate DESC, DeptCode LIMIT :lim OFFSET :off"""), a)
    return total, [{**_row(r), "editable": bool(r.editable)} for r in rows]


def dept_doc(db, ctx, q, mode):
    k = _dept_key(q)
    cols = "OcpCode, WShift, Rate, RestRate, SRate"
    rows = db.execute(text(f"SELECT {cols} FROM PayDptVchRate WHERE {DEPT_WHERE} AND EffDate = :d ORDER BY OcpCode, "
                           "WShift"), {**ctx, **k}).fetchall()
    last = db.execute(text(f"SELECT MAX(EffDate) FROM PayDptVchRate WHERE {DEPT_WHERE}"), {**ctx, **k}).scalar()
    fill = None
    if not rows:  # the rates in force, plus the occupations of the department that have none yet
        prev = [_row(r) for r in db.execute(text(f"""SELECT {cols} FROM PayDptVchRate WHERE {DEPT_WHERE}
            AND EffDate = (SELECT MAX(EffDate) FROM PayDptVchRate WHERE {DEPT_WHERE} AND EffDate < :d)
            ORDER BY OcpCode, WShift"""), {**ctx, **k})] if last else []
        have = {p["OcpCode"] for p in prev}
        fill = prev + [{"OcpCode": r.OCPCode, "WShift": "", "Rate": 0, "RestRate": 0, "SRate": 0}
                       for r in _odpt(db) if r.DeptCode == k["dept"] and r.Active == "Y" and r.OCPCode not in have]
    editable = last is None or k["d"] >= last
    return {"lines": [_row(r) for r in rows], "fill": fill, "editable": editable,
            "note": "" if editable else "View only: rates of a later date exist for this department."}


def dept_save(db, ctx, body, mode, user):
    k = _dept_key(body)
    last = db.execute(text(f"SELECT MAX(EffDate) FROM PayDptVchRate WHERE {DEPT_WHERE}"), {**ctx, **k}).scalar()
    if last and k["d"] < last:
        raise HTTPException(status_code=400, detail=f"Previous Eff.Date is {last:%d/%m/%Y}. "
                                                    "You can't make an Earlier Day Entry.")
    odpt = {r.OCPCode: r for r in _odpt(db) if r.DeptCode == k["dept"]}
    if not odpt:
        raise HTTPException(status_code=400, detail="Please select a Department")
    shifts = {o["value"] for o in _shifts(db)}
    lim = _limits(db, "PayDptVchRate")
    rows, seen = [], {}
    for no, ln in enumerate(body.get("lines") or [], 1):
        ocp, sh = str(ln.get("OcpCode") or ""), str(ln.get("WShift") or "")
        if ocp not in odpt:
            raise HTTPException(status_code=400, detail=f"Line {no}: please select an occupation of the department")
        if sh not in shifts:
            raise HTTPException(status_code=400, detail=f"Line {no}: unknown shift {sh}")
        if (ocp, sh) in seen:
            raise HTTPException(status_code=400, detail=f"Line {no}: occupation {ocp} shift {sh or '-'} is already "
                                                        f"in line {seen[(ocp, sh)]}")
        seen[(ocp, sh)] = no
        o = odpt[ocp]
        rows.append({"CompCode": ctx["c"], "Location": ctx["l"], "EffDate": k["d"], "DeptCode": k["dept"],
                     "DeptName": o.DeptName[:50], "OcpCode": ocp, "Designation": o.OCPName[:50],
                     **{c: _value(ln, c, lim[c], no) for c in ("Rate", "RestRate", "SRate")},
                     "WShift": sh, "CreateDate": datetime.now(), "PCName": PC_NAME, "UserID": user})
    if not rows:
        raise HTTPException(status_code=400, detail="Kindly Enter atleast ONE Occupation Rate.")
    db.execute(text(f"DELETE FROM PayDptVchRate WHERE {DEPT_WHERE} AND EffDate = :d"), {**ctx, **k})
    _insert(db, "PayDptVchRate", rows)
    return f"Voucher rates saved for {len(rows)} occupations"


def dept_delete(db, ctx, q, user):
    k = _dept_key(q)
    last = db.execute(text(f"SELECT MAX(EffDate) FROM PayDptVchRate WHERE {DEPT_WHERE}"), {**ctx, **k}).scalar()
    if last and k["d"] < last:
        raise HTTPException(status_code=400, detail="Rates of a later date exist for this department")
    db.execute(text(f"DELETE FROM PayDptVchRate WHERE {DEPT_WHERE} AND EffDate = :d"), {**ctx, **k})
    return "Entry deleted"


def emp_list(db, ctx, pg, mode):
    a = {**ctx, **pg}
    base = """FROM PayVchRate WHERE CompCode = :c AND Location = :l AND (:q IS NULL OR ECode LIKE :q
        OR EName LIKE :q OR DATE_FORMAT(EffDate, '%d-%m-%Y') LIKE :q)"""
    total = db.execute(text(f"SELECT COUNT(DISTINCT EffDate) {base}"), a).scalar()
    rows = db.execute(text(f"""SELECT EffDate AS eff_date, COUNT(*) AS line_count, SUM(FinalRate) AS total {base}
        GROUP BY EffDate ORDER BY EffDate DESC LIMIT :lim OFFSET :off"""), a)
    return total, [{**_row(r), "editable": True} for r in rows]


def emp_doc(db, ctx, q, mode):
    d = _date(q.get("eff_date"))
    rows = db.execute(text("""SELECT ECode AS ecode, DeptCode, OcpCode, WShift, Rate, SpRate, RestDayRate, FinalRate
        FROM PayVchRate WHERE CompCode = :c AND Location = :l AND EffDate = :d ORDER BY SlNo"""), {**ctx, "d": d})
    return {"lines": [_row(r) for r in rows], "editable": True, "note": ""}


def emp_save(db, ctx, body, mode, user):
    d = _date(body.get("eff_date"))
    if d > date.today():
        raise HTTPException(status_code=400, detail="Post Date Entry Not Allowed.")
    workers = {w.ecode: w for w in _workers(db, ctx, joined_only=False).values()}
    joined = {w.ecode for w in _workers(db, ctx).values()}
    saved = {r[0] for r in db.execute(text("""SELECT ECode FROM PayVchRate WHERE CompCode = :c AND Location = :l
        AND EffDate = :d"""), {**ctx, "d": d})}
    odpt = _odpt(db)
    depts = {r.DeptCode: r.DeptName for r in odpt}
    ocps = {(r.DeptCode, r.OCPCode): r.OCPName for r in odpt}
    shifts = {o["value"] for o in _shifts(db)}
    lim = _limits(db, "PayVchRate")
    rows, seen = [], {}
    for no, ln in enumerate(body.get("lines") or [], 1):
        code = str(ln.get("ecode") or "").strip()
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
        rate = _value(ln, "Rate", lim["Rate"], no)
        sp = _value(ln, "SpRate", lim["SpRate"], no, lo=-lim["SpRate"][1])
        w = workers[code]
        rows.append({"CompCode": ctx["c"], "Location": ctx["l"], "SlNo": no, "EffDate": d, "DeptCode": dept,
                     "DeptName": depts.get(dept, "")[:50], "OcpCode": ocp, "Designation": ocps.get((dept, ocp), "")[:50],
                     "WShift": sh, "ECode": code, "EName": w.ename[:100], "Rate": rate, "SpRate": sp,
                     "RestDayRate": _value(ln, "RestDayRate", lim["RestDayRate"], no), "FinalRate": round(rate + sp, 2),
                     "CreateDate": datetime.now(), "PCName": PC_NAME, "UserID": user, "eb_id": w.eb_id,
                     "branch_id": ctx["b"]})
    if not rows:
        raise HTTPException(status_code=400, detail="Kindly Enter atleast ONE Employee Rate.")
    db.execute(text("DELETE FROM PayVchRate WHERE CompCode = :c AND Location = :l AND EffDate = :d"), {**ctx, "d": d})
    _insert(db, "PayVchRate", rows)
    return f"Voucher rates saved for {len(rows)} lines"


def emp_delete(db, ctx, q, user):
    d = _date(q.get("eff_date"))
    db.execute(text("DELETE FROM PayVchRate WHERE CompCode = :c AND Location = :l AND EffDate = :d"), {**ctx, "d": d})
    return "Entry deleted"


# ---------- routes ----------

def _none(*_a, **_k):
    return {}


def _save_delete(save_fn):
    """Delete = save with no lines (the save puts back what the lines changed)."""
    def fn(db, ctx, q, user, mode):
        return save_fn(db, ctx, {**q, "lines": []}, mode, user)
    return fn


SCREENS = {
    # name: (mode, setup, list, doc, lines, save, delete(db, ctx, q, user, mode))
    "da_setup": ("setup", da_setup, da_list, da_doc, da_lines, da_save, _save_delete(da_save)),
    "da_update": ("update", da_setup, da_list, da_doc, da_lines, da_save, _save_delete(da_save)),
    "wages": ("", _none, wages_list, wages_doc, wages_lines, wages_save, _save_delete(wages_save)),
    "staff": ("", staff_setup, staff_list, staff_doc, staff_lines, staff_save, _save_delete(staff_save)),
    "ptax": ("", ptax_setup, ptax_list, ptax_doc, None, ptax_save, _save_delete(ptax_save)),
    "work_type": ("", _none, one_list("WType", "Work Types"), work_type_doc, None, work_type_save, None),
    "work_alloc": ("", work_alloc_setup, one_list("WType1", "Work Type Allocation"), work_alloc_doc, None,
                   work_alloc_save, None),
    "dept_vch": ("dept", vch_setup, dept_list, dept_doc, None, dept_save,
                 lambda db, ctx, q, user, mode: dept_delete(db, ctx, q, user)),
    "emp_vch": ("emp", vch_setup, emp_list, emp_doc, None, emp_save,
                lambda db, ctx, q, user, mode: emp_delete(db, ctx, q, user)),
}


def _screen(name: str, part: int):
    s = SCREENS.get(name)
    if not s or s[part] is None:
        raise HTTPException(status_code=404, detail="Unknown screen")
    return s[0], s[part]


def _write(db: Session, fn):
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


@router.get("/{screen}/setup")
def screen_setup(screen: str, request: Request, db: Session = Depends(get_tenant_db),
                 token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 1)
    q = request.query_params
    ctx = _ctx(q)
    try:
        return {"data": fn(db, ctx, q, mode)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{screen}/list")
def screen_list(screen: str, request: Request, db: Session = Depends(get_tenant_db),
                token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 2)
    q = request.query_params
    ctx, pg = _ctx(q), _paging(q)
    try:
        total, rows = fn(db, ctx, pg, mode)
        return {"data": rows, "total": total}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{screen}/doc")
def screen_doc(screen: str, request: Request, db: Session = Depends(get_tenant_db),
               token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 3)
    q = request.query_params
    ctx = _ctx(q)
    try:
        return {"data": fn(db, ctx, q, mode)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{screen}/lines")
def screen_lines(screen: str, request: Request, db: Session = Depends(get_tenant_db),
                 token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 4)
    body = parse_json_body(request) or {}
    ctx = _ctx(body)
    try:
        return {"data": fn(db, ctx, body, mode)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{screen}/save")
def screen_save(screen: str, request: Request, db: Session = Depends(get_tenant_db),
                token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 5)
    body = parse_json_body(request) or {}
    ctx = _ctx(body)
    return {"message": _write(db, lambda: fn(db, ctx, body, mode, _user(token_data)))}


@router.delete("/{screen}/delete")
def screen_delete(screen: str, request: Request, db: Session = Depends(get_tenant_db),
                  token_data: dict = Depends(get_current_user_with_refresh)):
    mode, fn = _screen(screen, 6)
    q = dict(request.query_params)
    ctx = _ctx(q)
    return {"message": _write(db, lambda: fn(db, ctx, q, _user(token_data), mode))}
