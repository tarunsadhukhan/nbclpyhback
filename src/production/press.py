"""
Press production entries (press_production) — production/pressproduction.

Same document as the legacy "Prod - Press" screen (FrmProdPress, PayOProdPress): one
document per fortnight + shift, one line per machine + quality holding the hours,
divisible hours, lost hours and production. prod_date is the fortnight end date
(F/N E. Date). There is no header table: a document is the active rows sharing branch,
prod_date and shift.

The rate is NOT keyed in: it is resolved from the wages quality master
(tbl_nbcl_wages_quality_mst) when a line is first added and snapshotted on the row.
Divisible hours default to hours * 4 but can be keyed (div_hrs). Rate1-4 are
display-only here — wages step 27h computes them.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.list_filters import filter_rows
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.models.hrms import PressProduction
from src.production.beaming import get_fortnights_query, get_work_shifts_query

router = APIRouter()

# ponytail: the press machines (PM%) and the PRESS sheet's Q-codes both live
# under dept_mst 'FINISHING' in nbcl — there is no separate press dept
_PRESS_DEPT = "FINISHING"


# ─── SQL Queries ──────────────────────────────────────────────────────────


def get_press_prod_list_query():
    return text("""
        SELECT
            p.press_prod_id, p.branch_id, p.prod_date, p.shift,
            p.machine_id, mc.machine_name,
            p.quality_id, q.quality_code, q.quality_desc,
            p.prod_qty, p.rate, p.amount,
            p.wk_hrs, p.lost_hrs, p.divisible_hrs, p.rate_per_hrs,
            p.remarks, p.active
        FROM press_production p
        INNER JOIN branch_mst bm ON bm.branch_id = p.branch_id
        LEFT JOIN machine_mst mc ON mc.machine_id = p.machine_id
        LEFT JOIN tbl_nbcl_wages_quality_mst q ON q.quality_id = p.quality_id
        WHERE p.active = 1
          AND bm.co_id = :co_id
          AND (:branch_id IS NULL OR p.branch_id = :branch_id)
          AND (:from_date IS NULL OR p.prod_date >= :from_date)
          AND (:to_date IS NULL OR p.prod_date <= :to_date)
          AND (:search IS NULL
               OR mc.machine_name LIKE :search
               OR q.quality_code LIKE :search
               OR q.quality_desc LIKE :search)
        ORDER BY p.prod_date DESC, mc.machine_name, p.shift, p.press_prod_id
    """)


def get_press_doc_query():
    """Active lines of one document, in entry order."""
    return text("""
        SELECT p.press_prod_id, p.machine_id, mc.machine_name,
               p.quality_id, q.quality_code, q.quality_desc,
               p.prod_qty, p.rate, p.wk_hrs, p.divisible_hrs AS div_hrs, p.lost_hrs
        FROM press_production p
        LEFT JOIN machine_mst mc ON mc.machine_id = p.machine_id
        LEFT JOIN tbl_nbcl_wages_quality_mst q ON q.quality_id = p.quality_id
        WHERE p.active = 1
          AND p.branch_id = :branch_id
          AND p.prod_date = :prod_date
          AND p.shift = :shift
        ORDER BY p.press_prod_id
    """)


def get_press_machines_query():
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
    """branch_id + prod_date (fortnight end) + shift — identifies one document.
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
    return {"branch_id": _int(src, "branch_id"), "prod_date": prod_date, "shift": shift[:5]}


def _parse_line(line: dict) -> dict:
    """One grid line. Divisible hours left empty fall back to hours * 4."""
    values = {
        "machine_id": _int(line, "machine_id"),
        "quality_id": _int(line, "quality_id"),
        "wk_hrs": _num_or_none(line, "wk_hrs"),
        "div_hrs": _num_or_none(line, "div_hrs"),
        "lost_hrs": _num_or_none(line, "lost_hrs") or 0.0,
        "prod_qty": _num_or_none(line, "prod_qty"),
    }
    if not values["wk_hrs"]:
        raise HTTPException(status_code=400, detail="Prod_HR must be greater than 0")
    if not values["prod_qty"]:
        raise HTTPException(status_code=400, detail="Prod_KG must be greater than 0")
    if values["div_hrs"] is None:
        values["div_hrs"] = values["wk_hrs"] * 4
    if values["lost_hrs"] >= values["div_hrs"]:
        raise HTTPException(status_code=400, detail="LHR must be less than Div HR")
    return values


def _parse_lines(lines) -> dict[tuple[int, int], dict]:
    """Every line keyed by machine + quality, which may appear only once."""
    if not isinstance(lines, list) or not lines:
        raise HTTPException(status_code=400, detail="At least one line is required")
    parsed: dict[tuple[int, int], dict] = {}
    for i, line in enumerate(lines, 1):
        try:
            values = _parse_line(line if isinstance(line, dict) else {})
            key = (values["machine_id"], values["quality_id"])
            if key in parsed:
                raise HTTPException(status_code=400, detail="machine + quality already entered")
        except HTTPException as e:
            raise HTTPException(status_code=400, detail=f"Line {i}: {e.detail}")
        parsed[key] = values
    return parsed


def _doc_rows(db: Session, key: dict) -> list[PressProduction]:
    return (
        db.query(PressProduction)
        .filter_by(**key, active=1)
        .order_by(PressProduction.press_prod_id)
        .all()
    )


def _assert_unchanged(rows: list, line_ids) -> None:
    """The document must still be the one the screen loaded (line_ids; empty = new document)."""
    if [r.press_prod_id for r in rows] == sorted(line_ids or []):
        return
    raise HTTPException(
        status_code=409,
        detail="This entry was changed by someone else — reopen it and try again" if line_ids
        else "An entry already exists for this period and shift — open it for editing",
    )


def _resolve_rate(db: Session, quality_id: int) -> float:
    """Press rate as per the wages quality master — never trusted from the client."""
    row = db.execute(get_quality_rate_query(), {"quality_id": quality_id}).fetchone()
    if not row or row.quality_rate is None:
        raise HTTPException(status_code=400, detail="Selected press quality not found")
    return float(row.quality_rate)


# ─── Endpoints ────────────────────────────────────────────────────────────


@router.get("/press_prod_setup")
def press_prod_setup(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Dropdown options: fortnights, shifts, press machines and the press quality
    codes with their per-unit rate."""
    try:
        co_id = request.query_params.get("co_id")
        if not co_id:
            raise HTTPException(status_code=400, detail="co_id is required")
        branch_id = _branch_param(request)
        periods = db.execute(get_fortnights_query(), {
            "co_id": int(co_id), "branch_id": branch_id,
        }).fetchall()
        machines = db.execute(get_press_machines_query(), {
            "dept_desc": _PRESS_DEPT,
        }).fetchall()
        shifts = db.execute(get_work_shifts_query(), {"branch_id": branch_id}).fetchall()
        qualities = db.execute(get_quality_options_query(), {
            "dept_desc": _PRESS_DEPT,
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


@router.get("/get_press_prod_table")
def get_press_prod_table(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Paginated list of press production entries for the selected company/branch."""
    try:
        co_id = request.query_params.get("co_id")
        if not co_id:
            raise HTTPException(status_code=400, detail="co_id is required")

        search = request.query_params.get("search")
        page = int(request.query_params.get("page", 1))
        limit = int(request.query_params.get("limit", 10))

        rows = db.execute(get_press_prod_list_query(), {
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


@router.get("/press_prod_doc")
def get_press_prod_doc(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """One document (?branch_id&prod_date&shift); no lines = not entered yet."""
    try:
        rows = db.execute(get_press_doc_query(), _doc_key(request.query_params)).fetchall()
        return {"data": {"lines": [dict(r._mapping) for r in rows]}}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/press_prod_doc_save")
def press_prod_doc_save(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Create or replace one document. Body: {branch_id, prod_date, shift,
    lines: [{machine_id, quality_id, wk_hrs, div_hrs, lost_hrs, prod_qty}],
    line_ids: [ids as loaded]}.

    Lines are matched by machine + quality: existing ones are updated in place and keep
    their snapshotted rate, new ones take the master rate, missing ones are soft-deleted."""
    try:
        body = parse_json_body(request)
        key = _doc_key(body)
        lines = _parse_lines(body.get("lines"))

        existing = _doc_rows(db, key)
        _assert_unchanged(existing, body.get("line_ids"))

        for row in existing:
            values = lines.pop((row.machine_id, row.quality_id), None)
            if values is None:
                row.active = 0
                continue
            for name, value in values.items():
                setattr(row, name, value)
        db.add_all([
            PressProduction(**key, **values, rate=_resolve_rate(db, values["quality_id"]), active=1)
            for values in lines.values()
        ])
        db.commit()
        return {"message": "Press production saved successfully"}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/press_prod_doc_delete")
def press_prod_doc_delete(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Soft-delete (active = 0) one whole document (?branch_id&prod_date&shift)."""
    try:
        rows = _doc_rows(db, _doc_key(request.query_params))
        if not rows:
            raise HTTPException(status_code=404, detail="Press production entry not found")
        for row in rows:
            row.active = 0
        db.commit()
        return {"message": "Press production entry deleted successfully"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
