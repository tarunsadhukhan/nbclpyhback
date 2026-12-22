"""
Section dashboards for the three master sections of the portal sidebar, mounted at /api/mastersDashboard:

- GET /masters       -> /dashboardportal/masters      (company structure: departments, sub-departments,
                                                         machines, machine types)
- GET /hrms_masters  -> /dashboardportal/hrmsmasters  (employee master health and HRMS masters)
- GET /production_masters -> /dashboardportal/productionmasters (wages quality master: rates and use)

All are read-only and scoped to the selected branches (`branch_ids=87,88`). "Working" means an
employee with an attendance row (not rejected/cancelled) in the last WORKING_DAYS days: the employee
master keeps thousands of long-gone workers marked active, so it can't say who actually works.
"""
import logging
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import bindparam
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.config.db import get_tenant_db
from src.hrms.hrmsDashboard import _parse_branch_ids

logger = logging.getLogger(__name__)
router = APIRouter()

WORKING_DAYS = 30
TOP_TYPES = 6          # machine types shown by name; the rest fold into "Other"
JOINED_MONTHS = 12


def _sql(s: str):
    return text(s).bindparams(bindparam("branch_ids", expanding=True))


def _rows(db: Session, sql: str, params: dict) -> list[dict]:
    return [dict(r._mapping) for r in db.execute(_sql(sql), params)]


def _iso(v):
    return v.isoformat() if isinstance(v, (date, datetime)) else v


# Employees working in the window, as a derived table (eb_id, worked sub-department).
_WORKING = """
    SELECT da.eb_id, MAX(da.worked_department_id) AS sub_dept_id
    FROM daily_attendance da
    WHERE da.branch_id IN :branch_ids AND da.is_active = 1
      AND da.attendance_date BETWEEN :f AND :t
      AND CAST(da.status_id AS UNSIGNED) NOT IN (4, 6)
    GROUP BY da.eb_id
"""

# ─── Masters (company structure) ──────────────────────────────────────────

DEPARTMENTS_SQL = f"""
    SELECT dm.dept_id, dm.dept_code, dm.dept_desc,
           (SELECT COUNT(*) FROM sub_dept_mst s WHERE s.dept_id = dm.dept_id AND s.active = 1) AS sub_depts,
           (SELECT COUNT(*) FROM machine_mst m WHERE m.dept_id = dm.dept_id AND m.active = 1) AS machines,
           (SELECT COUNT(*) FROM designation_mst d WHERE d.dept_id = dm.dept_id AND d.active = 1) AS designations,
           (SELECT COUNT(*) FROM ({_WORKING}) w
              JOIN sub_dept_mst s ON s.sub_dept_id = w.sub_dept_id WHERE s.dept_id = dm.dept_id) AS working
    FROM dept_mst dm
    WHERE dm.branch_id IN :branch_ids
"""

MACHINES_BY_DEPT_TYPE_SQL = """
    SELECT dm.dept_desc AS dept, IFNULL(mt.machine_type_name, 'NO TYPE') AS machine_type,
           COUNT(*) AS machines, SUM(m.active = 1) AS active
    FROM machine_mst m
    JOIN dept_mst dm ON dm.dept_id = m.dept_id
    LEFT JOIN machine_type_mst mt ON mt.machine_type_id = m.machine_type_id
    WHERE dm.branch_id IN :branch_ids
    GROUP BY dm.dept_desc, IFNULL(mt.machine_type_name, 'NO TYPE')
"""

MACHINE_TYPE_TOTAL_SQL = "SELECT COUNT(*) FROM machine_type_mst WHERE active = 1 AND :branch_ids IS NOT NULL"

# Changes grouped per kind, department and day, so one bulk edit is one line.
RECENT_CHANGES_SQL = """
    SELECT x.kind, x.context, DATE(x.changed_at) AS changed_on, COUNT(*) AS changes,
           MIN(x.name) AS first_name, MAX(x.name) AS last_name
    FROM (
        SELECT 'Machine' AS kind, m.machine_name AS name, dm.dept_desc AS context, m.updated_date_time AS changed_at
        FROM machine_mst m JOIN dept_mst dm ON dm.dept_id = m.dept_id
        WHERE dm.branch_id IN :branch_ids
        UNION ALL
        SELECT 'Sub-department', s.sub_dept_desc, dm.dept_desc, s.updated_date_time
        FROM sub_dept_mst s JOIN dept_mst dm ON dm.dept_id = s.dept_id
        WHERE dm.branch_id IN :branch_ids
        UNION ALL
        SELECT 'Department', dm.dept_desc, dm.dept_code, dm.created_date
        FROM dept_mst dm WHERE dm.branch_id IN :branch_ids
        UNION ALL
        SELECT 'Designation', d.desig, dm.dept_desc, d.updated_date_time
        FROM designation_mst d LEFT JOIN dept_mst dm ON dm.dept_id = d.dept_id
        WHERE d.branch_id IN :branch_ids AND d.active = 1
    ) x
    WHERE x.changed_at IS NOT NULL
    GROUP BY x.kind, x.context, DATE(x.changed_at)
    ORDER BY changed_on DESC, changes DESC
    LIMIT 8
"""


def build_masters_summary(db: Session, branch_ids: list[int], today: date | None = None) -> dict:
    today = today or date.today()
    p = {"branch_ids": branch_ids, "f": today - timedelta(days=WORKING_DAYS - 1), "t": today}

    depts = _rows(db, DEPARTMENTS_SQL, p)
    by_type = _rows(db, MACHINES_BY_DEPT_TYPE_SQL, p)
    type_total = int(db.execute(_sql(MACHINE_TYPE_TOTAL_SQL), p).scalar() or 0)
    recent = _rows(db, RECENT_CHANGES_SQL, p)

    # machine types by active machines; the biggest TOP_TYPES keep their name
    type_totals: dict[str, int] = {}
    for r in by_type:
        type_totals[r["machine_type"]] = type_totals.get(r["machine_type"], 0) + int(r["active"] or 0)
    ranked = sorted((t for t, n in type_totals.items() if n), key=lambda t: (-type_totals[t], t))
    named = ranked[:TOP_TYPES]
    keys = named + (["Other"] if len(ranked) > TOP_TYPES else [])

    machine_rows: dict[str, dict] = {}
    for r in by_type:
        n = int(r["active"] or 0)
        if not n:
            continue
        key = r["machine_type"] if r["machine_type"] in named else "Other"
        row = machine_rows.setdefault(r["dept"], {"dept": r["dept"], "total": 0, "parts": {}})
        row["parts"][key] = row["parts"].get(key, 0) + n
        row["total"] += n

    machines_all = sum(int(r["machines"]) for r in by_type)
    machines_active = sum(int(r["active"] or 0) for r in by_type)
    departments = [
        {k: (int(v) if k in ("sub_depts", "machines", "designations", "working") else v) for k, v in d.items()}
        for d in depts
    ]
    departments.sort(key=lambda d: (-d["working"], -d["machines"], d["dept_desc"] or ""))

    return {
        "working_days": WORKING_DAYS,
        "kpis": {
            "departments": len(departments),
            "sub_departments": sum(d["sub_depts"] for d in departments),
            "machines": machines_active,
            "machines_inactive": machines_all - machines_active,
            "machine_types_used": len(ranked),
            "machine_types": type_total,
            "designations": sum(d["designations"] for d in departments),
            "empty_departments": sum(1 for d in departments if not d["sub_depts"]),
        },
        "departments": departments,
        "machine_types": [{"machine_type": t, "machines": type_totals[t]} for t in ranked],
        "machine_type_keys": keys,
        "machines_by_dept": sorted(machine_rows.values(), key=lambda r: -r["total"]),
        "recent_changes": [{**r, "changed_on": _iso(r["changed_on"]), "changes": int(r["changes"])} for r in recent],
    }


# ─── HRMS masters ─────────────────────────────────────────────────────────

EMPLOYEE_STATUS_SQL = """
    SELECT IFNULL(sm.status_name, 'NO STATUS') AS status, p.status_id, COUNT(DISTINCT o.eb_id) AS employees
    FROM hrms_ed_official_details o
    LEFT JOIN hrms_ed_personal_details p ON p.eb_id = o.eb_id
    LEFT JOIN status_mst sm ON sm.status_id = p.status_id
    WHERE o.active = 1 AND o.branch_id IN :branch_ids
    GROUP BY IFNULL(sm.status_name, 'NO STATUS'), p.status_id
"""

# Record completeness of the employees who actually work: one row of 0/1 flags per employee.
COMPLETENESS_SQL = f"""
    SELECT COUNT(*) AS working,
           SUM(IFNULL(o.designation_id, 0) > 0) AS designation,
           SUM(IFNULL(o.catagory_id, 0) > 0) AS category,
           SUM(EXISTS (SELECT 1 FROM hrms_ed_bank_details b WHERE b.eb_id = w.eb_id AND b.active = 1
                       AND NULLIF(TRIM(b.bank_acc_no), '') IS NOT NULL)) AS bank,
           SUM(EXISTS (SELECT 1 FROM hrms_ed_pf f WHERE f.eb_id = w.eb_id AND f.active = 1
                       AND COALESCE(NULLIF(TRIM(f.pf_no), ''), NULLIF(TRIM(f.pf_uan_no), '')) IS NOT NULL)) AS pf,
           SUM(EXISTS (SELECT 1 FROM hrms_ed_esi e WHERE e.eb_id = w.eb_id AND e.active = 1
                       AND NULLIF(TRIM(e.esi_no), '') IS NOT NULL)) AS esi,
           SUM(NULLIF(TRIM(p.aadhar_no), '') IS NOT NULL) AS aadhaar,
           SUM(NULLIF(TRIM(p.mobile_no), '') IS NOT NULL) AS mobile,
           SUM(EXISTS (SELECT 1 FROM worker_rate_mst r WHERE r.eb_id = w.eb_id AND r.is_active = 1)) AS worker_rate
    FROM ({_WORKING}) w
    LEFT JOIN hrms_ed_official_details o ON o.eb_id = w.eb_id AND o.active = 1
    LEFT JOIN hrms_ed_personal_details p ON p.eb_id = w.eb_id
"""

JOINED_STATUS = 35   # EMPLOYEE_LIFECYCLE_STATUS["JOINED"]

WORKING_BY_CATEGORY_SQL = f"""
    SELECT IFNULL(c.cata_desc, 'NO CATEGORY') AS category, COUNT(*) AS working
    FROM ({_WORKING}) w
    LEFT JOIN hrms_ed_official_details o ON o.eb_id = w.eb_id AND o.active = 1
    LEFT JOIN category_mst c ON c.cata_id = o.catagory_id
    GROUP BY IFNULL(c.cata_desc, 'NO CATEGORY')
    ORDER BY working DESC
"""

JOINED_BY_MONTH_SQL = """
    SELECT DATE_FORMAT(o.date_of_join, '%Y-%m-01') AS month, COUNT(*) AS joined
    FROM hrms_ed_official_details o
    WHERE o.active = 1 AND o.branch_id IN :branch_ids AND o.date_of_join BETWEEN :jf AND :t
    GROUP BY DATE_FORMAT(o.date_of_join, '%Y-%m-01')
"""

UPCOMING_HOLIDAYS_SQL = """
    SELECT h.holiday_date, h.holiday, b.branch_name
    FROM holiday_master h LEFT JOIN branch_mst b ON b.branch_id = h.branch_id
    WHERE h.branch_id IN :branch_ids AND h.holiday_date >= :t
    ORDER BY h.holiday_date
    LIMIT 8
"""

HOLIDAYS_THIS_YEAR_SQL = """
    SELECT COUNT(DISTINCT h.holiday_date) FROM holiday_master h
    WHERE h.branch_id IN :branch_ids AND YEAR(h.holiday_date) = YEAR(:t)
"""

# Record counts of every master in the section (path = page under /dashboardportal).
MASTER_COUNTS_SQL = """
    SELECT
      (SELECT COUNT(*) FROM designation_mst WHERE active = 1 AND branch_id IN :branch_ids) AS designations,
      (SELECT COUNT(*) FROM category_mst WHERE branch_id IN :branch_ids) AS categories,
      (SELECT COUNT(*) FROM contractor_mst WHERE branch_id IN :branch_ids) AS contractors,
      (SELECT COUNT(*) FROM hrms_leave_types_mst lt WHERE lt.is_active = 1 AND lt.company_id IN
          (SELECT bm.co_id FROM branch_mst bm WHERE bm.branch_id IN :branch_ids)) AS leave_types,
      (SELECT COUNT(*) FROM grade_table) AS grades,
      (SELECT COUNT(*) FROM misc_earn_mst WHERE active = 1 AND branch_id IN :branch_ids) AS misc_earnings,
      (SELECT COUNT(*) FROM atten_incentive_mst WHERE active = 1 AND branch_id IN :branch_ids) AS attendance_incentives,
      (SELECT COUNT(*) FROM winding_incentive_mst WHERE active = 1) AS winding_incentives,
      (SELECT COUNT(*) FROM worker_rate_mst r JOIN hrms_ed_official_details o ON o.eb_id = r.eb_id AND o.active = 1
          WHERE r.is_active = 1 AND o.branch_id IN :branch_ids) AS worker_rates
"""

MASTERS = [
    ("designations", "Designations", "masters/designationMaster"),
    ("categories", "Worker categories", "masters/categoryMaster"),
    ("contractors", "Contractors", "masters/contractorMaster"),
    ("leave_types", "Leave types", "hrmsmasters/LeaveMaster"),
    ("grades", "Grades", "hrmsmasters/GradeMaster"),
    ("worker_rates", "Worker rates", "hrmsmasters/workerRateMuster"),
    ("misc_earnings", "Misc earnings", "hrmsmasters/miscEarnMaster"),
    ("attendance_incentives", "Attendance incentives", "hrmsmasters/attenIncentiveMaster"),
    ("winding_incentives", "Winding incentives", "hrmsmasters/windingIncentiveMaster"),
]

COMPLETENESS_FIELDS = [
    ("designation", "Designation"), ("category", "Worker category"), ("worker_rate", "Worker rate"),
    ("bank", "Bank account"), ("pf", "PF / UAN no."), ("esi", "ESI no."),
    ("aadhaar", "Aadhaar no."), ("mobile", "Mobile no."),
]


def _months_back(today: date, n: int) -> list[date]:
    out, y, m = [], today.year, today.month
    for _ in range(n):
        out.append(date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def build_hrms_masters_summary(db: Session, branch_ids: list[int], today: date | None = None) -> dict:
    today = today or date.today()
    months = _months_back(today, JOINED_MONTHS)
    p = {"branch_ids": branch_ids, "f": today - timedelta(days=WORKING_DAYS - 1), "t": today, "jf": months[0]}

    statuses = _rows(db, EMPLOYEE_STATUS_SQL, p)
    complete = (_rows(db, COMPLETENESS_SQL, p) or [{}])[0]
    by_category = _rows(db, WORKING_BY_CATEGORY_SQL, p)
    joined = {str(r["month"])[:7]: int(r["joined"]) for r in _rows(db, JOINED_BY_MONTH_SQL, p)}
    holidays = _rows(db, UPCOMING_HOLIDAYS_SQL, p)
    holidays_year = int(db.execute(_sql(HOLIDAYS_THIS_YEAR_SQL), p).scalar() or 0)
    counts = (_rows(db, MASTER_COUNTS_SQL, p) or [{}])[0]

    working = int(complete.get("working") or 0)
    # on record = employees whose status is JOINED; the rest (retired, resigned...) still flagged
    # active in official details are a clean-up job, shown separately
    on_record = sum(int(r["employees"]) for r in statuses if r["status_id"] == JOINED_STATUS)
    flagged_active = sum(int(r["employees"]) for r in statuses if r["status_id"] != JOINED_STATUS)
    joined_trend = [{"day": m.isoformat(), "joined": joined.get(m.isoformat()[:7], 0)} for m in months]
    return {
        "working_days": WORKING_DAYS,
        "kpis": {
            "on_record": on_record,
            "working": working,
            "left_but_active": flagged_active,
            "joined_this_year": sum(v for k, v in joined.items() if k.startswith(str(today.year))),
            "joined_last_12m": sum(joined.values()),
            "holidays_this_year": holidays_year,
            "next_holiday": ({"date": _iso(holidays[0]["holiday_date"]), "name": holidays[0]["holiday"]}
                             if holidays else None),
        },
        "statuses": sorted(({"status": r["status"], "status_id": r["status_id"], "employees": int(r["employees"])}
                            for r in statuses), key=lambda r: -r["employees"]),
        "completeness": [
            {"key": k, "label": label, "filled": int(complete.get(k) or 0), "of": working}
            for k, label in COMPLETENESS_FIELDS
        ],
        "working_by_category": [{"category": r["category"], "working": int(r["working"])} for r in by_category],
        "joined_by_month": joined_trend,
        "upcoming_holidays": [{**r, "holiday_date": _iso(r["holiday_date"])} for r in holidays],
        "masters": [{"key": k, "label": label, "path": path, "count": int(counts.get(k) or 0)}
                    for k, label, path in MASTERS],
    }


# ─── Production masters (wages quality master) ─────────────────────────────
# The quality master is tenant-wide (no branch column); only its use in production is per branch.

USED_MONTHS = 6
QUALITIES_SQL = """
    SELECT q.quality_id, q.quality_code, q.quality_desc, q.quality_rate, q.conv_factor, q.status_id,
           q.dept_id, d.dept_desc AS dept
    FROM tbl_nbcl_wages_quality_mst q
    LEFT JOIN dept_mst d ON d.dept_id = q.dept_id
    WHERE IFNULL(q.active, 1) = 1
"""
QUALITY_TABLES = [("Beaming", "beaming_production"), ("Press", "press_production"),
                  ("Finishing", "finishing_production"), ("Weaving", "weaving_production")]
QUALITY_USE_SQL = " UNION ALL ".join(f"""
    SELECT '{stage}' AS stage, quality_id, COUNT(*) AS entries, MAX(prod_date) AS last_used
    FROM {tbl} WHERE active = 1 AND branch_id IN :branch_ids AND prod_date BETWEEN :f AND :t AND quality_id IS NOT NULL
    GROUP BY quality_id""" for stage, tbl in QUALITY_TABLES)


def build_production_masters_summary(db: Session, branch_ids: list[int], today: date | None = None) -> dict:
    today = today or date.today()
    p = {"branch_ids": branch_ids, "f": _months_back(today, USED_MONTHS)[0], "t": today}
    qualities = [dict(r._mapping) for r in db.execute(text(QUALITIES_SQL))]
    use: dict[int, dict] = {}
    for r in _rows(db, QUALITY_USE_SQL, p):
        u = use.setdefault(r["quality_id"], {"entries": 0, "last_used": "", "stages": []})
        u["entries"] += int(r["entries"])
        u["last_used"] = max(u["last_used"], str(r["last_used"])[:10])
        u["stages"].append(r["stage"])

    seen: dict[tuple, int] = {}
    depts: dict[str, dict] = {}
    for q in qualities:
        key = (q["dept_id"], (q["quality_code"] or "").strip().upper())
        seen[key] = seen.get(key, 0) + 1
        d = depts.setdefault(q["dept"] or "NO DEPARTMENT",
                             {"dept": q["dept"] or "NO DEPARTMENT", "qualities": 0, "used": 0, "no_desc": 0,
                              "min_rate": None, "max_rate": None})
        rate = float(q["quality_rate"] or 0)
        d["qualities"] += 1
        d["used"] += q["quality_id"] in use
        d["no_desc"] += not (q["quality_desc"] or "").strip()
        if rate > 0:
            d["min_rate"] = rate if d["min_rate"] is None else min(d["min_rate"], rate)
            d["max_rate"] = rate if d["max_rate"] is None else max(d["max_rate"], rate)

    most_used = sorted((q for q in qualities if q["quality_id"] in use), key=lambda q: -use[q["quality_id"]]["entries"])
    return {
        "used_months": USED_MONTHS,
        "kpis": {
            "qualities": len(qualities),
            "used": len(most_used),
            "not_approved": sum(1 for q in qualities if q["status_id"] != 3),
            "no_rate": sum(1 for q in qualities if not float(q["quality_rate"] or 0)),
            "no_desc": sum(d["no_desc"] for d in depts.values()),
            "no_dept": sum(1 for q in qualities if not q["dept"]),
            "duplicate_codes": sum(1 for n in seen.values() if n > 1),
        },
        "departments": sorted(depts.values(), key=lambda d: -d["qualities"]),
        "most_used": [{"code": q["quality_code"], "desc": (q["quality_desc"] or "").strip() or None, "dept": q["dept"],
                       "rate": float(q["quality_rate"] or 0), "stages": sorted(set(use[q["quality_id"]]["stages"])),
                       "entries": use[q["quality_id"]]["entries"], "last_used": use[q["quality_id"]]["last_used"]}
                      for q in most_used[:12]],
    }


# ─── Endpoints ────────────────────────────────────────────────────────────


@router.get("/masters")
def masters_dashboard(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    try:
        branch_ids = _parse_branch_ids(request.query_params.get("branch_ids"))
        return {"data": build_masters_summary(db, branch_ids)}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Masters dashboard failed")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/hrms_masters")
def hrms_masters_dashboard(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    try:
        branch_ids = _parse_branch_ids(request.query_params.get("branch_ids"))
        return {"data": build_hrms_masters_summary(db, branch_ids)}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("HRMS masters dashboard failed")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/production_masters")
def production_masters_dashboard(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    try:
        branch_ids = _parse_branch_ids(request.query_params.get("branch_ids"))
        return {"data": build_production_masters_summary(db, branch_ids)}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Production masters dashboard failed")
        raise HTTPException(status_code=500, detail=str(e))
