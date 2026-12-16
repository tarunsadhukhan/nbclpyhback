"""
HRMS section dashboard — one read-only summary call behind the portal's HRMS landing page
(/dashboardportal/hrms). Mounted at /api/hrmsDashboard.

Figures for the selected branches on one day (default: the latest day with attendance), plus a
trend over the days before it:
- active hands: employees who worked (duty or OT) at least one day in the trend window. The
  employee master keeps thousands of long-gone workers marked active, so it can't give a headcount.
- present: distinct employees with a duty (R) attendance row that day; OT hands: with an OT (O) row
- present by department and main shift, active hands vs present by department
- daily present / OT trend
- leave requests of current employees waiting for approval, and approved leaves covering the day

Attendance counts every active row that is not rejected or cancelled, so today's figures show
before the day's attendance is approved (the Attendance Register reports count approved rows only).
"""
import logging
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import bindparam
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.config.db import get_tenant_db

logger = logging.getLogger(__name__)
router = APIRouter()

EXCLUDED_ATTENDANCE_STATUSES = (4, 6)     # rejected, cancelled
PENDING_LEAVE_STATUSES = (1, 20)          # open, pending approval
MAX_TREND_DAYS = 90


def _branches(sql: str):
    return text(sql).bindparams(bindparam("branch_ids", expanding=True))


LATEST_DATE_SQL = """
    SELECT MAX(da.attendance_date) AS d
    FROM daily_attendance da
    WHERE da.branch_id IN :branch_ids AND da.is_active = 1 AND da.attendance_date <= :today
      AND CAST(da.status_id AS UNSIGNED) NOT IN (4, 6)
"""

ACTIVE_HANDS_BY_DEPT_SQL = """
    SELECT IFNULL(d.dept_desc, 'UNASSIGNED') AS dept, COUNT(DISTINCT da.eb_id) AS active_hands
    FROM daily_attendance da
    LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = da.worked_department_id
    LEFT JOIN dept_mst d ON d.dept_id = sd.dept_id
    WHERE da.branch_id IN :branch_ids AND da.attendance_date BETWEEN :f AND :t AND da.is_active = 1
      AND CAST(da.status_id AS UNSIGNED) NOT IN (4, 6)
    GROUP BY IFNULL(d.dept_desc, 'UNASSIGNED')
"""

ACTIVE_HANDS_SQL = """
    SELECT COUNT(DISTINCT da.eb_id)
    FROM daily_attendance da
    WHERE da.branch_id IN :branch_ids AND da.attendance_date BETWEEN :f AND :t AND da.is_active = 1
      AND CAST(da.status_id AS UNSIGNED) NOT IN (4, 6)
"""

PRESENT_BY_DEPT_SHIFT_SQL = """
    SELECT IFNULL(d.dept_desc, 'UNASSIGNED') AS dept, IFNULL(sh.shift_name, '-') AS shift,
           COUNT(DISTINCT da.eb_id) AS present
    FROM daily_attendance da
    LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = da.worked_department_id
    LEFT JOIN dept_mst d ON d.dept_id = sd.dept_id
    LEFT JOIN spell_mst sp ON sp.spell_id = da.spell_id
    LEFT JOIN shift_mst sh ON sh.shift_id = sp.shift_id
    WHERE da.branch_id IN :branch_ids AND da.attendance_date = :day AND da.is_active = 1
      AND da.attendance_type = 'R' AND CAST(da.status_id AS UNSIGNED) NOT IN (4, 6)
    GROUP BY IFNULL(d.dept_desc, 'UNASSIGNED'), IFNULL(sh.shift_name, '-')
"""

DAY_TOTALS_SQL = """
    SELECT da.attendance_date AS day,
           COUNT(DISTINCT CASE WHEN da.attendance_type = 'R' THEN da.eb_id END) AS present,
           COUNT(DISTINCT CASE WHEN da.attendance_type = 'O' THEN da.eb_id END) AS ot_hands,
           ROUND(SUM(IFNULL(da.working_hours, 0) - IFNULL(da.idle_hours, 0)), 1) AS work_hours
    FROM daily_attendance da
    WHERE da.branch_id IN :branch_ids AND da.attendance_date BETWEEN :f AND :t AND da.is_active = 1
      AND CAST(da.status_id AS UNSIGNED) NOT IN (4, 6)
    GROUP BY da.attendance_date
    ORDER BY da.attendance_date
"""

PENDING_LEAVES_SQL = """
    SELECT lt.leave_transaction_id, o.emp_code,
           CONCAT_WS(' ', NULLIF(TRIM(p.first_name), ''), NULLIF(TRIM(p.last_name), '')) AS name,
           ltp.leave_type_description AS leave_type, lt.leave_from_date, lt.leave_to_date,
           CAST(lt.status AS UNSIGNED) AS status
    FROM leave_transactions lt
    JOIN hrms_ed_official_details o ON o.eb_id = lt.eb_id AND o.active = 1
    LEFT JOIN hrms_ed_personal_details p ON p.eb_id = lt.eb_id
    LEFT JOIN hrms_leave_types_mst ltp ON ltp.leave_type_id = lt.leave_type_id
    WHERE lt.branch_id IN :branch_ids AND CAST(lt.status AS UNSIGNED) IN (1, 20)
    ORDER BY lt.leave_from_date DESC, lt.leave_transaction_id DESC
"""

ON_LEAVE_SQL = """
    SELECT COUNT(DISTINCT lt.eb_id) AS on_leave
    FROM leave_transactions lt
    WHERE lt.branch_id IN :branch_ids AND CAST(lt.status AS UNSIGNED) = 3
      AND :day BETWEEN lt.leave_from_date AND lt.leave_to_date
"""


def _parse_branch_ids(raw: str | None) -> list[int]:
    if not raw:
        raise HTTPException(status_code=400, detail="branch_ids is required")
    try:
        ids = [int(x) for x in raw.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid branch_ids format")
    if not ids:
        raise HTTPException(status_code=400, detail="branch_ids is required")
    return ids


def _iso(d) -> str | None:
    return d.isoformat() if isinstance(d, (date, datetime)) else d


def build_summary(db: Session, branch_ids: list[int], day: date | None, days: int) -> dict:
    """Assemble the dashboard payload; `day` None means the latest day with attendance."""
    if day is None:
        latest = db.execute(_branches(LATEST_DATE_SQL),
                            {"branch_ids": branch_ids, "today": date.today()}).scalar()
        day = latest or date.today()
        if isinstance(day, datetime):
            day = day.date()

    p = {"branch_ids": branch_ids}
    window = {**p, "f": day - timedelta(days=days - 1), "t": day}

    headcount_rows = [dict(r._mapping) for r in db.execute(_branches(ACTIVE_HANDS_BY_DEPT_SQL), window)]
    by_shift_rows = [dict(r._mapping) for r in db.execute(_branches(PRESENT_BY_DEPT_SHIFT_SQL), {**p, "day": day})]
    trend_rows = [dict(r._mapping) for r in db.execute(_branches(DAY_TOTALS_SQL), window)]
    active_hands = int(db.execute(_branches(ACTIVE_HANDS_SQL), window).scalar() or 0)
    pending_rows = [dict(r._mapping) for r in db.execute(_branches(PENDING_LEAVES_SQL), p)]
    on_leave = int(db.execute(_branches(ON_LEAVE_SQL), {**p, "day": day}).scalar() or 0)

    # present by department x main shift, plus each department's active hands
    shifts = sorted({r["shift"] for r in by_shift_rows})
    depts: dict[str, dict] = {}
    for r in headcount_rows:
        depts.setdefault(r["dept"], {"dept": r["dept"], "active_hands": 0, "present": 0})["active_hands"] = int(r["active_hands"])
    for r in by_shift_rows:
        row = depts.setdefault(r["dept"], {"dept": r["dept"], "active_hands": 0, "present": 0})
        row[r["shift"]] = int(r["present"])
        row["present"] += int(r["present"])
    by_dept = sorted(depts.values(), key=lambda r: (-r["present"], -r["active_hands"], r["dept"]))

    today_totals = next((r for r in trend_rows if r["day"] == day), None)
    present = int(today_totals["present"]) if today_totals else 0

    return {
        "date": day.isoformat(),
        "days": days,
        "kpis": {
            "active_hands": active_hands,
            "present": present,
            "attendance_pct": round(present * 100.0 / active_hands, 1) if active_hands else None,
            "ot_hands": int(today_totals["ot_hands"]) if today_totals else 0,
            "work_hours": float(today_totals["work_hours"] or 0) if today_totals else 0.0,
            "on_leave": on_leave,
            "pending_leaves": len(pending_rows),
        },
        "shifts": shifts,
        "by_dept": by_dept,
        "trend": [
            {"day": _iso(r["day"]), "present": int(r["present"]), "ot_hands": int(r["ot_hands"]),
             "work_hours": float(r["work_hours"] or 0)}
            for r in trend_rows
        ],
        "pending_leaves": [
            {**r, "leave_from_date": _iso(r["leave_from_date"]), "leave_to_date": _iso(r["leave_to_date"]),
             "status": int(r["status"]) if r["status"] is not None else None}
            for r in pending_rows[:10]
        ],
    }


@router.get("/summary")
def hrms_dashboard_summary(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    try:
        branch_ids = _parse_branch_ids(request.query_params.get("branch_ids"))

        raw_day = request.query_params.get("date")
        try:
            day = date.fromisoformat(raw_day) if raw_day else None
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format, expected YYYY-MM-DD")

        try:
            days = int(request.query_params.get("days") or 30)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid days format")
        days = max(1, min(days, MAX_TREND_DAYS))

        return {"data": build_summary(db, branch_ids, day, days)}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("HRMS dashboard summary failed")
        raise HTTPException(status_code=500, detail=str(e))
