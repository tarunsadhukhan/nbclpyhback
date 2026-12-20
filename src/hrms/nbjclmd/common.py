"""NBJCL Master Data: constants and helpers shared by the screen modules (see src/hrms/nbjclMasterData.py)."""

from datetime import date, datetime
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import bindparam
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.hrms.loanTransactions import LEGACY_SCOPE

PC_NAME = "VOWERP"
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


def _wr_carry(db: Session, eb: int, d: date, old: dict) -> None:
    """Carry the fields now in force on d into the worker's later rows that still hold the old value (copies made by
    the other screen), up to the next date with its own legacy rate (PayODARate for da_rate, PayOWagesRate for the
    wages fields). The wages process reads the latest row; legacy reads each rate table on its own."""
    if not old:
        return
    fields = tuple(old)
    src = "PayODARate" if set(fields) <= {"da_rate"} else "PayOWagesRate"
    nxt = db.execute(text(f"SELECT MIN(EffDate) FROM {src} WHERE eb_id = :e AND EffDate > :d"),
                     {"e": eb, "d": d}).scalar()
    cur = db.execute(text(f"""SELECT {', '.join(fields)} FROM worker_rate_mst WHERE eb_id = :e AND effective_date <= :d
        ORDER BY effective_date DESC, worker_rate_id DESC LIMIT 1"""), {"e": eb, "d": d}).fetchone()
    new = {f: _plain(v) for f, v in cur._mapping.items()} if cur else {f: _wr_base(db, eb, d)[f] for f in fields}
    for f in fields:
        if old[f] == new[f]:
            continue
        same = "ABS(IFNULL({f}, 0) - :old) < 0.005" if isinstance(new[f], (int, float)) or isinstance(old[f], (int, float)) \
            else "IFNULL({f}, '') = IFNULL(:old, '')"
        db.execute(text(f"""UPDATE worker_rate_mst SET {f} = :new WHERE eb_id = :e AND effective_date > :d
            AND (:n IS NULL OR effective_date < :n) AND {same.format(f=f)}"""),
                   {"new": new[f], "old": old[f] if old[f] is not None else (0 if "ABS" in same else None),
                    "e": eb, "d": d, "n": nxt})


def _wr_set(db: Session, eb: int, d: date, values: dict | None, revert: tuple = ()) -> None:
    """Write values into the worker's rate of date d (a new row copied from the rate before it if needed), or with
    values None put the revert fields back to the rate before d. The fields are carried into later rows (_wr_carry),
    then only the newest row is active."""
    rows = db.execute(text(f"""SELECT worker_rate_id, effective_date, {', '.join(WR_FIELDS)} FROM worker_rate_mst
        WHERE eb_id = :e ORDER BY effective_date, worker_rate_id"""), {"e": eb}).fetchall()
    same = [r for r in rows if r.effective_date == d]
    prev = [r for r in rows if r.effective_date < d]
    before = ({f: _plain(getattr(prev[-1], f)) for f in WR_FIELDS} if prev else _wr_base(db, eb, d))
    at_d = {f: _plain(getattr(same[-1], f)) for f in WR_FIELDS} if same else before  # in force on d before the write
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
    _wr_carry(db, eb, d, {f: at_d[f] for f in (tuple(values) if values is not None else revert)})
    db.execute(text("""UPDATE worker_rate_mst w JOIN (SELECT worker_rate_id AS id FROM worker_rate_mst WHERE eb_id = :e
        ORDER BY effective_date DESC, worker_rate_id DESC LIMIT 1) x
        SET w.is_active = (w.worker_rate_id = x.id) WHERE w.eb_id = :e"""), {"e": eb})
