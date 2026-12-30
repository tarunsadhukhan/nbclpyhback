"""
Beaming production entries (beaming_production) — production/beamproduction.

Same document as the legacy "Prod - Beaming" screen (FrmProdBeaming, PayOProdBmg +
PayProdBmg1): one document per fortnight + shift + machine, holding the machine
hours / lost hours and one line per quality. prod_date is the fortnight end date
(F/N E. Date).

There is no header table: a document is the active rows sharing branch, prod_date,
shift and machine. The hours belong to the document and the wages SQL SUMs them per
machine + shift, so they are stored on the first line only; the other lines carry 0.

The rate is NOT keyed in: it is resolved from the wages quality master
(tbl_nbcl_wages_quality_mst, BEAMING dept) when a quality is first added and
snapshotted on the row; amount = rate * prod_qty is a stored generated column.
Lost-hour value, KAV and Rate1-3 are display-only here — wages step 27g computes them.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.list_filters import filter_rows
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.models.hrms import BeamingProduction

router = APIRouter()

# ponytail: dept matched by name — the sheet's machines and Q-codes both live
# under dept_mst 'BEAMING'; make it configurable if another tenant names it differently
_BEAMING_DEPT = "BEAMING"


# ─── SQL Queries ──────────────────────────────────────────────────────────


def get_beaming_prod_list_query():
    return text("""
        SELECT
            b.beaming_prod_id, b.branch_id, b.prod_date, b.shift,
            b.machine_id, mc.machine_name,
            b.quality_id, q.quality_code, q.quality_desc,
            b.prod_qty, b.rate, b.amount,
            b.wk_hrs, b.lost_hrs, b.divisible_hrs, b.remarks, b.active
        FROM beaming_production b
        INNER JOIN branch_mst bm ON bm.branch_id = b.branch_id
        LEFT JOIN machine_mst mc ON mc.machine_id = b.machine_id
        LEFT JOIN tbl_nbcl_wages_quality_mst q ON q.quality_id = b.quality_id
        WHERE b.active = 1
          AND bm.co_id = :co_id
          AND (:branch_id IS NULL OR b.branch_id = :branch_id)
          AND (:from_date IS NULL OR b.prod_date >= :from_date)
          AND (:to_date IS NULL OR b.prod_date <= :to_date)
          AND (:search IS NULL
               OR mc.machine_name LIKE :search
               OR q.quality_code LIKE :search
               OR q.quality_desc LIKE :search)
        ORDER BY b.prod_date DESC, mc.machine_name, b.shift, b.beaming_prod_id
    """)


def get_beaming_doc_query():
    """Active lines of one document, in entry order."""
    return text("""
        SELECT b.beaming_prod_id, b.quality_id, q.quality_code, q.quality_desc,
               b.prod_qty, b.rate, b.wk_hrs, b.lost_hrs
        FROM beaming_production b
        LEFT JOIN tbl_nbcl_wages_quality_mst q ON q.quality_id = b.quality_id
        WHERE b.active = 1
          AND b.branch_id = :branch_id
          AND b.prod_date = :prod_date
          AND b.shift = :shift
          AND b.machine_id = :machine_id
        ORDER BY b.beaming_prod_id
    """)


def get_fortnights_query():
    """Fortnightly pay periods, newest first. pay_period also holds the monthly
    staff periods, under the same names (DEC/26/02), hence the length check."""
    return text("""
        SELECT DISTINCT pp.TO_DATE AS to_date, pp.name
        FROM pay_period pp
        WHERE pp.COMPANY_ID = :co_id
          AND (:branch_id IS NULL OR pp.branch_id IS NULL OR pp.branch_id = :branch_id)
          AND DATEDIFF(pp.TO_DATE, pp.FROM_DATE) < 16
        ORDER BY pp.TO_DATE DESC
    """)


def get_work_shifts_query():
    """A / B / C — shift names, not spells: wages match beaming on shift_mst.shift_name."""
    return text("""
        SELECT DISTINCT s.shift_name
        FROM shift_mst s
        WHERE COALESCE(s.status, 1) = 1
          AND (:branch_id IS NULL OR s.branch_id IS NULL OR s.branch_id = :branch_id)
        ORDER BY s.shift_name
    """)


def get_beaming_machines_query():
    return text("""
        SELECT mc.machine_id, mc.machine_name
        FROM machine_mst mc
        INNER JOIN dept_mst d ON d.dept_id = mc.dept_id
        WHERE mc.active = 1 AND d.dept_desc = :dept_desc
        ORDER BY mc.machine_name
    """)


def get_quality_options_query():
    return text("""
        SELECT q.quality_id, q.quality_code, q.quality_desc, q.quality_rate
        FROM tbl_nbcl_wages_quality_mst q
        INNER JOIN dept_mst d ON d.dept_id = q.dept_id
        WHERE q.active = 1 AND d.dept_desc = :dept_desc
        ORDER BY q.quality_code
    """)


def get_quality_rate_query():
    return text("""
        SELECT quality_rate FROM tbl_nbcl_wages_quality_mst
        WHERE quality_id = :quality_id AND active = 1
    """)


# ─── Helpers ──────────────────────────────────────────────────────────────


def _branch_param(request: Request) -> int | None:
    raw = request.query_params.get("branch_id")
    return int(raw) if raw not in (None, "", "null") else None


def _int(body: dict, name: str) -> int:
    v = body.get(name)
    if v in (None, "", "null"):
        raise HTTPException(status_code=400, detail=f"{name} is required")
    try:
        return int(v)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{name} must be an integer")


def _num_or_none(body: dict, name: str) -> float | None:
    v = body.get(name)
    if v in (None, ""):
        return None
    try:
        val = float(v)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{name} must be a number")
    if val < 0:
        raise HTTPException(status_code=400, detail=f"{name} must be zero or more")
    return val


def _doc_key(src) -> dict:
    """branch_id + prod_date (fortnight end) + shift + machine_id — identifies one document.
    `src` is a JSON body or the query params."""
    raw_date = str(src.get("prod_date") or "").strip()
    if not raw_date:
        raise HTTPException(status_code=400, detail="prod_date is required")
    try:
        prod_date = date.fromisoformat(raw_date[:10])
    except ValueError:
        raise HTTPException(status_code=400, detail="prod_date must be YYYY-MM-DD")
    shift = str(src.get("shift") or "").strip().upper()
    if not shift:
        raise HTTPException(status_code=400, detail="shift is required")
    return {
        "branch_id": _int(src, "branch_id"),
        "prod_date": prod_date,
        "shift": shift[:5],
        "machine_id": _int(src, "machine_id"),
    }


def _parse_hours(body: dict) -> tuple[float, float]:
    """Machine hours and lost hours; the effective hours must stay above zero."""
    wk_hrs = _num_or_none(body, "wk_hrs")
    lost_hrs = _num_or_none(body, "lost_hrs") or 0.0
    if not wk_hrs:
        raise HTTPException(status_code=400, detail="Machine hours must be greater than 0")
    if lost_hrs >= wk_hrs:
        raise HTTPException(status_code=400, detail="Lost hours must be less than machine hours")
    return wk_hrs, lost_hrs


def _parse_lines(lines) -> list[dict]:
    """Quality + production of every line; a quality may appear only once."""
    if not isinstance(lines, list) or not lines:
        raise HTTPException(status_code=400, detail="At least one quality line is required")
    seen: set[int] = set()
    parsed = []
    for i, line in enumerate(lines, 1):
        line = line if isinstance(line, dict) else {}
        try:
            quality_id = _int(line, "quality_id")
            prod_qty = _num_or_none(line, "prod_qty")
            if not prod_qty:
                raise HTTPException(status_code=400, detail="prod_qty must be greater than 0")
            if quality_id in seen:
                raise HTTPException(status_code=400, detail="quality already entered")
        except HTTPException as e:
            raise HTTPException(status_code=400, detail=f"Line {i}: {e.detail}")
        seen.add(quality_id)
        parsed.append({"quality_id": quality_id, "prod_qty": prod_qty})
    return parsed


def _doc_rows(db: Session, key: dict) -> list[BeamingProduction]:
    return (
        db.query(BeamingProduction)
        .filter_by(**key, active=1)
        .order_by(BeamingProduction.beaming_prod_id)
        .all()
    )


def _assert_unchanged(rows: list, line_ids) -> None:
    """The document must still be the one the screen loaded (line_ids; empty = new document)."""
    if [r.beaming_prod_id for r in rows] == sorted(line_ids or []):
        return
    raise HTTPException(
        status_code=409,
        detail="This machine entry was changed by someone else — reopen it and try again" if line_ids
        else "An entry already exists for this period, shift and machine — open it for editing",
    )


def _resolve_rate(db: Session, quality_id: int) -> float:
    """Beaming rate as per the wages quality master — never trusted from the client."""
    row = db.execute(get_quality_rate_query(), {"quality_id": quality_id}).fetchone()
    if not row or row.quality_rate is None:
        raise HTTPException(status_code=400, detail="Selected beaming quality not found")
    return float(row.quality_rate)


# ─── Endpoints ────────────────────────────────────────────────────────────


@router.get("/beaming_prod_setup")
def beaming_prod_setup(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Dropdown options: fortnights, shifts, beaming machines and the beaming
    quality codes with their per-unit rate."""
    try:
        co_id = request.query_params.get("co_id")
        if not co_id:
            raise HTTPException(status_code=400, detail="co_id is required")
        branch_id = _branch_param(request)
        periods = db.execute(get_fortnights_query(), {
            "co_id": int(co_id), "branch_id": branch_id,
        }).fetchall()
        machines = db.execute(get_beaming_machines_query(), {
            "dept_desc": _BEAMING_DEPT,
        }).fetchall()
        shifts = db.execute(get_work_shifts_query(), {"branch_id": branch_id}).fetchall()
        qualities = db.execute(get_quality_options_query(), {
            "dept_desc": _BEAMING_DEPT,
        }).fetchall()

        return {
            "data": {
                "periods": [
                    {"value": r.to_date.isoformat(), "label": r.name or r.to_date.isoformat()}
                    for r in periods
                ],
                "machines": [
                    {"value": str(r.machine_id), "label": r.machine_name}
                    for r in machines
                ],
                "shifts": [
                    {"value": r.shift_name, "label": r.shift_name} for r in shifts
                ],
                "qualities": [
                    {
                        "value": str(m["quality_id"]),
                        "label": f"{m['quality_code']} - {m['quality_desc'] or ''}".rstrip(" -"),
                        "quality_code": m["quality_code"],
                        "quality_desc": m["quality_desc"],
                        "quality_rate": float(m["quality_rate"]) if m["quality_rate"] is not None else None,
                    }
                    for m in (dict(r._mapping) for r in qualities)
                ],
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/get_beaming_prod_table")
def get_beaming_prod_table(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Paginated list of beaming production entries for the selected company/branch."""
    try:
        co_id = request.query_params.get("co_id")
        if not co_id:
            raise HTTPException(status_code=400, detail="co_id is required")

        search = request.query_params.get("search")
        page = int(request.query_params.get("page", 1))
        limit = int(request.query_params.get("limit", 10))

        rows = db.execute(get_beaming_prod_list_query(), {
            "co_id": int(co_id),
            "branch_id": _branch_param(request),
            "from_date": request.query_params.get("from_date") or None,
            "to_date": request.query_params.get("to_date") or None,
            "search": f"%{search}%" if search else None,
        }).fetchall()
        all_data = [dict(r._mapping) for r in rows]
        all_data = filter_rows(
            all_data, request.query_params,
            exact={"shift": ("shift",), "quality_id": ("quality_id",), "machine_id": ("machine_id",)},
            numbers=("prod_qty", "wk_hrs", "lost_hrs"),
        )

        # ponytail: in-memory pagination like the sibling pages; SQL LIMIT if it grows
        total = len(all_data)
        start = (page - 1) * limit
        return {
            "data": all_data[start:start + limit],
            "total": total,
            "page": page,
            "limit": limit,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/beaming_prod_doc")
def get_beaming_prod_doc(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """One document (?branch_id&prod_date&shift&machine_id); no lines = not entered yet."""
    try:
        rows = db.execute(get_beaming_doc_query(), _doc_key(request.query_params)).fetchall()
        return {
            "data": {
                "wk_hrs": sum(r.wk_hrs or 0 for r in rows),
                "lost_hrs": sum(r.lost_hrs or 0 for r in rows),
                "lines": [
                    {
                        "beaming_prod_id": r.beaming_prod_id,
                        "quality_id": r.quality_id,
                        "quality_code": r.quality_code,
                        "quality_desc": r.quality_desc,
                        "prod_qty": r.prod_qty,
                        "rate": r.rate,
                    }
                    for r in rows
                ],
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/beaming_prod_doc_save")
def beaming_prod_doc_save(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Create or replace one document. Body: {branch_id, prod_date, shift, machine_id,
    wk_hrs, lost_hrs, lines: [{quality_id, prod_qty}], line_ids: [ids as loaded]}.

    Lines are matched by quality: existing ones are updated in place and keep their
    snapshotted rate, new ones take the master rate, missing ones are soft-deleted."""
    try:
        body = parse_json_body(request)
        key = _doc_key(body)
        wk_hrs, lost_hrs = _parse_hours(body)
        lines = _parse_lines(body.get("lines"))

        existing = _doc_rows(db, key)
        _assert_unchanged(existing, body.get("line_ids"))

        qty = {line["quality_id"]: line["prod_qty"] for line in lines}
        kept = []
        for row in existing:
            if row.quality_id in qty:
                row.prod_qty = qty.pop(row.quality_id)
                kept.append(row)
            else:
                row.active = 0
        added = [
            BeamingProduction(**key, quality_id=q, prod_qty=p, rate=_resolve_rate(db, q), active=1)
            for q, p in qty.items()
        ]
        for n, row in enumerate(kept + added):
            row.wk_hrs, row.lost_hrs = (wk_hrs, lost_hrs) if n == 0 else (0, 0)
        db.add_all(added)
        db.commit()
        return {"message": "Beaming production saved successfully"}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/beaming_prod_doc_delete")
def beaming_prod_doc_delete(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Soft-delete (active = 0) one whole document (?branch_id&prod_date&shift&machine_id)."""
    try:
        rows = _doc_rows(db, _doc_key(request.query_params))
        if not rows:
            raise HTTPException(status_code=404, detail="Beaming production entry not found")
        for row in rows:
            row.active = 0
        db.commit()
        return {"message": "Beaming production entry deleted successfully"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
