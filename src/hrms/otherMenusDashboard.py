"""
Other Menus section dashboard — one read-only summary call behind the portal's landing page
(/dashboardportal/others). Mounted at /api/otherMenusDashboard.

Covers the section's four entry screens, per month of the pay period they are entered for:
- electric data (electric_details, active rows): employees, units and amount
- pay adjustments: hours (PayM_AdjHR), PF (PayM_AdjPF) and non-PF (PayM_AdjNPF)
For the selected month (default: the latest with any entry): totals, the adjustment documents and the
employees charged most for electricity; plus a monthly trend ending at the current month.
"""
import logging
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import bindparam
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.config.db import get_tenant_db
from src.hrms.hrmsDashboard import _parse_branch_ids
from src.hrms.loanDashboard import _iso, _num, months_back

logger = logging.getLogger(__name__)
router = APIRouter()

DEFAULT_MONTHS = 24
MAX_MONTHS = 60
_HOUR_AMT = "IFNULL(Adj_BSAmt, 0) + IFNULL(Adj_DAAmt, 0)"
ADJUSTMENTS = [("hour", "Hours", "PayM_AdjHR", _HOUR_AMT), ("pf", "PF", "PayM_AdjPF", "IFNULL(Adj_Amt, 0)"),
               ("npf", "Non-PF", "PayM_AdjNPF", "IFNULL(Adj_Amt, 0)")]


def _sql(s: str):
    return text(s).bindparams(bindparam("branch_ids", expanding=True))


ELECTRIC_TREND_SQL = """
    SELECT YEAR(tran_date) AS y, MONTH(tran_date) AS m, COUNT(DISTINCT eb_id) AS employees,
           SUM(IFNULL(no_of_units, 0)) AS units, SUM(IFNULL(amount, 0)) AS amount
    FROM electric_details
    WHERE active = 1 AND branch_id IN :branch_ids AND tran_date BETWEEN :f AND :t
    GROUP BY YEAR(tran_date), MONTH(tran_date)
"""

ADJUSTMENT_TREND_SQL = " UNION ALL ".join(f"""
    SELECT '{k}' AS kind, YEAR(FNEDate) AS y, MONTH(FNEDate) AS m, COUNT(*) AS entries,
           COUNT(DISTINCT eb_id) AS employees, SUM(IFNULL(Adj_HR, 0)) AS hours, SUM({amt}) AS amount
    FROM {tbl} WHERE branch_id IN :branch_ids AND FNEDate BETWEEN :f AND :t
    GROUP BY YEAR(FNEDate), MONTH(FNEDate)""" for k, _, tbl, amt in ADJUSTMENTS)

# One query per table: their text columns have different collations, so a UNION is refused.
ADJUSTMENT_DOCS_SQL = [f"""
    SELECT '{label}' AS kind, FNEDate AS fne_date, DeptCode AS dept_code, MAX(DeptName) AS dept_name,
           WShift AS shift, COUNT(*) AS entries, SUM(IFNULL(Adj_HR, 0)) AS hours, SUM({amt}) AS amount
    FROM {tbl} WHERE branch_id IN :branch_ids AND FNEDate BETWEEN :f AND :t
    GROUP BY FNEDate, DeptCode, WShift""" for _, label, tbl, amt in ADJUSTMENTS]

ELECTRIC_TOP_SQL = """
    SELECT e.eb_id, MAX(o.emp_code) AS emp_code,
           MAX(CONCAT_WS(' ', NULLIF(TRIM(p.first_name), ''), NULLIF(TRIM(p.last_name), ''))) AS name,
           MAX(e.units) AS units, MAX(e.amount) AS amount
    FROM (
        SELECT eb_id, SUM(IFNULL(no_of_units, 0)) AS units, SUM(IFNULL(amount, 0)) AS amount
        FROM electric_details
        WHERE active = 1 AND branch_id IN :branch_ids AND tran_date BETWEEN :f AND :t
        GROUP BY eb_id
    ) e
    LEFT JOIN hrms_ed_official_details o ON o.eb_id = e.eb_id AND o.active = 1
    LEFT JOIN hrms_ed_personal_details p ON p.eb_id = e.eb_id
    GROUP BY e.eb_id
    ORDER BY amount DESC
    LIMIT 10
"""


def month_end(d: date) -> date:
    first_next = date(d.year + d.month // 12, d.month % 12 + 1, 1)
    return date.fromordinal(first_next.toordinal() - 1)


def build_summary(db: Session, branch_ids: list[int], month: date | None, months: int,
                  today: date | None = None) -> dict:
    today = today or date.today()
    window = months_back(today, months)
    p = {"branch_ids": branch_ids, "f": window[0], "t": month_end(today)}

    def rows(sql, params):
        return [dict(r._mapping) for r in db.execute(_sql(sql), params)]

    electric = {(int(r["y"]), int(r["m"])): {"employees": int(r["employees"]), "units": _num(r["units"]),
                                              "amount": _num(r["amount"])} for r in rows(ELECTRIC_TREND_SQL, p)}
    adjust = {(r["kind"], int(r["y"]), int(r["m"])): {"entries": int(r["entries"]), "employees": int(r["employees"]),
                                                      "hours": _num(r["hours"]), "amount": _num(r["amount"])}
              for r in rows(ADJUSTMENT_TREND_SQL, p)}

    if month is None:
        used = [*electric, *((y, m) for _, y, m in adjust)]
        month = date(*max(used), 1) if used else window[-1]
    month = month.replace(day=1)
    if month < window[0] or month > window[-1]:
        raise HTTPException(status_code=400, detail="month is outside the selected window")
    k = (month.year, month.month)
    mp = {"branch_ids": branch_ids, "f": month, "t": month_end(month)}
    docs = sorted((r for q in ADJUSTMENT_DOCS_SQL for r in rows(q, mp)), key=lambda r: -abs(float(r["amount"] or 0)))
    top = rows(ELECTRIC_TOP_SQL, mp)

    no_el = {"employees": 0, "units": 0.0, "amount": 0.0}
    no_adj = {"entries": 0, "employees": 0, "hours": 0.0, "amount": 0.0}
    return {
        "month": month.isoformat(),
        "months": months,
        "latest_electric": date(*max(electric), 1).isoformat() if electric else None,
        "electric": electric.get(k, no_el),
        "adjustments": [{"key": key, "label": label, **adjust.get((key, *k), no_adj)} for key, label, _, _ in ADJUSTMENTS],
        "trend": [{"day": d.isoformat(), "electric": electric.get((d.year, d.month), no_el)["amount"],
                   # lines, not amounts: adjustments are signed, so a month's net amount can be negative
                   "adjustment_lines": sum(adjust.get((key, d.year, d.month), no_adj)["entries"] for key, *_ in ADJUSTMENTS)}
                  for d in window],
        "documents": [{"kind": r["kind"], "fne_date": _iso(r["fne_date"]), "dept_code": r["dept_code"],
                       "dept_name": (r["dept_name"] or "").strip(), "shift": r["shift"], "entries": int(r["entries"]),
                       "hours": _num(r["hours"]), "amount": _num(r["amount"])} for r in docs],
        "top_electric": [{"emp_code": r["emp_code"], "name": r["name"], "units": _num(r["units"]),
                          "amount": _num(r["amount"])} for r in top],
    }


@router.get("/summary")
def other_menus_dashboard_summary(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    try:
        branch_ids = _parse_branch_ids(request.query_params.get("branch_ids"))
        raw = request.query_params.get("month")
        try:
            month = date.fromisoformat(raw) if raw else None
            months = int(request.query_params.get("months") or DEFAULT_MONTHS)
        except ValueError:
            raise HTTPException(status_code=400, detail="month must be YYYY-MM-DD and months a number")
        return {"data": build_summary(db, branch_ids, month, max(2, min(months, MAX_MONTHS)))}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Other menus dashboard summary failed")
        raise HTTPException(status_code=500, detail=str(e))
