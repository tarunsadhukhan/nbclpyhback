"""
HRMS Leave Request (transaction) API endpoints.

Backed by the `leave_transactions` table, which is scoped by `branch_id`
(the branch selected in the portal left sidebar). A leave request links an
employee (eb_id, validated by emp_code in hrms_ed_official_details *within the
selected branch*) to a leave type (hrms_leave_types_mst) for a date range.

Endpoints (registered under /api/hrms):
    GET  /leave_request_list
    GET  /leave_request_by_id/{id}
    POST /leave_request_create
    PUT  /leave_request_edit/{id}
    PUT  /leave_request_approve/{id}
    PUT  /leave_request_reject/{id}
    GET  /leave_ledger/{eb_no}
    GET  /leave_available_list
    GET  /leave_periods
    GET  /leave_list_periods
    GET  /worker_by_eb_no/{eb_no}
    GET  /leave_employees
"""

from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.config.db import get_tenant_db
from src.common.list_filters import filter_rows
from src.common.utils import parse_json_body
from src.hrms.leaveBalance import (
    DAYS_OF_WEEK,
    get_available_leave,
    get_fortnights_around,
    get_saved_allocation,
    get_saved_fortnight,
    get_year_balances,
    is_balance_controlled,
    release_balance,
    take_balance,
    write_leave_days,
)
from src.hrms.leaveProcess import open_fortnights, refuse_locked_fortnight

router = APIRouter()

# Status workflow IDs (kept in sync with the frontend STATUS_LABELS map).
STATUS_APPROVED = 3
STATUS_REJECTED = 4
STATUS_CANCELLED = 6
# Statuses from which a request can still be approved / rejected / edited.
PENDING_STATUSES = (1, 20, 21)
LOCKED_STATUSES = (STATUS_APPROVED, STATUS_REJECTED, STATUS_CANCELLED)


# ─── SQL Queries ────────────────────────────────────────────────────


def get_leave_request_list_query(has_day_off: bool, has_periods: bool):
    period_join = """
        LEFT JOIN (
            SELECT leave_transaction_id, MAX(pay_period_id) AS pay_period_id
            FROM leave_ledger_allocation WHERE leave_transaction_id IS NOT NULL GROUP BY leave_transaction_id
        ) a ON a.leave_transaction_id = lt.leave_transaction_id
        LEFT JOIN pay_period pp ON pp.ID = a.pay_period_id""" if has_periods else ""
    return text(f"""
        SELECT
            lt.leave_transaction_id,
            lt.leave_transaction_id                          AS id,
            lt.eb_id,
            COALESCE(o.emp_code, '')                         AS eb_no,
            TRIM(CONCAT(
                COALESCE(p.first_name, ''), ' ',
                COALESCE(p.middle_name, ''), ' ',
                COALESCE(p.last_name, '')))                  AS worker_name,
            lt.leave_type_id,
            ltp.leave_type_description                       AS leave_type,
            lt.leave_from_date,
            lt.leave_to_date,
            {'pp.name' if has_periods else 'NULL'}           AS period_name,
            lt.non_working_days,
            {'lt.day_off' if has_day_off else 'NULL'}        AS day_off,
            lt.leave_purpose,
            CAST(lt.status AS UNSIGNED)                      AS status
        FROM leave_transactions lt
        LEFT JOIN hrms_ed_official_details o   ON o.eb_id = lt.eb_id AND o.active = 1
        LEFT JOIN hrms_ed_personal_details  p  ON p.eb_id = lt.eb_id
        LEFT JOIN hrms_leave_types_mst      ltp ON ltp.leave_type_id = lt.leave_type_id{period_join}
        WHERE lt.branch_id = :branch_id
          AND (:leave_type_id IS NULL OR lt.leave_type_id = :leave_type_id)
          AND (:eb_no IS NULL OR o.emp_code = :eb_no)
          AND (:status_id IS NULL OR CAST(lt.status AS UNSIGNED) = :status_id)
          AND (:pay_period_id IS NULL{' OR a.pay_period_id = :pay_period_id' if has_periods else ''})
          AND (:search IS NULL
               OR p.first_name LIKE :search
               OR p.last_name LIKE :search
               OR o.emp_code LIKE :search)
        ORDER BY lt.leave_transaction_id DESC
    """)


def get_leave_request_by_id_query():
    return text("""
        SELECT
            lt.leave_transaction_id,
            lt.eb_id,
            lt.branch_id,
            COALESCE(o.emp_code, '')                         AS eb_no,
            TRIM(CONCAT(
                COALESCE(p.first_name, ''), ' ',
                COALESCE(p.middle_name, ''), ' ',
                COALESCE(p.last_name, '')))                  AS worker_name,
            lt.leave_type_id,
            ltp.leave_type_description                       AS leave_type,
            lt.leave_from_date,
            lt.leave_to_date,
            lt.non_working_days,
            lt.leave_purpose,
            CAST(lt.status AS UNSIGNED)                      AS status,
            lt.updated_by
        FROM leave_transactions lt
        LEFT JOIN hrms_ed_official_details o   ON o.eb_id = lt.eb_id AND o.active = 1
        LEFT JOIN hrms_ed_personal_details  p  ON p.eb_id = lt.eb_id
        LEFT JOIN hrms_leave_types_mst      ltp ON ltp.leave_type_id = lt.leave_type_id
        WHERE lt.leave_transaction_id = :leave_transaction_id
    """)


def get_worker_by_eb_no_query():
    """Validate an EB No (emp_code) against official details *within a branch*."""
    return text("""
        SELECT
            o.eb_id,
            o.emp_code                                       AS eb_no,
            o.branch_id,
            TRIM(CONCAT(
                COALESCE(p.first_name, ''), ' ',
                COALESCE(p.middle_name, ''), ' ',
                COALESCE(p.last_name, '')))                  AS worker_name,
            p.status_id                                      AS emp_status
        FROM hrms_ed_official_details o
        LEFT JOIN hrms_ed_personal_details p
               ON p.eb_id = o.eb_id AND (p.active = 1 OR p.active IS NULL)
        WHERE o.emp_code = :emp_code AND o.active = 1 AND o.branch_id = :branch_id
        LIMIT 1
    """)


def get_worker_leave_info_query():
    """Department and last attendance date of an employee."""
    return text("""
        SELECT COALESCE(d.dept_desc, '') AS department,
               (SELECT MAX(da.attendance_date) FROM daily_attendance da
                WHERE da.eb_id = o.eb_id AND da.is_active = 1) AS last_working_date
        FROM hrms_ed_official_details o
        LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = o.sub_dept_id
        LEFT JOIN dept_mst d ON d.dept_id = sd.dept_id
        WHERE o.eb_id = :eb_id AND o.active = 1
    """)


def get_worker_holidays_query():
    """Holidays of an employee, from one year back."""
    return text("""
        SELECT DISTINCT h.holiday_date FROM hrms_holiday_transactions t
        JOIN holiday_master h ON h.holiday_id = t.holiday_id AND h.status = 3
        WHERE t.eb_id = :eb_id AND h.holiday_date >= CURDATE() - INTERVAL 1 YEAR
        ORDER BY h.holiday_date
    """)


def get_leave_taken_query():
    """Leaves already taken this month / year per leave type for an employee."""
    return text("""
        SELECT
            lt.leave_type_id,
            ltp.leave_type_description                       AS leave_type,
            SUM(CASE WHEN MONTH(lt.leave_from_date) = MONTH(CURDATE())
                      AND YEAR(lt.leave_from_date) = YEAR(CURDATE())
                     THEN DATEDIFF(lt.leave_to_date, lt.leave_from_date) + 1
                     ELSE 0 END)                             AS leaves_taken_this_month,
            SUM(CASE WHEN YEAR(lt.leave_from_date) = YEAR(CURDATE())
                     THEN DATEDIFF(lt.leave_to_date, lt.leave_from_date) + 1
                     ELSE 0 END)                             AS leaves_taken_this_year
        FROM leave_transactions lt
        LEFT JOIN hrms_leave_types_mst ltp ON ltp.leave_type_id = lt.leave_type_id
        WHERE lt.eb_id = :eb_id
          AND lt.branch_id = :branch_id
          AND CAST(lt.status AS UNSIGNED) NOT IN (4, 6)
        GROUP BY lt.leave_type_id, ltp.leave_type_description
    """)


def get_controlled_leave_types_query():
    """Paid leave types of the branch's company that have leave year openings."""
    return text("""
        SELECT m.leave_type_id
        FROM hrms_leave_types_mst m
        JOIN branch_mst b ON b.co_id = m.company_id
        WHERE b.branch_id = :branch_id AND m.payable = 'Y' AND m.is_active = 1
          AND EXISTS (SELECT 1 FROM leave_ledger_tran l WHERE l.leave_type_id = m.leave_type_id)
    """)


# ─── Helpers ────────────────────────────────────────────────────────


def _require_branch_id(request: Request) -> int:
    branch_id = request.query_params.get("branch_id")
    if not branch_id:
        raise HTTPException(status_code=400, detail="branch_id is required")
    return int(branch_id)


def _has_column(db: Session, table: str, column: str) -> bool:
    return bool(db.execute(text("""
        SELECT COUNT(*) FROM information_schema.columns
        WHERE table_schema = DATABASE() AND table_name = :table AND column_name = :column
    """), {"table": table, "column": column}).scalar())


def _has_day_off(db: Session) -> bool:
    """False for a tenant without migration add_leave_day_off.sql."""
    return _has_column(db, "leave_transactions", "day_off")


def _has_periods(db: Session) -> bool:
    """False for a tenant without migration create_leave_ledger_allocation.sql."""
    return _has_column(db, "leave_ledger_allocation", "pay_period_id")


def _get_day_off(db: Session, leave_transaction_id: int) -> str | None:
    if not _has_day_off(db):
        return None
    return db.execute(text("SELECT day_off FROM leave_transactions WHERE leave_transaction_id = :id"),
                      {"id": leave_transaction_id}).scalar()


def _save_day_off(db: Session, leave_transaction_id: int, day_off) -> None:
    if day_off and day_off not in DAYS_OF_WEEK:
        raise HTTPException(status_code=400, detail="D/Off is not a day of the week")
    if _has_day_off(db):
        db.execute(text("UPDATE leave_transactions SET day_off = :day_off WHERE leave_transaction_id = :id"),
                   {"day_off": day_off or None, "id": leave_transaction_id})


def _next_leave_transaction_id(db: Session) -> int:
    row = db.execute(
        text("SELECT COALESCE(MAX(leave_transaction_id), 0) + 1 AS next_id FROM leave_transactions")
    ).fetchone()
    return int(row.next_id) if row else 1


# ─── Endpoints ──────────────────────────────────────────────────────


@router.get("/leave_request_list")
def leave_request_list(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Paginated list of leave requests for the selected branch."""
    try:
        branch_id = _require_branch_id(request)

        search = request.query_params.get("search")
        leave_type_id = request.query_params.get("leave_type_id")
        eb_no = request.query_params.get("eb_no")
        status_id = request.query_params.get("status_id")
        pay_period_id = request.query_params.get("pay_period_id")

        page = int(request.query_params.get("page", 1))
        page_size = int(request.query_params.get("page_size", 20))

        rows = db.execute(get_leave_request_list_query(_has_day_off(db), _has_periods(db)), {
            "branch_id": branch_id,
            "search": f"%{search}%" if search else None,
            "leave_type_id": int(leave_type_id) if leave_type_id else None,
            "eb_no": eb_no or None,
            "status_id": int(status_id) if status_id else None,
            "pay_period_id": int(pay_period_id) if pay_period_id else None,
        }).fetchall()

        all_data = [dict(r._mapping) for r in rows]
        # Leaves with at least one day inside the asked dates.
        from_date = request.query_params.get("from_date")
        to_date = request.query_params.get("to_date")
        if from_date:
            all_data = [r for r in all_data if str(r["leave_to_date"] or "")[:10] >= from_date]
        if to_date:
            all_data = [r for r in all_data if r["leave_from_date"] and str(r["leave_from_date"])[:10] <= to_date]
        all_data = filter_rows(
            all_data, request.query_params,
            contains=("worker_name",), exact={"day_off": ("day_off",)}, numbers=("non_working_days",),
        )
        total = len(all_data)
        start = (page - 1) * page_size
        paginated = all_data[start : start + page_size]

        return {"data": paginated, "total": total, "page": page, "page_size": page_size}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/leave_request_by_id/{leave_transaction_id}")
def leave_request_by_id(
    leave_transaction_id: int,
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Fetch a single leave request with header + approval flags."""
    try:
        row = db.execute(get_leave_request_by_id_query(), {
            "leave_transaction_id": leave_transaction_id,
        }).fetchone()

        if not row:
            raise HTTPException(status_code=404, detail="Leave request not found")

        header = dict(row._mapping)
        header["day_off"] = _get_day_off(db, leave_transaction_id)
        status = int(header.get("status") or 0)
        can_act = status in PENDING_STATUSES

        controlled = is_balance_controlled(db, header.get("leave_type_id"))

        return {
            "data": {
                "header": header,
                "lines": [],
                "leave_years": get_saved_allocation(db, leave_transaction_id) if controlled else [],
                "pay_period": get_saved_fortnight(db, leave_transaction_id) if controlled else None,
                "approve_button": can_act,
                "reject_button": can_act,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/leave_request_create")
def leave_request_create(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Create a leave under the selected branch. It is approved as it is saved, without a separate approval."""
    try:
        body = parse_json_body(request)

        branch_id = body.get("branch_id")
        eb_id = body.get("eb_id")
        leave_type_id = body.get("leave_type_id")
        leave_from_date = body.get("leave_from_date")
        leave_to_date = body.get("leave_to_date")
        non_working_days = int(body.get("non_working_days") or 0)
        leave_purpose = body.get("leave_purpose")

        if not branch_id:
            raise HTTPException(status_code=400, detail="branch_id is required")
        if not eb_id:
            raise HTTPException(status_code=400, detail="A valid employee (eb_id) is required")
        if not leave_type_id:
            raise HTTPException(status_code=400, detail="leave_type_id is required")
        if not leave_from_date or not leave_to_date:
            raise HTTPException(status_code=400, detail="From and To dates are required")
        if leave_from_date > leave_to_date:
            raise HTTPException(status_code=400, detail="From Date cannot be after To Date")

        # The employee must belong to the selected branch.
        belongs = db.execute(
            text("""SELECT 1 FROM hrms_ed_official_details
                    WHERE eb_id = :eb_id AND branch_id = :branch_id AND active = 1 LIMIT 1"""),
            {"eb_id": int(eb_id), "branch_id": int(branch_id)},
        ).fetchone()
        if not belongs:
            raise HTTPException(
                status_code=400,
                detail="Employee does not belong to the selected branch",
            )

        user_id = token_data.get("user_id") if token_data else None
        now = datetime.now()
        new_id = _next_leave_transaction_id(db)

        db.execute(text("""
            INSERT INTO leave_transactions
                (leave_transaction_id, branch_id, eb_id, leave_type_id,
                 leave_from_date, leave_to_date, non_working_days, leave_purpose,
                 remarks, status, updated_by, updated_date_time)
            VALUES
                (:leave_transaction_id, :branch_id, :eb_id, :leave_type_id,
                 :leave_from_date, :leave_to_date, :non_working_days, :leave_purpose,
                 :remarks, :status, :updated_by, :updated_date_time)
        """), {
            "leave_transaction_id": new_id,
            "branch_id": int(branch_id),
            "eb_id": int(eb_id),
            "leave_type_id": int(leave_type_id),
            "leave_from_date": leave_from_date,
            "leave_to_date": leave_to_date,
            "non_working_days": non_working_days,
            "leave_purpose": leave_purpose,
            "remarks": body.get("remarks"),
            "status": STATUS_APPROVED,
            "updated_by": user_id,
            "updated_date_time": now,
        })
        _save_day_off(db, new_id, body.get("day_off"))
        if is_balance_controlled(db, int(leave_type_id)):
            refuse_locked_fortnight(db, int(branch_id), body.get("pay_period_id"))
            take_balance(db, new_id, int(branch_id), int(eb_id), int(leave_type_id), leave_from_date, leave_to_date,
                         non_working_days, body.get("pay_period_id"),
                         continue_leave=body.get("continue_leave") is True)
            write_leave_days(db, new_id, int(branch_id), int(eb_id), date.fromisoformat(leave_from_date[:10]),
                             date.fromisoformat(leave_to_date[:10]), non_working_days, body.get("day_off"))
        db.commit()

        return {
            "message": "Leave request created successfully",
            "leave_transaction_id": new_id,
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/leave_request_edit/{leave_transaction_id}")
def leave_request_edit(
    leave_transaction_id: int,
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Update an existing (not yet approved/rejected/cancelled) leave request."""
    try:
        body = parse_json_body(request)

        existing = db.execute(
            text("""SELECT CAST(status AS UNSIGNED) AS status, branch_id, leave_type_id
                    FROM leave_transactions WHERE leave_transaction_id = :id"""),
            {"id": leave_transaction_id},
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Leave request not found")
        if int(existing.status or 0) in LOCKED_STATUSES:
            raise HTTPException(
                status_code=400,
                detail="An approved, rejected or cancelled leave request cannot be edited",
            )

        leave_from_date = body.get("leave_from_date")
        leave_to_date = body.get("leave_to_date")
        if leave_from_date and leave_to_date and leave_from_date > leave_to_date:
            raise HTTPException(status_code=400, detail="From Date cannot be after To Date")

        user_id = token_data.get("user_id") if token_data else None

        db.execute(text("""
            UPDATE leave_transactions
            SET eb_id = :eb_id,
                leave_type_id = :leave_type_id,
                leave_from_date = :leave_from_date,
                leave_to_date = :leave_to_date,
                non_working_days = :non_working_days,
                leave_purpose = :leave_purpose,
                updated_by = :updated_by,
                updated_date_time = :updated_date_time
            WHERE leave_transaction_id = :id
        """), {
            "id": leave_transaction_id,
            "eb_id": int(body.get("eb_id")),
            "leave_type_id": int(body.get("leave_type_id")),
            "leave_from_date": leave_from_date,
            "leave_to_date": leave_to_date,
            "non_working_days": int(body.get("non_working_days") or 0),
            "leave_purpose": body.get("leave_purpose"),
            "updated_by": user_id,
            "updated_date_time": datetime.now(),
        })
        _save_day_off(db, leave_transaction_id, body.get("day_off"))
        if is_balance_controlled(db, int(body.get("leave_type_id"))):
            refuse_locked_fortnight(db, existing.branch_id, body.get("pay_period_id"))
            take_balance(db, leave_transaction_id, existing.branch_id, int(body.get("eb_id")),
                         int(body.get("leave_type_id")), leave_from_date, leave_to_date,
                         int(body.get("non_working_days") or 0), body.get("pay_period_id"),
                         continue_leave=body.get("continue_leave") is True)
        elif is_balance_controlled(db, existing.leave_type_id):
            release_balance(db, leave_transaction_id)
        db.commit()

        return {
            "message": "Leave request updated successfully",
            "leave_transaction_id": leave_transaction_id,
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


def _set_status(
    db: Session,
    leave_transaction_id: int,
    new_status: int,
    user_id,
    action: str,
):
    existing = db.execute(
        text("""SELECT CAST(status AS UNSIGNED) AS status, branch_id, eb_id, leave_type_id,
                       leave_from_date, leave_to_date, COALESCE(non_working_days, 0) AS non_working_days
                FROM leave_transactions WHERE leave_transaction_id = :id"""),
        {"id": leave_transaction_id},
    ).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Leave request not found")
    if int(existing.status or 0) in LOCKED_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Leave request has already been {action}",
        )

    if new_status == STATUS_APPROVED and is_balance_controlled(db, existing.leave_type_id):
        span = (existing.leave_from_date, existing.leave_to_date, existing.non_working_days)
        period = get_saved_fortnight(db, leave_transaction_id)
        # the end of the leave was checked against its fortnight at entry, where it can be allowed to run on
        take_balance(db, leave_transaction_id, existing.branch_id, existing.eb_id, existing.leave_type_id, *span,
                     period and period["pay_period_id"], continue_leave=True)
        write_leave_days(db, leave_transaction_id, existing.branch_id, existing.eb_id, *span,
                         _get_day_off(db, leave_transaction_id))

    db.execute(text("""
        UPDATE leave_transactions
        SET status = :status, updated_by = :updated_by, updated_date_time = :updated_date_time
        WHERE leave_transaction_id = :id
    """), {
        "id": leave_transaction_id,
        "status": new_status,
        "updated_by": user_id,
        "updated_date_time": datetime.now(),
    })
    db.commit()


@router.put("/leave_request_approve/{leave_transaction_id}")
def leave_request_approve(
    leave_transaction_id: int,
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Approve a leave request."""
    try:
        user_id = token_data.get("user_id") if token_data else None
        _set_status(db, leave_transaction_id, STATUS_APPROVED, user_id, "processed")
        return {"message": "Leave request approved", "leave_transaction_id": leave_transaction_id}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/leave_request_reject/{leave_transaction_id}")
def leave_request_reject(
    leave_transaction_id: int,
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Reject a leave request."""
    try:
        user_id = token_data.get("user_id") if token_data else None
        _set_status(db, leave_transaction_id, STATUS_REJECTED, user_id, "processed")
        return {"message": "Leave request rejected", "leave_transaction_id": leave_transaction_id}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/worker_by_eb_no/{eb_no}")
def worker_by_eb_no(
    eb_no: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Validate an EB No against official details for the selected branch."""
    try:
        branch_id = _require_branch_id(request)
        row = db.execute(
            get_worker_by_eb_no_query(),
            {"emp_code": eb_no.strip(), "branch_id": branch_id},
        ).fetchone()
        if not row:
            raise HTTPException(
                status_code=404,
                detail="Employee not found for this EB No in the selected branch",
            )
        return {"data": dict(row._mapping)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/leave_ledger/{eb_no}")
def leave_ledger(
    eb_no: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """
    Leave balance summary for an employee in the selected branch.

    ledgers: leaves already taken this month / year per leave type.
    entitlements: balance per leave year of each balance-controlled paid leave type (see leaveBalance.py), with an
    empty `years` when the employee has none left. periods: the fortnights such a leave can be entered in. exclude_id leaves out the request being edited.
    department, last_working_date and holidays (one year back onwards) are of the employee.
    """
    try:
        branch_id = _require_branch_id(request)

        worker = db.execute(
            get_worker_by_eb_no_query(),
            {"emp_code": eb_no.strip(), "branch_id": branch_id},
        ).fetchone()
        if not worker:
            return {"data": {"ledgers": [], "entitlements": [], "periods": [], "department": "",
                             "last_working_date": None, "holidays": []}}

        rows = db.execute(get_leave_taken_query(), {
            "eb_id": int(worker.eb_id),
            "branch_id": branch_id,
        }).fetchall()

        ledgers = [
            {
                "leave_type_id": int(r._mapping["leave_type_id"]),
                "leave_type": r._mapping["leave_type"],
                "max_leaves_per_month": 0,
                "leaves_per_year": 0,
                "leaves_taken_this_month": int(r._mapping["leaves_taken_this_month"] or 0),
                "leaves_taken_this_year": int(r._mapping["leaves_taken_this_year"] or 0),
            }
            for r in rows
        ]

        exclude_id = request.query_params.get("exclude_id")
        controlled = db.execute(get_controlled_leave_types_query(), {"branch_id": branch_id}).fetchall()
        entitlements = [
            {
                "leave_type_id": int(t.leave_type_id),
                "years": [
                    {"leave_year": y["leave_year"], "balance": y["balance"]}
                    for y in get_year_balances(
                        db, int(worker.eb_id), int(t.leave_type_id), int(exclude_id) if exclude_id else None
                    )
                ],
            }
            for t in controlled
        ]

        info = db.execute(get_worker_leave_info_query(), {"eb_id": int(worker.eb_id)}).fetchone()
        holidays = db.execute(get_worker_holidays_query(), {"eb_id": int(worker.eb_id)}).fetchall()

        return {
            "data": {
                "ledgers": ledgers,
                "entitlements": entitlements,
                "periods": open_fortnights(db, branch_id) if controlled else [],
                "department": info.department if info else "",
                "last_working_date": info.last_working_date if info else None,
                "holidays": [h.holiday_date for h in holidays],
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/leave_employees")
def leave_employees(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Working employees of the selected branch, to choose the employee of a leave from."""
    try:
        rows = db.execute(text("""
            SELECT o.eb_id, o.emp_code AS eb_no,
                   CONCAT_WS(' ', NULLIF(TRIM(p.first_name), ''), NULLIF(TRIM(p.middle_name), ''),
                             NULLIF(TRIM(p.last_name), '')) AS worker_name
            FROM hrms_ed_official_details o
            JOIN hrms_ed_personal_details p ON p.eb_id = o.eb_id AND (p.active = 1 OR p.active IS NULL)
            WHERE o.active = 1 AND o.branch_id = :branch_id AND p.status_id = 35 AND o.emp_code <> ''
            ORDER BY o.emp_code
        """), {"branch_id": _require_branch_id(request)}).fetchall()
        return {"data": [dict(r._mapping) for r in rows]}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/leave_periods")
def leave_periods(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Open pay fortnights for the Period of the leave entry: today's with the two before and after it, newest first."""
    try:
        return {"data": open_fortnights(db, _require_branch_id(request), around=date.today())}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/leave_list_periods")
def leave_list_periods(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Pay fortnights to filter the leave list: from the first one to the second after today's, newest first."""
    try:
        branch_id = _require_branch_id(request)
        if not _has_periods(db):
            return {"data": []}
        return {"data": get_fortnights_around(db, branch_id, date.today(), from_start=True)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/leave_available_list")
def leave_available_list(
    request: Request,
    response: Response,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Paid leave still available to each working employee of the selected branch, per leave year."""
    try:
        branch_id = _require_branch_id(request)
        controlled = db.execute(get_controlled_leave_types_query(), {"branch_id": branch_id}).fetchall()
        return {"data": get_available_leave(db, branch_id) if controlled else []}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
