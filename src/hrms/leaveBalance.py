"""
Paid leave balance per leave year, as the legacy "STL Leave Entry" form keeps it.

leave_ledger_tran has the opening days of an employee per leave year and leave_ledger_allocation the days each
leave takes from them. Balance = opening - taken by every leave that is not rejected or cancelled (legacy
Func_GetSTLBalance); a pending request holds its days. A leave uses up the oldest year first and may run on into
the next one. It is entered in a pay fortnight and has to end by the end of it, unless it is entered as a continued
leave; it may start, and end, earlier.

Only a payable leave type with openings loaded is controlled; for any other type nothing here applies.
"""

from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy.sql import text


DAYS_OF_WEEK = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")  # as date.weekday()


def is_balance_controlled(db: Session, leave_type_id) -> bool:
    return db.execute(text("""
        SELECT 1 FROM hrms_leave_types_mst m
        JOIN leave_ledger_tran l ON l.leave_type_id = m.leave_type_id
        WHERE m.leave_type_id = :leave_type_id AND m.payable = 'Y' LIMIT 1
    """), {"leave_type_id": leave_type_id}).fetchone() is not None


def get_year_balances(db: Session, eb_id: int, leave_type_id: int, exclude_id=None, lock: bool = False) -> list[dict]:
    """Leave years with a balance, oldest first. exclude_id: the leave being edited, whose own days are free.

    lock serialises requests of the same employee, so two of them cannot take the same days.
    """
    ledgers = db.execute(text(f"""
        SELECT leave_ledger_id, YEAR(entitled_from_date) AS leave_year, no_of_leaves_entitled AS entitled
        FROM leave_ledger_tran
        WHERE eb_id = :eb_id AND leave_type_id = :leave_type_id
        ORDER BY entitled_from_date {"FOR UPDATE" if lock else ""}
    """), {"eb_id": eb_id, "leave_type_id": leave_type_id}).fetchall()
    if not ledgers:
        return []
    taken = {r.leave_ledger_id: int(r.taken) for r in db.execute(text(f"""
        SELECT a.leave_ledger_id, SUM(a.days_taken) AS taken
        FROM leave_ledger_allocation a
        JOIN leave_ledger_tran l ON l.leave_ledger_id = a.leave_ledger_id
        LEFT JOIN leave_transactions t ON t.leave_transaction_id = a.leave_transaction_id
        WHERE l.eb_id = :eb_id AND l.leave_type_id = :leave_type_id
          AND (a.leave_transaction_id IS NULL
               OR (CAST(t.status AS UNSIGNED) NOT IN (4, 6)
                   AND (:exclude_id IS NULL OR a.leave_transaction_id <> :exclude_id)))
        GROUP BY a.leave_ledger_id {"FOR SHARE OF a" if lock else ""}
    """), {"eb_id": eb_id, "leave_type_id": leave_type_id, "exclude_id": exclude_id}).fetchall()}
    rows = [{"leave_ledger_id": r.leave_ledger_id, "leave_year": int(r.leave_year),
             "balance": int(r.entitled or 0) - taken.get(r.leave_ledger_id, 0)} for r in ledgers]
    return [r for r in rows if r["balance"] != 0]


def allocate_days(balances: list[dict], days: int) -> list[dict]:
    """Split days over the leave years, oldest first; 400 when the balance is short."""
    available = sum(b["balance"] for b in balances if b["balance"] > 0)
    if days > available:
        detail = ", ".join(f"{b['leave_year']}: {b['balance']}" for b in balances)
        raise HTTPException(
            status_code=400,
            detail=f"Leave days ({days}) exceed the paid leave balance ({available})" + (f" - {detail}" if detail else ""),
        )
    split = []
    for b in balances:
        taken = min(days, max(b["balance"], 0))
        if taken:
            split.append({**b, "taken": taken})
            days -= taken
    return split


def get_fortnights(db: Session, branch_id: int) -> list[dict]:
    """The branch's latest pay fortnights (pay_period codes P...), newest first."""
    return [dict(r._mapping) for r in db.execute(text("""
        SELECT ID AS pay_period_id, name, FROM_DATE AS from_date, TO_DATE AS to_date
        FROM pay_period WHERE branch_id = :branch_id AND code LIKE 'P%' ORDER BY TO_DATE DESC LIMIT 36
    """), {"branch_id": branch_id}).fetchall()]


def get_fortnights_around(db: Session, branch_id: int, day: date, count: int = 2, from_start=False) -> list[dict]:
    """The branch's pay fortnight of `day` with the `count` fortnights before and after it, newest first.

    from_start: with all fortnights before it.
    """
    rows = [dict(r._mapping) for r in db.execute(text("""
        SELECT ID AS pay_period_id, name, FROM_DATE AS from_date, TO_DATE AS to_date
        FROM pay_period WHERE branch_id = :branch_id AND code LIKE 'P%' ORDER BY TO_DATE
    """), {"branch_id": branch_id}).fetchall()]
    current = next((i for i, p in enumerate(rows) if p["to_date"] >= day), len(rows))
    return rows[0 if from_start else max(current - count, 0):current + count + 1][::-1]


def check_fortnight(db: Session, branch_id: int, pay_period_id, to_date: date | None) -> None:
    """to_date None: the leave may run on after the fortnight."""
    if not pay_period_id:
        raise HTTPException(status_code=400, detail="Period is required for a paid leave")
    period = db.execute(text("""
        SELECT name, TO_DATE AS to_date FROM pay_period
        WHERE ID = :id AND branch_id = :branch_id AND code LIKE 'P%'
    """), {"id": pay_period_id, "branch_id": branch_id}).fetchone()
    if not period:
        raise HTTPException(status_code=400, detail="Period is not a pay fortnight of this branch")
    if to_date and to_date > period.to_date:
        raise HTTPException(
            status_code=400,
            detail=f"To Date cannot be after {period.to_date:%d/%m/%Y}, the end of period {period.name}",
        )


def release_balance(db: Session, leave_transaction_id: int) -> None:
    db.execute(text("DELETE FROM leave_ledger_allocation WHERE leave_transaction_id = :id"), {"id": leave_transaction_id})


def take_balance(db: Session, leave_transaction_id: int, branch_id: int, eb_id: int, leave_type_id: int,
                 from_date, to_date, non_working_days: int, pay_period_id, *, continue_leave: bool = False) -> None:
    """Validate a controlled leave and (re)write its days per leave year. The caller commits.

    continue_leave: the leave may end after its fortnight (legacy "Allow Continue Leave").
    """
    from_date, to_date = date.fromisoformat(str(from_date)[:10]), date.fromisoformat(str(to_date)[:10])
    days = (to_date - from_date).days + 1 - non_working_days
    if non_working_days < 0 or days <= 0:
        raise HTTPException(status_code=400, detail="No of Days Leave must be greater than 0")
    check_fortnight(db, branch_id, pay_period_id, None if continue_leave else to_date)

    balances = get_year_balances(db, eb_id, leave_type_id, exclude_id=leave_transaction_id, lock=True)
    split = allocate_days(balances, days)

    clash = db.execute(text("""
        SELECT leave_from_date, leave_to_date FROM leave_transactions
        WHERE eb_id = :eb_id AND leave_transaction_id <> :id AND CAST(status AS UNSIGNED) NOT IN (4, 6)
          AND leave_from_date <= :to_date AND leave_to_date >= :from_date LIMIT 1
    """), {"eb_id": eb_id, "id": leave_transaction_id, "from_date": from_date, "to_date": to_date}).fetchone()
    if clash:
        raise HTTPException(
            status_code=400,
            detail=f"Employee already has a leave from {clash.leave_from_date:%d/%m/%Y} to {clash.leave_to_date:%d/%m/%Y}",
        )

    release_balance(db, leave_transaction_id)
    for s in split:
        db.execute(text("""
            INSERT INTO leave_ledger_allocation (leave_ledger_id, leave_transaction_id, days_balance, days_taken, pay_period_id)
            VALUES (:ledger, :id, :balance, :taken, :period)
        """), {"ledger": s["leave_ledger_id"], "id": leave_transaction_id, "balance": s["balance"], "taken": s["taken"],
              "period": pay_period_id})


def leave_dates(from_date: date, to_date: date, holidays: set, non_working_days: int, day_off=None) -> list[date]:
    """Paid dates of a leave: the non working days come off its days off (SUN..SAT) and holidays, then its last days."""
    dates = [from_date + timedelta(i) for i in range((to_date - from_date).days + 1)]
    off = [d for d in dates if d in holidays or DAYS_OF_WEEK[d.weekday()] == day_off]
    drop = (off + [d for d in reversed(dates) if d not in off])[:non_working_days]
    return [d for d in dates if d not in drop]


def write_leave_days(db: Session, leave_transaction_id: int, branch_id: int, eb_id: int,
                     from_date: date, to_date: date, non_working_days: int, day_off=None) -> None:
    """Day rows of an approved paid leave, read by the attendance reports."""
    holidays = {r.holiday_date for r in db.execute(text("""
        SELECT h.holiday_date FROM hrms_holiday_transactions t
        JOIN holiday_master h ON h.holiday_id = t.holiday_id AND h.status = 3
        WHERE t.eb_id = :eb_id AND h.holiday_date BETWEEN :from_date AND :to_date
    """), {"eb_id": eb_id, "from_date": from_date, "to_date": to_date}).fetchall()}
    next_id = db.execute(text("SELECT COALESCE(MAX(lvd_tran_id), 0) + 1 AS next_id FROM leave_tran_details")).fetchone().next_id
    db.execute(text("""
        INSERT INTO leave_tran_details (lvd_tran_id, leave_date, ltran_id, company_id, is_active)
        VALUES (:lvd_tran_id, :leave_date, :ltran_id, :company_id, 1)
    """), [{"lvd_tran_id": next_id + i, "leave_date": d, "ltran_id": leave_transaction_id, "company_id": branch_id}
           for i, d in enumerate(leave_dates(from_date, to_date, holidays, non_working_days, day_off))])


def get_saved_allocation(db: Session, leave_transaction_id: int) -> list[dict]:
    """Days per leave year as they stood when the leave was saved."""
    return [dict(r._mapping) for r in db.execute(text("""
        SELECT YEAR(l.entitled_from_date) AS leave_year, a.days_balance AS balance, a.days_taken AS taken
        FROM leave_ledger_allocation a
        JOIN leave_ledger_tran l ON l.leave_ledger_id = a.leave_ledger_id
        WHERE a.leave_transaction_id = :id ORDER BY l.entitled_from_date
    """), {"id": leave_transaction_id}).fetchall()]


def get_saved_fortnight(db: Session, leave_transaction_id: int) -> dict | None:
    row = db.execute(text("""
        SELECT p.ID AS pay_period_id, p.name, p.FROM_DATE AS from_date, p.TO_DATE AS to_date
        FROM leave_ledger_allocation a JOIN pay_period p ON p.ID = a.pay_period_id
        WHERE a.leave_transaction_id = :id LIMIT 1
    """), {"id": leave_transaction_id}).fetchone()
    return dict(row._mapping) if row else None


def get_available_leave(db: Session, branch_id: int) -> list[dict]:
    """Working employees of the branch with paid leave left: balance per leave year and in total."""
    rows = db.execute(text("""
        SELECT l.eb_id, l.leave_type_id, o.emp_code AS eb_no, COALESCE(d.dept_desc, '') AS department,
               CONCAT_WS(' ', NULLIF(TRIM(p.first_name), ''), NULLIF(TRIM(p.middle_name), ''),
                         NULLIF(TRIM(p.last_name), '')) AS worker_name,
               m.leave_type_description AS leave_type, YEAR(l.entitled_from_date) AS leave_year,
               COALESCE(l.no_of_leaves_entitled, 0) - COALESCE(x.taken, 0) AS balance
        FROM leave_ledger_tran l
        JOIN hrms_leave_types_mst m ON m.leave_type_id = l.leave_type_id AND m.payable = 'Y' AND m.is_active = 1
        JOIN hrms_ed_official_details o ON o.eb_id = l.eb_id AND o.active = 1 AND o.branch_id = :branch_id
        JOIN hrms_ed_personal_details p ON p.eb_id = l.eb_id AND p.status_id = 35
        LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = o.sub_dept_id
        LEFT JOIN dept_mst d ON d.dept_id = sd.dept_id
        LEFT JOIN (
            SELECT a.leave_ledger_id, SUM(a.days_taken) AS taken
            FROM leave_ledger_allocation a
            LEFT JOIN leave_transactions t ON t.leave_transaction_id = a.leave_transaction_id
            WHERE a.leave_transaction_id IS NULL OR CAST(t.status AS UNSIGNED) NOT IN (4, 6)
            GROUP BY a.leave_ledger_id
        ) x ON x.leave_ledger_id = l.leave_ledger_id
        ORDER BY o.emp_code, l.leave_type_id, l.entitled_from_date
    """), {"branch_id": branch_id}).fetchall()
    out = {}
    for r in rows:
        balance = int(r.balance)
        if balance <= 0:  # a negative year gives nothing, as in allocate_days
            continue
        row = out.setdefault((r.eb_id, r.leave_type_id), {
            "id": f"{r.eb_id}-{r.leave_type_id}", "eb_no": r.eb_no, "worker_name": r.worker_name,
            "department": r.department, "leave_type": r.leave_type, "years": {}, "total": 0})
        row["years"][str(r.leave_year)] = balance
        row["total"] += balance
    return list(out.values())
