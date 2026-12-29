"""
Leave Cancellation and Leave Processing of paid (STL) leave: ports of the legacy forms FrmLeaveCancel_STL and
FrmSTLProcess.

PayOSTL holds the leaves processed for payment, with the fortnight each is paid in (PCode / FNEDate) next to the one
it was entered in (Base...); the wages process pays from it. BaseDocEntry is the legacy document number of a leave,
or its leave_transaction_id when it was entered here. Cancelling sets status 6, which gives the days back to the
balance (leaveBalance.py skips such leaves), and takes the leave out of PayOSTL.

A fortnight is locked when paywages holds rows for it that this system's wages process did not write, or a later
fortnight does.

Before this module the wages process paid a leave in its entry fortnight without a PayOSTL row. Such a leave counts as
already paid: it can only be processed for that same fortnight, and its wages are not run again until it is.
"""

from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import bindparam
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.leaveBalance import get_fortnights, get_fortnights_around
from src.hrms.loanTransactions import LEGACY_SCOPE
from src.hrms.wagesSalaryProcess import PROCESS_TAG, UCI, UNIT_CODE, _period, _scope
from src.hrms.winsomeAttendanceProcess import _date

router = APIRouter()

STATUS_CANCELLED = 6
LEAVE_TYPE = "STL LEAVE"
ROW_FIELDS = ("id", "doc_no", "eb_no", "worker_name", "department", "leave_from_date", "leave_to_date", "leave_days",
              "period_name", "fn_end_date", "processed_period", "wages_run", "already_paid")


def _periods(db: Session, branch_id: int, scope) -> dict[str, dict]:
    """The branch's fortnights by code, each with its wages state: LOCKED, RUN or None (no wages yet)."""
    wages = f"""SELECT 1 FROM paywages w WHERE w.CompCode = :c AND w.Location = :l AND w.UnitCode = :u
                AND w.EDate = p.TO_DATE AND w.PCode = p.code {UCI}"""
    rows = db.execute(text(f"""
        SELECT p.ID AS id, p.code, p.name, p.TO_DATE AS to_date,
               CASE WHEN EXISTS ({wages} AND IFNULL(w.PCName, '') <> :tag) THEN 'LOCKED'
                    WHEN EXISTS ({wages}) THEN 'RUN' END AS state
        FROM pay_period p WHERE p.branch_id = :b AND p.code LIKE 'P%'
    """), {"b": branch_id, "c": scope[0], "l": scope[1], "u": UNIT_CODE, "tag": PROCESS_TAG}).fetchall()
    locked_until = max((r.to_date for r in rows if r.state == "LOCKED"), default=None)
    return {r.code: {"id": r.id, "name": r.name,
                     "state": "LOCKED" if locked_until and r.to_date <= locked_until else r.state} for r in rows}


def _locked_ids(periods: dict) -> set[int]:
    return {p["id"] for p in periods.values() if p["state"] == "LOCKED"}


def open_fortnights(db: Session, branch_id: int, around: date | None = None) -> list[dict]:
    """The latest fortnights, or those around a day, without the locked ones; wages_run tells that wages were already run for it."""
    scope = LEGACY_SCOPE.get(branch_id)
    periods = _periods(db, branch_id, scope) if scope else {}
    locked, run = _locked_ids(periods), {p["id"] for p in periods.values() if p["state"] == "RUN"}
    rows = get_fortnights_around(db, branch_id, around) if around else get_fortnights(db, branch_id)
    return [{**p, "wages_run": p["pay_period_id"] in run} for p in rows
            if p["pay_period_id"] not in locked]


def refuse_locked_fortnight(db: Session, branch_id: int, pay_period_id) -> None:
    scope = LEGACY_SCOPE.get(branch_id)
    if scope and str(pay_period_id) in {str(i) for i in _locked_ids(_periods(db, branch_id, scope))}:
        raise HTTPException(status_code=400, detail="The period is locked. Select another one.")


def _leaves(db: Session, branch_id: int, scope, periods: dict, from_date=None, to_date=None, eb_no=None,
            fn_end_date=None) -> list[dict]:
    """Approved paid leaves that were entered in a fortnight, with the fortnights they are processed for."""
    rows = db.execute(text("""
        SELECT lt.leave_transaction_id AS id, a.doc_no, COALESCE(o.emp_code, '') AS eb_no,
               CONCAT_WS(' ', NULLIF(TRIM(e.first_name), ''), NULLIF(TRIM(e.middle_name), ''),
                         NULLIF(TRIM(e.last_name), '')) AS worker_name,
               COALESCE(d.dept_desc, '') AS department, lt.leave_from_date, lt.leave_to_date, a.leave_days,
               p.code AS entry_code, p.name AS period_name, p.TO_DATE AS fn_end_date, s.paid_codes,
               (SELECT COALESCE(SUM(w.stl_days), 0) FROM nbjcl_wages_data_collection w
                WHERE w.period_id = p.ID AND w.eb_id = lt.eb_id AND w.updt_from = 'STL')
               > (SELECT COALESCE(SUM(x.LeaveDays), 0) FROM PayOSTL x
                  WHERE x.CompCode = :c AND x.Location = :l AND x.FNEDate = p.TO_DATE
                    AND x.ECode = o.emp_code COLLATE utf8mb4_unicode_ci) AS overpaid
        FROM leave_transactions lt
        JOIN hrms_leave_types_mst m ON m.leave_type_id = lt.leave_type_id AND m.payable = 'Y'
        JOIN (
            SELECT leave_transaction_id, COALESCE(MAX(legacy_doc_entry), leave_transaction_id) AS doc_no,
                   SUM(days_taken) AS leave_days, MAX(pay_period_id) AS pay_period_id
            FROM leave_ledger_allocation WHERE leave_transaction_id IS NOT NULL GROUP BY leave_transaction_id
        ) a ON a.leave_transaction_id = lt.leave_transaction_id
        JOIN pay_period p ON p.ID = a.pay_period_id
        LEFT JOIN (
            SELECT BaseDocEntry, GROUP_CONCAT(DISTINCT PCode ORDER BY FNEDate) AS paid_codes
            FROM PayOSTL WHERE CompCode = :c AND Location = :l GROUP BY BaseDocEntry
        ) s ON s.BaseDocEntry = a.doc_no
        LEFT JOIN hrms_ed_official_details o ON o.eb_id = lt.eb_id AND o.active = 1
        LEFT JOIN hrms_ed_personal_details e ON e.eb_id = lt.eb_id
        LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = o.sub_dept_id
        LEFT JOIN dept_mst d ON d.dept_id = sd.dept_id
        WHERE lt.branch_id = :branch_id AND lt.status = '3'
          AND (:from_date IS NULL OR lt.leave_from_date >= :from_date)
          AND (:to_date IS NULL OR lt.leave_to_date <= :to_date)
          AND (:eb_no IS NULL OR o.emp_code = :eb_no)
          AND (:fn_end_date IS NULL OR p.TO_DATE = :fn_end_date)
    """), {"branch_id": branch_id, "c": scope[0], "l": scope[1], "from_date": from_date, "to_date": to_date,
           "eb_no": eb_no, "fn_end_date": fn_end_date}).fetchall()
    out = []
    for r in rows:
        paid = r.paid_codes.split(",") if r.paid_codes else []
        already_paid = not paid and bool(r.overpaid)
        out.append({**dict(r._mapping), "doc_no": int(r.doc_no), "leave_days": int(r.leave_days), "paid_codes": paid,
                    "processed_period": ", ".join(periods.get(c, {}).get("name") or c for c in paid) or None,
                    "already_paid": already_paid,
                    "wages_run": already_paid or any(periods.get(c, {}).get("state") == "RUN" for c in paid)})
    return out


def _to_cancel(db: Session, branch_id: int, scope, periods: dict, **filters) -> list[dict]:
    locked = {c for c, p in periods.items() if p["state"] == "LOCKED"}
    rows = [r for r in _leaves(db, branch_id, scope, periods, **filters)
            if not locked & {r["entry_code"], *r["paid_codes"]}]
    return sorted(rows, key=lambda r: (r["leave_from_date"], r["department"], r["eb_no"]))


def _to_process(db: Session, branch_id: int, scope, periods: dict, **filters) -> list[dict]:
    rows = [r for r in _leaves(db, branch_id, scope, periods, **filters) if not r["paid_codes"]]
    return sorted(rows, key=lambda r: (r["fn_end_date"], r["doc_no"]))


def _public(rows: list[dict]) -> list[dict]:
    return [{k: r[k] for k in ROW_FIELDS} for r in rows]


def _filter_date(request: Request, name: str):
    v = request.query_params.get(name)
    return _date(v, name) if v else None


def _ids(body: dict) -> list[int]:
    ids = body.get("leave_transaction_ids")
    if not isinstance(ids, list) or not ids or any(type(i) is not int for i in ids):
        raise HTTPException(status_code=400, detail="Select at least one leave")
    return list(dict.fromkeys(ids))


def _lock(db: Session) -> int:
    """Last DocEntry of PayOSTL. Locks the table's rows, so processing and cancelling run one after the other.
    Must stay the first read of the transaction."""
    return int(db.execute(text("SELECT IFNULL(MAX(DocEntry), 0) FROM PayOSTL FOR UPDATE")).scalar())


def _pick(rows: list[dict], ids: list[int]) -> list[dict]:
    by_id = {r["id"]: r for r in rows}
    if any(i not in by_id for i in ids):
        raise HTTPException(status_code=409, detail="Some of the selected leaves have changed since the list was "
                                                    "loaded. Refresh the list and try again.")
    return [by_id[i] for i in ids]


def _cancel(db: Session, branch_id: int, scope, ids: list[int], user_id) -> None:
    _lock(db)
    rows = _pick(_to_cancel(db, branch_id, scope, _periods(db, branch_id, scope)), ids)
    in_ids, in_docs = bindparam("ids", expanding=True), bindparam("docs", expanding=True)
    db.execute(text("""
        UPDATE leave_transactions SET status = :status, updated_by = :user, updated_date_time = :now
        WHERE leave_transaction_id IN :ids AND branch_id = :b
    """).bindparams(in_ids), {"status": STATUS_CANCELLED, "user": user_id, "now": datetime.now(), "ids": ids,
                              "b": branch_id})
    db.execute(text("UPDATE leave_tran_details SET is_active = 0 WHERE ltran_id IN :ids").bindparams(in_ids),
               {"ids": ids})
    db.execute(text("DELETE FROM PayOSTL WHERE CompCode = :c AND Location = :l AND BaseDocEntry IN :docs")
               .bindparams(in_docs), {"c": scope[0], "l": scope[1], "docs": [r["doc_no"] for r in rows]})


def _process(db: Session, branch_id: int, scope, ids: list[int], pay_period_id: int) -> None:
    last = _lock(db)
    period = _period(db, pay_period_id, branch_id)
    periods = _periods(db, branch_id, scope)
    if periods[period["code"]]["state"] == "LOCKED":
        raise HTTPException(status_code=409, detail=f"Fortnight {period['name']} is locked. Select another one.")
    rows = _pick(_to_process(db, branch_id, scope, periods), ids)
    other = next((r for r in rows if r["already_paid"] and r["entry_code"] != period["code"]), None)
    if other:
        raise HTTPException(status_code=400, detail=f"Leave {other['doc_no']} was already paid in the "
                                                    f"{other['period_name']} wages. Process it for that fortnight only.")
    early = next((r for r in rows if r["fn_end_date"] > period["to_date"]), None)
    if early:
        raise HTTPException(status_code=400, detail=f"Leave {early['doc_no']} was entered in {early['period_name']} and "
                                                    f"cannot be paid in the earlier fortnight {period['name']}")
    db.execute(text("""
        INSERT INTO PayOSTL (CompCode, Location, UnitCode, DocEntry, PCode, FNEDate, BaseDocEntry, BasePCode,
                             BaseFNEDate, ECode, LeaveType, LeaveDays, STLHrs)
        VALUES (:c, :l, :u, :doc, :pcode, :fne, :base_doc, :base_pcode, :base_fne, :ecode, :type, :days, :hrs)
    """), [{"c": scope[0], "l": scope[1], "u": UNIT_CODE, "doc": last + i, "pcode": period["code"],
            "fne": period["to_date"], "base_doc": r["doc_no"], "base_pcode": r["entry_code"],
            "base_fne": r["fn_end_date"], "ecode": r["eb_no"], "type": LEAVE_TYPE, "days": r["leave_days"],
            "hrs": r["leave_days"] * 8} for i, r in enumerate(rows, 1)])


def refuse_unprocessed_paid_leaves(db: Session, branch_id: int, period: dict) -> None:
    """Running a fortnight's wages again would drop the leaves it paid before that are not in PayOSTL."""
    scope = _scope(branch_id)
    rows = _to_process(db, branch_id, scope, _periods(db, branch_id, scope), fn_end_date=period["to_date"])
    rows = [r for r in rows if r["already_paid"]]
    if rows:
        raise HTTPException(status_code=409, detail=f"{len(rows)} leave(s) ({sum(r['leave_days'] for r in rows)} days) paid "
                                                    f"in {period['name']} are not processed and would lose their pay. "
                                                    "Process them for this fortnight in Leave Request > Leave Process, "
                                                    "or cancel them, then run the wages again.")


def _write(db: Session, fn, *args) -> None:
    try:
        fn(db, *args)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/leave_cancel_list")
def leave_cancel_list(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Approved paid leaves that can still be cancelled."""
    q = request.query_params
    scope, branch_id = _scope(q.get("branch_id")), int(q.get("branch_id"))
    filters = {"from_date": _filter_date(request, "from_date"), "to_date": _filter_date(request, "to_date"),
               "eb_no": (q.get("eb_no") or "").strip() or None}
    try:
        return {"data": _public(_to_cancel(db, branch_id, scope, _periods(db, branch_id, scope), **filters))}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/leave_cancel")
def leave_cancel(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Cancel approved paid leaves. Body: {branch_id, leave_transaction_ids}."""
    body = parse_json_body(request)
    scope, ids = _scope(body.get("branch_id")), _ids(body)
    _write(db, _cancel, int(body["branch_id"]), scope, ids, (token_data or {}).get("user_id"))
    return {"message": f"{len(ids)} leave(s) cancelled", "count": len(ids)}


@router.get("/leave_process_list")
def leave_process_list(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Approved paid leaves not yet processed for payment, and the fortnights they can be paid in."""
    q = request.query_params
    scope, branch_id = _scope(q.get("branch_id")), int(q.get("branch_id"))
    filters = {k: _filter_date(request, k) for k in ("from_date", "to_date", "fn_end_date")}
    try:
        periods = _periods(db, branch_id, scope)
        return {"data": _public(_to_process(db, branch_id, scope, periods, **filters)),
                "periods": open_fortnights(db, branch_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/leave_process")
def leave_process(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Process leaves for payment in a fortnight. Body: {branch_id, pay_period_id, leave_transaction_ids}."""
    body = parse_json_body(request)
    scope, ids = _scope(body.get("branch_id")), _ids(body)
    try:
        pay_period_id = int(body.get("pay_period_id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Select the fortnight to pay the leaves in")
    _write(db, _process, int(body["branch_id"]), scope, ids, pay_period_id)
    return {"message": f"{len(ids)} leave(s) processed", "count": len(ids)}
