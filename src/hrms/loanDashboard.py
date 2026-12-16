"""
Loan Transactions section dashboard — one read-only summary call behind the portal's landing page
(/dashboardportal/loanTransactions). Mounted at /api/loanDashboard.

Over the last `months` months, for the selected branches:
- loans and advances given (payoloan, not cancelled; PFINT lines are interest, not money given)
- recovered through wages (paywages loan / advance columns) and by repayment entry (payloanadjust)
As of today:
- PF loan balance per employee, by the rule of the Loan / Advance Entry screen
  (loanTransactions.loan_balance), computed for everyone at once
- EMI stops of the latest bulk change, and the latest "stop for all"

The loan tables are keyed by the legacy CompCode / Location, so only branches in LEGACY_SCOPE have loans.
"""
import logging
from collections import defaultdict
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.config.db import get_tenant_db
from src.hrms.hrmsDashboard import _parse_branch_ids
from src.hrms.loanTransactions import LEGACY_SCOPE, PF_CUTOFF, _fy_start
from src.hrms.wagesDashboard import _scope_filter

logger = logging.getLogger(__name__)
router = APIRouter()

DEFAULT_MONTHS = 24
MAX_MONTHS = 60
RECENT_MONTHS = 6     # a borrower paid wages in these months still works here
TYPE_LABELS = {"PFLOAN": "PF loan", "NRLOAN": "NR loan", "ADVANCE": "Advance",
               "SPL ADVANCE": "Special advance", "SPECIAL LOAN": "Special loan"}


def _num(v) -> float:
    return round(float(v or 0), 2)


def _iso(v):
    return v.isoformat()[:10] if isinstance(v, (date, datetime)) else v


def _label(loan_type) -> str:
    t = str(loan_type or "").strip()
    return TYPE_LABELS.get(t.upper(), t or "No type")


def months_back(today: date, n: int) -> list[date]:
    """First day of the last n months, oldest first."""
    out, y, m = [], today.year, today.month
    for _ in range(n):
        out.append(date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def given_sql(scope: str):
    return text(f"""
        SELECT YEAR(LoanDate) AS y, MONTH(LoanDate) AS m, LoanType AS loan_type, COUNT(*) AS loans,
               SUM(IFNULL(LoanSanction, 0)) AS amount
        FROM payoloan
        WHERE {scope} AND LoanDate BETWEEN :f AND :today AND DocStatus <> 'CANCELLED' AND LoanType <> 'PFINT'
        GROUP BY YEAR(LoanDate), MONTH(LoanDate), LoanType
    """)


def wages_recovery_sql(scope: str):
    return text(f"""
        SELECT YEAR(EDate) AS y, MONTH(EDate) AS m,
               SUM(IFNULL(PFLoanCap, 0) + IFNULL(PFLoanInt, 0)) AS pf_loan,
               SUM(IFNULL(Advance, 0) + IFNULL(SplAdvance, 0) + IFNULL(STLAdv, 0)) AS advances
        FROM paywages
        WHERE {scope} AND EDate BETWEEN :f AND :t
        GROUP BY YEAR(EDate), MONTH(EDate)
    """)


def repayment_sql(scope: str):
    return text(f"""
        SELECT YEAR(ToDate) AS y, MONTH(ToDate) AS m,
               SUM(IFNULL(RepayCapital, 0) + IFNULL(RepayInterest, 0)) AS amount
        FROM payloanadjust
        WHERE {scope} AND ToDate BETWEEN :f AND :t
        GROUP BY YEAR(ToDate), MONTH(ToDate)
    """)


# ─── PF loan balance of every employee (set-based loan_balance) ───────────


def pf_loans_sql(scope: str):
    return text(f"""
        SELECT ECode AS ecode, MAX(EName) AS ename,
               MAX(CASE WHEN LoanType = 'PFLOAN' AND LoanDate BETWEEN :fy AND :d THEN LoanDate END) AS renewed,
               SUM(CASE WHEN LoanType = 'PFLOAN' AND EMIDate <= :d THEN LoanAmt ELSE 0 END) AS cap,
               SUM(CASE WHEN LoanType = 'PFINT' AND EMIDate <= :d THEN InterestAmt ELSE 0 END) AS intr
        FROM payoloan
        WHERE {scope} AND DocStatus = 'OPEN' AND LoanType IN ('PFLOAN', 'PFINT')
        GROUP BY ECode
    """)


def renewals_sql(scope: str):
    return text(f"""
        SELECT ECode AS ecode, LoanDate AS loan_date, SUM(IFNULL(LoanAmt, 0)) AS cap
        FROM payoloan
        WHERE {scope} AND DocStatus = 'OPEN' AND LoanType = 'PFLOAN' AND EMIDate <= :d
          AND LoanDate BETWEEN :fy AND :d
        GROUP BY ECode, LoanDate
    """)


def pf_paid_sql(scope: str):
    # A renewal date is always inside the financial year, so older deductions need no per-date split:
    # they come back as one row per employee, dated at the cut-over.
    return text(f"""
        SELECT ECode AS ecode, IF(EDate < :fy, :cut, EDate) AS edate, SUM(IFNULL(PFLoanCap, 0) + IFNULL(PFLoanInt, 0)) AS paid
        FROM paywages
        WHERE {scope} AND EDate > :cut AND EDate < :d
          AND (IFNULL(PFLoanCap, 0) <> 0 OR IFNULL(PFLoanInt, 0) <> 0)
        GROUP BY ECode, IF(EDate < :fy, :cut, EDate)
    """)


def pf_repaid_sql(scope: str):
    return text(f"""
        SELECT ECode AS ecode, SUM(IFNULL(RepayCapital, 0) + IFNULL(RepayInterest, 0)) AS repaid
        FROM payloanadjust
        WHERE {scope} AND ToDate <= :d AND LoanType IN ('PFLOAN', 'PFINT')
        GROUP BY ECode
    """)


def _day(v) -> date | None:
    return date.fromisoformat(str(v)[:10]) if v else None


def _ecode(v) -> str:
    return str(v or "").strip()


def pf_balances(loans: list[dict], renewals: list[dict], paid: list[dict], repaid: list[dict]) -> list[dict]:
    """loan_balance() for every employee. Renewed this financial year: the latest PF loan less wage
    deductions since it. Otherwise: capital + interest, less repayments and wage deductions since the cut-over."""
    renewed_cap = {(_ecode(r["ecode"]), _day(r["loan_date"])): float(r["cap"] or 0) for r in renewals}
    repaid_by = {_ecode(r["ecode"]): float(r["repaid"] or 0) for r in repaid}
    paid_by = defaultdict(list)
    for r in paid:
        paid_by[_ecode(r["ecode"])].append((_day(r["edate"]), float(r["paid"] or 0)))
    out = []
    for r in loans:
        code, renewed = _ecode(r["ecode"]), _day(r["renewed"])
        if renewed:
            bal = renewed_cap.get((code, renewed), 0.0) - sum(a for d, a in paid_by[code] if d >= renewed)
        else:
            bal = (float(r["cap"] or 0) + float(r["intr"] or 0) - repaid_by.get(code, 0.0)
                   - sum(a for _, a in paid_by[code]))
        out.append({"ecode": code, "ename": str(r["ename"] or "").strip(), "balance": round(bal, 2)})
    return out


def recently_paid_sql(scope: str):
    return text(f"SELECT DISTINCT ECode AS ecode FROM paywages WHERE {scope} AND EDate >= :since AND NetPayable > 0")


def latest_stop_sql(scope: str):
    """EMI stops entered for the latest period that has a bulk change."""
    return text(f"""
        SELECT PCode AS pcode, ToDate AS to_date, LoanType AS loan_type,
               COUNT(DISTINCT CASE WHEN CapitalStop = 'Y' OR InterestStop = 'Y' THEN ECode END) AS stopped
        FROM payloanchange
        WHERE {scope} AND ToDate = (SELECT MAX(ToDate) FROM payloanchange WHERE {scope})
        GROUP BY PCode, ToDate, LoanType
    """)


def stop_all_sql(scope: str):
    return text(f"""
        SELECT PCode AS pcode, EDate AS edate, Reason AS reason
        FROM payloanstopall WHERE {scope} ORDER BY EDate DESC LIMIT 1
    """)


def recent_sql(scope: str):
    return text(f"""
        SELECT DocEntry AS doc_entry, MAX(LoanDate) AS loan_date, LoanType AS loan_type, COUNT(*) AS employees,
               SUM(IFNULL(LoanSanction, 0)) AS amount, MIN(EName) AS first_name
        FROM payoloan
        WHERE {scope} AND LoanDate <= :today AND DocStatus <> 'CANCELLED' AND LoanType <> 'PFINT'
          AND LoanSanction > 0
        GROUP BY FrmName, DocEntry, LoanType
        ORDER BY loan_date DESC, doc_entry DESC
        LIMIT 8
    """)


def build_summary(db: Session, branch_ids: list[int], months: int, today: date | None = None) -> dict:
    today = today or date.today()
    scopes = [LEGACY_SCOPE[b] for b in branch_ids if b in LEGACY_SCOPE]
    if not scopes:
        return {"available": False,
                "message": "Loans are kept for the MILL branch only; select it to see this dashboard."}
    scope, sp = _scope_filter(sorted(set(scopes)))

    def rows(stmt, **params):
        return [dict(r._mapping) for r in db.execute(stmt, {**sp, **params})]

    window = months_back(today, months)
    next_month = date(today.year + today.month // 12, today.month % 12 + 1, 1)
    last_day = date.fromordinal(next_month.toordinal() - 1)     # wages of the running fortnight end later
    span = {"f": window[0], "t": last_day}
    given = rows(given_sql(scope), f=window[0], today=today)
    wages = {(int(r["y"]), int(r["m"])): r for r in rows(wages_recovery_sql(scope), **span)}
    repay = {(int(r["y"]), int(r["m"])): _num(r["amount"]) for r in rows(repayment_sql(scope), **span)}

    asof = {"d": today, "fy": _fy_start(today)}
    balances = pf_balances(rows(pf_loans_sql(scope), **asof), rows(renewals_sql(scope), **asof),
                           rows(pf_paid_sql(scope), **asof, cut=PF_CUTOFF), rows(pf_repaid_sql(scope), d=today))
    owing = sorted((b for b in balances if b["balance"] >= 1), key=lambda b: -b["balance"])
    recently_paid = {_ecode(r["ecode"]) for r in rows(recently_paid_sql(scope), since=months_back(today, RECENT_MONTHS)[0])}
    stops = rows(latest_stop_sql(scope))
    stop_all = rows(stop_all_sql(scope))
    recent = rows(recent_sql(scope), today=today)

    by_type: dict[str, dict] = {}
    by_month = defaultdict(float)
    for r in given:
        t = by_type.setdefault(_label(r["loan_type"]), {"label": _label(r["loan_type"]), "loans": 0, "amount": 0.0})
        t["loans"] += int(r["loans"])
        t["amount"] += float(r["amount"] or 0)
        by_month[(int(r["y"]), int(r["m"]))] += float(r["amount"] or 0)

    trend = []
    for d in window:
        k = (d.year, d.month)
        w = wages.get(k) or {}
        pf, adv, rep = _num(w.get("pf_loan")), _num(w.get("advances")), repay.get(k, 0.0)
        trend.append({"day": d.isoformat(), "given": _num(by_month.get(k)), "wages_pf": pf, "wages_advances": adv,
                      "repaid": rep, "recovered": round(pf + adv + rep, 2)})

    return {
        "available": True,
        "months": months,
        "as_of": today.isoformat(),
        "kpis": {
            "pf_outstanding": round(sum(b["balance"] for b in owing), 2),
            "pf_borrowers": len(owing),
            "recent_months": RECENT_MONTHS,
            "pf_borrowers_recent": sum(1 for b in owing if b["ecode"] in recently_paid),
            "pf_outstanding_recent": round(sum(b["balance"] for b in owing if b["ecode"] in recently_paid), 2),
            "given": round(sum(t["given"] for t in trend), 2),
            "loans": sum(t["loans"] for t in by_type.values()),
            "recovered_wages": round(sum(t["wages_pf"] + t["wages_advances"] for t in trend), 2),
            "recovered_repaid": round(sum(t["repaid"] for t in trend), 2),
        },
        "trend": trend,
        "by_type": sorted(({**t, "amount": round(t["amount"], 2)} for t in by_type.values()), key=lambda t: -t["amount"]),
        "top_balances": owing[:10],
        "stops": ({"pcode": _ecode(stops[0]["pcode"]), "to_date": _iso(stops[0]["to_date"]),
                   "types": [{"label": "PF interest" if _ecode(s["loan_type"]).upper() == "PFINT" else _label(s["loan_type"]),
                              "stopped": int(s["stopped"] or 0)} for s in stops]} if stops else None),
        "stop_all": ({"pcode": _ecode(stop_all[0]["pcode"]), "to_date": _iso(stop_all[0]["edate"]),
                      "reason": str(stop_all[0]["reason"] or "").strip()} if stop_all else None),
        "recent": [{"doc_entry": r["doc_entry"], "loan_date": _iso(r["loan_date"]), "label": _label(r["loan_type"]),
                    "employees": int(r["employees"]), "amount": _num(r["amount"]),
                    "first_name": str(r["first_name"] or "").strip()} for r in recent],
    }


@router.get("/summary")
def loan_dashboard_summary(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    try:
        branch_ids = _parse_branch_ids(request.query_params.get("branch_ids"))
        try:
            months = int(request.query_params.get("months") or DEFAULT_MONTHS)
        except ValueError:
            raise HTTPException(status_code=400, detail="months must be a number")
        return {"data": build_summary(db, branch_ids, max(2, min(months, MAX_MONTHS)))}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Loan dashboard summary failed")
        raise HTTPException(status_code=500, detail=str(e))
