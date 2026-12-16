"""
Wages Menus section dashboard — one read-only summary call behind the portal's Wages Menus landing page
(/dashboardportal/wagesmenus). Mounted at /api/wagesDashboard.

Wages are paid per fortnight pay period (pay_period codes starting with P); the processed result is one
paywages row per employee and period (PCode + EDate = the period's TO_DATE), whether the wages process
wrote it (PCName = PROCESS_TAG) or it was migrated from Smart-Eye. Staff salary uses monthly S periods
and lands in the same table. For the selected P period (default: the latest one with wages rows):
- a checklist of the steps the Wages Menus run through: attendance, holidays, adjustments, wages
- employees paid, gross, deductions, net payable, against the period before
- earnings and deductions broken down, wages by department and by worker group
- gross / net per period over the window, and the latest staff salary months

paywages is keyed by the legacy CompCode / Location, so only branches in LEGACY_SCOPE have wages.
"""
import logging
from datetime import date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import bindparam
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.config.db import get_tenant_db
from src.hrms.hrmsDashboard import _parse_branch_ids
from src.hrms.loanTransactions import LEGACY_SCOPE
from src.hrms.wagesSalaryProcess import PROCESS_TAG

logger = logging.getLogger(__name__)
router = APIRouter()

DEFAULT_PERIODS = 12
MAX_PERIODS = 26
SALARY_MONTHS = 6

# Earnings and deductions shown by name; whatever the gross / total deduction holds beyond them is "Other".
EARNINGS = [
    ("basic", "Basic", "IFNULL(FBasic_Amt, 0) + IFNULL(VBasic_Amt, 0)"),
    ("da", "DA", "IFNULL(DA_Amt, 0)"),
    ("hra", "HRA", "IFNULL(HRA_Amt, 0)"),
    ("night", "Night shift", "IFNULL(NS_Amt, 0)"),
    ("holiday", "Holiday", "IFNULL(Holiday_Amt, 0)"),
    ("stl", "STL", "IFNULL(STL_Amt, 0)"),
    ("incentive", "Incentive & attendance", "IFNULL(Incentive_Amt, 0) + IFNULL(Atten_Amt, 0)"),
    ("misc", "Misc earnings", "IFNULL(MiscEarn, 0)"),
    ("adjust", "Adjustments", "IFNULL(PFEarnAdj, 0) + IFNULL(NPFEarnAdj, 0)"),
]
DEDUCTIONS = [
    ("pf", "PF", "IFNULL(PFEmployee, 0)"),
    ("esi", "ESI", "IFNULL(ESI_Amt, 0)"),
    ("ptax", "P-Tax", "IFNULL(PTax_Amt, 0)"),
    ("advance", "Advances", "IFNULL(Advance, 0) + IFNULL(SplAdvance, 0) + IFNULL(STLAdv, 0)"),
    ("pf_loan", "PF loan", "IFNULL(PFLoanCap, 0) + IFNULL(PFLoanInt, 0)"),
    ("electricity", "Electricity", "IFNULL(Electricity, 0)"),
    ("lwf", "LWF", "IFNULL(LWF_Amt, 0)"),
    ("hr", "HR deduction", "IFNULL(HRDeduction, 0)"),
]
ADJUSTMENT_TABLES = [("hour", "hour", "PayM_AdjHR"), ("pf", "PF", "PayM_AdjPF"), ("npf", "Non-PF", "PayM_AdjNPF")]


def _sql(s: str, *expanding: str):
    return text(s).bindparams(*(bindparam(n, expanding=True) for n in expanding))


def _num(v) -> float:
    return round(float(v or 0), 2)


def _d(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10]) if v else None


def _scope_filter(scopes: list[tuple[str, str]]) -> tuple[str, dict]:
    """paywages filter for the legacy CompCode / Location pairs of the selected branches."""
    parts, params = [], {}
    for i, (c, l) in enumerate(scopes):
        parts.append(f"(CompCode = :c{i} AND Location = :l{i})")
        params[f"c{i}"], params[f"l{i}"] = c, l
    return "(" + " OR ".join(parts) + ")", params


PERIODS_SQL = """
    SELECT pp.ID AS id, pp.code, pp.name, pp.FROM_DATE AS from_date, pp.TO_DATE AS to_date
    FROM pay_period pp
    WHERE pp.branch_id IN :branch_ids AND pp.FROM_DATE IS NOT NULL AND pp.TO_DATE IS NOT NULL
      AND (pp.code LIKE 'P%' OR pp.code LIKE 'S%') AND pp.FROM_DATE <= :today
    ORDER BY pp.TO_DATE DESC, pp.ID DESC
"""


def totals_sql(scope: str):
    earn = ", ".join(f"SUM({expr}) AS e_{k}" for k, _, expr in EARNINGS)
    ded = ", ".join(f"SUM({expr}) AS d_{k}" for k, _, expr in DEDUCTIONS)
    return _sql(f"""
        SELECT PCode AS code, EDate AS to_date, COUNT(*) AS employees,
               SUM(IFNULL(Wages_Gross, 0)) AS gross, SUM(IFNULL(TotalDeduction, 0)) AS deductions,
               SUM(IFNULL(NetPayable, 0)) AS net, SUM(IFNULL(Work_HR, 0)) AS work_hours,
               SUM(IFNULL(PCName, '') = :tag) AS processed_rows, {earn}, {ded}
        FROM paywages
        WHERE {scope} AND PCode IN :codes AND EDate >= :since
        GROUP BY PCode, EDate
    """, "codes")


def by_dept_sql(scope: str):
    # grouped first, then named: the department name lookup can't sit in the grouped select
    return _sql(f"""
        SELECT g.dept_code,
               (SELECT MAX(d.dept_desc) FROM dept_mst d
                 WHERE d.branch_id IN :branch_ids AND d.dept_code = g.dept_code COLLATE utf8mb4_0900_ai_ci) AS dept,
               g.employees, g.gross, g.net
        FROM (
            SELECT IFNULL(NULLIF(TRIM(DeptCode), ''), '-') AS dept_code, COUNT(*) AS employees,
                   SUM(IFNULL(Wages_Gross, 0)) AS gross, SUM(IFNULL(NetPayable, 0)) AS net
            FROM paywages
            WHERE {scope} AND PCode = :code AND EDate = :t
            GROUP BY IFNULL(NULLIF(TRIM(DeptCode), ''), '-')
        ) g
        ORDER BY g.gross DESC
    """, "branch_ids")


def by_group_sql(scope: str):
    return text(f"""
        SELECT IFNULL(NULLIF(TRIM(EGroup), ''), 'NO GROUP') AS grp, COUNT(*) AS employees,
               SUM(IFNULL(Wages_Gross, 0)) AS gross
        FROM paywages
        WHERE {scope} AND PCode = :code AND EDate = :t
        GROUP BY IFNULL(NULLIF(TRIM(EGroup), ''), 'NO GROUP')
        ORDER BY gross DESC
    """)


ATTENDANCE_SQL = """
    SELECT COUNT(*) AS att_rows, COUNT(DISTINCT da.eb_id) AS employees,
           SUM(CAST(da.status_id AS UNSIGNED) NOT IN (3, 4, 6)) AS not_approved
    FROM daily_attendance da
    WHERE da.branch_id IN :branch_ids AND da.is_active = 1
      AND da.attendance_date BETWEEN :f AND :t AND CAST(da.status_id AS UNSIGNED) NOT IN (4, 6)
"""

HOLIDAYS_SQL = """
    SELECT COUNT(DISTINCT h.holiday_id) AS holidays,
           COUNT(DISTINCT CASE WHEN t.holiday_id IS NOT NULL THEN h.holiday_id END) AS processed,
           COUNT(DISTINCT t.eb_id) AS employees
    FROM holiday_master h
    LEFT JOIN hrms_holiday_transactions t ON t.holiday_id = h.holiday_id AND t.branch_id = h.branch_id
    WHERE h.branch_id IN :branch_ids AND h.holiday_date BETWEEN :f AND :t
"""


def adjustments_sql():
    counts = ", ".join(
        f"(SELECT COUNT(*) FROM {tbl} WHERE branch_id IN :branch_ids AND FNEDate = :t) AS {k}"
        for k, _, tbl in ADJUSTMENT_TABLES)
    return _sql(f"SELECT {counts}", "branch_ids")


def _totals(r: dict | None) -> dict | None:
    if not r:
        return None
    return {"employees": int(r["employees"]), "gross": _num(r["gross"]), "deductions": _num(r["deductions"]),
            "net": _num(r["net"]), "work_hours": _num(r["work_hours"]), "processed_rows": int(r["processed_rows"] or 0)}


def _breakdown(r: dict | None, items, prefix: str, total_key: str) -> list[dict]:
    if not r:
        return []
    out = [{"key": k, "label": label, "amount": _num(r.get(f"{prefix}_{k}"))} for k, label, _ in items]
    other = _num(float(r[total_key] or 0) - sum(x["amount"] for x in out))
    if abs(other) >= 1:
        out.append({"key": "other", "label": "Other", "amount": other})
    return sorted((x for x in out if x["amount"]), key=lambda x: -x["amount"])


def _jsonable(rows) -> list[dict]:
    out = []
    for r in rows:
        out.append({k: (float(v) if isinstance(v, Decimal) else v.isoformat()[:10] if isinstance(v, (date, datetime))
                        else v.strip() if isinstance(v, str) else v) for k, v in dict(r._mapping).items()})
    return out


def default_period(window: list[dict], totals: dict, key) -> dict:
    """Latest period whose wages look complete: gross at least half the window's median gross. A
    fortnight still being processed (or a trial run for a few employees) would otherwise open the page."""
    grosses = sorted(float(totals[key(p)]["gross"] or 0) for p in window if key(p) in totals)
    grosses = [g for g in grosses if g > 0]
    if not grosses:
        return window[0]
    floor = grosses[len(grosses) // 2] / 2
    return next(p for p in window if key(p) in totals and float(totals[key(p)]["gross"] or 0) >= floor)


def build_summary(db: Session, branch_ids: list[int], period_id: int | None, periods: int,
                  today: date | None = None) -> dict:
    today = today or date.today()
    scopes = [LEGACY_SCOPE[b] for b in branch_ids if b in LEGACY_SCOPE]
    if not scopes:
        return {"available": False,
                "message": "Wages are kept for the MILL branch only; select it to see this dashboard."}
    scope, scope_params = _scope_filter(sorted(set(scopes)))
    base = {"branch_ids": branch_ids, "today": today}

    all_periods = [dict(r._mapping) for r in db.execute(_sql(PERIODS_SQL, "branch_ids"), base)]
    for p in all_periods:
        p["code"] = (p["code"] or "").strip()
        p["from_date"], p["to_date"] = _d(p["from_date"]), _d(p["to_date"])
    wage_periods = [p for p in all_periods if p["code"].upper().startswith("P")]
    salary_periods = [p for p in all_periods if p["code"].upper().startswith("S")][:SALARY_MONTHS]

    # trend window: newest first, ending at the chosen period (default: the latest period), plus one
    # extra period so the oldest shown one still has a "previous"; then the staff salary months
    end = 0
    if period_id is not None:
        end = next((i for i, p in enumerate(wage_periods) if p["id"] == period_id), -1)
        if end < 0:
            raise HTTPException(status_code=404, detail="Wages period not found for the selected branches")
    window = wage_periods[end: end + periods]
    fetched = [*wage_periods[end: end + periods + 1], *salary_periods]
    totals: dict[tuple[str, date], dict] = {}
    if fetched:
        params = {**scope_params, "codes": sorted({p["code"] for p in fetched}),
                  "since": min(p["to_date"] for p in fetched), "tag": PROCESS_TAG}
        for r in db.execute(totals_sql(scope), params):
            m = dict(r._mapping)
            totals[(str(m["code"]).strip(), _d(m["to_date"]))] = m
    key = lambda p: (p["code"], p["to_date"])  # noqa: E731

    if not window:
        return {"available": True, "period": None, "periods": [], "trend": [], "salary": [],
                "message": "No wages periods set up for this branch yet."}
    chosen = window[0] if period_id is not None else default_period(window, totals, key)

    i = wage_periods.index(chosen)
    previous = wage_periods[i + 1] if i + 1 < len(wage_periods) else None
    cur = totals.get(key(chosen))
    f, t = chosen["from_date"], chosen["to_date"]
    pp = {**base, "f": f, "t": t}
    att = dict(db.execute(_sql(ATTENDANCE_SQL, "branch_ids"), pp).fetchone()._mapping)
    hol = dict(db.execute(_sql(HOLIDAYS_SQL, "branch_ids"), pp).fetchone()._mapping)
    adj = dict(db.execute(adjustments_sql(), pp).fetchone()._mapping)
    detail = {**scope_params, "branch_ids": branch_ids, "code": chosen["code"], "t": t}
    by_dept = _jsonable(db.execute(by_dept_sql(scope), detail)) if cur else []
    by_group = _jsonable(db.execute(by_group_sql(scope), detail)) if cur else []

    current = _totals(cur)
    status = ("not_processed" if not current else
              "processed" if current["processed_rows"] == current["employees"] else
              "migrated" if current["processed_rows"] == 0 else "mixed")

    def period_info(p):
        return {"id": p["id"], "code": p["code"], "name": (p["name"] or "").strip(),
                "from_date": p["from_date"].isoformat(), "to_date": p["to_date"].isoformat()}

    return {
        "available": True,
        "period": {**period_info(chosen), "status": status},
        "periods": [period_info(p) for p in wage_periods[:MAX_PERIODS * 2]],
        "current": current,
        "previous": _totals(totals.get(key(previous))) if previous else None,
        "checklist": {
            "attendance": {"employees": int(att["employees"] or 0), "rows": int(att["att_rows"] or 0),
                           "not_approved": int(att["not_approved"] or 0)},
            "holidays": {"holidays": int(hol["holidays"] or 0), "processed": int(hol["processed"] or 0),
                         "employees": int(hol["employees"] or 0)},
            "adjustments": [{"key": k, "label": label, "lines": int(adj.get(k) or 0)} for k, label, _ in ADJUSTMENT_TABLES],
        },
        "earnings": _breakdown(cur, EARNINGS, "e", "gross"),
        "deductions": _breakdown(cur, DEDUCTIONS, "d", "deductions"),
        "by_dept": [{**r, "employees": int(r["employees"]), "gross": _num(r["gross"]), "net": _num(r["net"])}
                    for r in by_dept],
        "by_group": [{**r, "employees": int(r["employees"]), "gross": _num(r["gross"])} for r in by_group],
        "trend": [{"day": p["to_date"].isoformat(), "period_id": p["id"], "code": p["code"],
                   **(_totals(totals.get(key(p))) or {"employees": 0, "gross": 0.0, "deductions": 0.0, "net": 0.0,
                                                       "work_hours": 0.0, "processed_rows": 0})}
                  for p in reversed(window)],
        "salary": [{**period_info(p), **(_totals(totals.get(key(p))) or {"employees": 0, "gross": 0.0,
                                                                         "deductions": 0.0, "net": 0.0,
                                                                         "work_hours": 0.0, "processed_rows": 0})}
                   for p in salary_periods],
    }


@router.get("/summary")
def wages_dashboard_summary(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    try:
        branch_ids = _parse_branch_ids(request.query_params.get("branch_ids"))
        try:
            raw = request.query_params.get("period_id")
            period_id = int(raw) if raw else None
            periods = int(request.query_params.get("periods") or DEFAULT_PERIODS)
        except ValueError:
            raise HTTPException(status_code=400, detail="period_id and periods must be numbers")
        periods = max(2, min(periods, MAX_PERIODS))
        return {"data": build_summary(db, branch_ids, period_id, periods)}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Wages dashboard summary failed")
        raise HTTPException(status_code=500, detail=str(e))
