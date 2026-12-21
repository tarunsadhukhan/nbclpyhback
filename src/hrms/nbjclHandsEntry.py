"""
HRMS > Daily Hands Entry — hands typed in by hand for the staff rows of NBJCL Reports > Attendance
Register > Daily Shift Wise Hands (201 CLERK ... 303 Cont.Labour), as the legacy workbook "DLY HAND.xlsx"
had them typed. One value per date / row / main shift (A, B, C) / report column (PR., PF, T, RB, V, EXT, V1, K);
the report adds them to the hands it counts from attendance. Mounted at /api/nbjclHandsEntry.

Tables (dbqueries/migrations/nbjcl_daily_hands_entry.sql): hands_complement_manual holds the values,
hands_complement_row_mst.manual_entry picks the rows offered, hands_complement_manual_col adds V.
"""
import logging
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.nbjclAttendanceReports import HANDS_SHIFTS, _hands_layout, hands_col_order

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_HANDS = 10000


def _date(value) -> date:
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="date is required (YYYY-MM-DD)")


def _branch(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="branch_id is required")


def _entry_layout(db: Session, b: int) -> tuple[list, list[str]]:
    """Rows offered on the entry screen (with their section's total label) and the column abbreviations."""
    _, _, cata = _hands_layout(db, b)
    rows = db.execute(text("""
        SELECT r.row_id, r.row_name, s.total_label
        FROM hands_complement_section_mst s
        JOIN hands_complement_row_mst r ON r.section_id = s.section_id AND r.active = 1 AND r.manual_entry = 1
        WHERE s.branch_id = :b AND s.active = 1
        ORDER BY s.section_order, r.row_order"""), {"b": b}).fetchall()
    order = hands_col_order(db, b, cata)
    return rows, sorted(order, key=order.get)


@router.get("/entry")
def get_hands_entry(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Rows, columns and the hands already entered for one branch and date."""
    try:
        b = _branch(request.query_params.get("branch_id"))
        d = _date(request.query_params.get("date"))
        rows, cols = _entry_layout(db, b)
        if not rows:
            raise HTTPException(status_code=400, detail="Daily Hands Entry is not set up for this branch")
        values = [{"row_id": r.row_id, "shift": r.shift_name, "abbr": r.abbr, "hands": float(r.hands)}
                  for r in db.execute(text("""
                      SELECT row_id, shift_name, abbr, hands FROM hands_complement_manual
                      WHERE branch_id = :b AND entry_date = :d"""), {"b": b, "d": d}).fetchall()]
        return {"data": {
            "rows": [{"row_id": r.row_id, "row_name": r.row_name, "section": r.total_label or ""} for r in rows],
            "columns": cols,
            "shifts": list(HANDS_SHIFTS),
            "values": values,
        }}
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error(f"Daily hands entry load failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/entry")
def save_hands_entry(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Replace the hands of one branch and date with the posted values ({row_id, shift, abbr, hands});
    blank or zero values are not stored."""
    try:
        body = parse_json_body(request) or {}
        b = _branch(body.get("branch_id"))
        d = _date(body.get("date"))
        rows, cols = _entry_layout(db, b)
        row_ids = {r.row_id for r in rows}
        keep: dict[tuple, float] = {}
        for v in body.get("values") or []:
            try:
                row_id, hands = int(v.get("row_id")), float(v.get("hands") or 0)
            except (TypeError, ValueError, AttributeError):
                raise HTTPException(status_code=400, detail="Each value needs a row_id and a number of hands")
            shift, abbr = str(v.get("shift") or ""), str(v.get("abbr") or "")
            if row_id not in row_ids:
                raise HTTPException(status_code=400, detail=f"Row {row_id} is not open for entry")
            if shift not in HANDS_SHIFTS or abbr not in cols:
                raise HTTPException(status_code=400, detail=f"Unknown shift / column '{shift} {abbr}'")
            if hands < 0 or hands > MAX_HANDS:
                raise HTTPException(status_code=400, detail="Hands must be between 0 and 10000")
            if round(hands, 2):
                keep[(row_id, shift, abbr)] = round(hands, 2)

        db.execute(text("DELETE FROM hands_complement_manual WHERE branch_id = :b AND entry_date = :d"),
                   {"b": b, "d": d})
        for (row_id, shift, abbr), hands in keep.items():
            db.execute(text("""
                INSERT INTO hands_complement_manual (branch_id, entry_date, row_id, shift_name, abbr, hands)
                VALUES (:b, :d, :row_id, :shift, :abbr, :hands)"""),
                {"b": b, "d": d, "row_id": row_id, "shift": shift, "abbr": abbr, "hands": hands})
        db.commit()
        return {"data": {"saved": len(keep)}, "message": f"Saved hands for {d:%d-%m-%Y}"}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.error(f"Daily hands entry save failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
