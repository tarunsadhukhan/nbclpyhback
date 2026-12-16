"""
Productions section dashboard — one read-only summary call behind the portal's Productions landing
page (/dashboardportal/production). Mounted at /api/productionDashboard.

Production is entered per fortnight (prod_date is the 15th or the month end), so every figure is
per fortnight: a row dated in 1–15 belongs to the fortnight ending on the 15th, 16–end to the one
ending on the month end. For each stage (beaming, press, finishing, weaving, winding):
- the selected fortnight's entries, quantity, amount, hours (and lost hours on machine stages),
  hands (distinct workers) or machines, and the same for the fortnight before it
- a fortnight trend over the window
- quantity by shift, top qualities split by shift, top workers / machines

Stages are never added together: each one counts its own unit (winding kg, the rest the unit of
their quality). Only active rows (active = 1) count.
"""
import logging
from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import bindparam
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.config.db import get_tenant_db
from src.hrms.hrmsDashboard import _parse_branch_ids

logger = logging.getLogger(__name__)
router = APIRouter()

DEFAULT_PERIODS = 12
MAX_PERIODS = 24
TOP_N = 10

_QUALITY_JOIN = "LEFT JOIN tbl_nbcl_wages_quality_mst q ON q.quality_id = x.quality_id"
_QUALITY = "COALESCE(NULLIF(TRIM(q.quality_desc), ''), q.quality_code, 'NO QUALITY')"
_WORKER_JOIN = """
    LEFT JOIN hrms_ed_official_details o ON o.eb_id = x.eb_id AND o.active = 1
    LEFT JOIN hrms_ed_personal_details p ON p.eb_id = x.eb_id"""
_WORKER_NAME = "CONCAT_WS(' ', NULLIF(TRIM(p.first_name), ''), NULLIF(TRIM(p.last_name), ''))"

# Fixed stage order (the dashboard colours follow it). Column names are code, never user input.
STAGES = [
    {"key": "beaming", "label": "Beaming", "table": "beaming_production", "qty": "x.prod_qty",
     "hours": "x.wk_hrs", "lost": "x.lost_hrs", "by": "machines", "unit": None,
     "path": "beamproduction", "unit_id": "x.machine_id",
     "joins": _QUALITY_JOIN + " LEFT JOIN machine_mst mc ON mc.machine_id = x.machine_id",
     "quality": _QUALITY, "code": "mc.machine_name", "name": "NULL"},
    {"key": "press", "label": "Press", "table": "press_production", "qty": "x.prod_qty",
     "hours": "x.wk_hrs", "lost": "x.lost_hrs", "by": "machines", "unit": None,
     "path": "pressproduction", "unit_id": "x.machine_id",
     "joins": _QUALITY_JOIN + " LEFT JOIN machine_mst mc ON mc.machine_id = x.machine_id",
     "quality": _QUALITY, "code": "mc.machine_name", "name": "NULL"},
    {"key": "finishing", "label": "Finishing", "table": "finishing_production", "qty": "x.prod_qty",
     "hours": "x.wk_hrs", "lost": None, "by": "hands", "unit": None,
     "path": "finishingproduction", "unit_id": "x.eb_id",
     "joins": _QUALITY_JOIN + _WORKER_JOIN, "quality": _QUALITY, "code": "o.emp_code", "name": _WORKER_NAME},
    {"key": "weaving", "label": "Weaving", "table": "weaving_production", "qty": "x.prod_qty",
     "hours": "x.wk_hrs", "lost": None, "by": "hands", "unit": None,
     "path": "weavingproduction", "unit_id": "x.eb_id",
     "joins": _QUALITY_JOIN + _WORKER_JOIN, "quality": _QUALITY, "code": "o.emp_code", "name": _WORKER_NAME},
    {"key": "winding", "label": "Winding", "table": "winding_production", "qty": "x.prod_kg",
     "hours": "x.prod_hrs", "lost": None, "by": "hands", "unit": "kg",
     "path": "windingproduction", "unit_id": "x.eb_id",
     "joins": """
        LEFT JOIN winding_quality_mst q ON q.wdg_q_id = x.wdg_q_id
        LEFT JOIN winding_incentive_mst i ON i.winding_incentive_id = x.winding_incentive_id""" + _WORKER_JOIN,
     "quality": "COALESCE(NULLIF(TRIM(q.quality_desc), ''), i.quality_name, 'NO QUALITY')",
     "code": "o.emp_code", "name": _WORKER_NAME},
]

# Fortnight a prod_date belongs to, as its end date (the 15th or the month end).
_BUCKET = ("IF(DAY(x.prod_date) <= 15, DATE_SUB(x.prod_date, INTERVAL DAY(x.prod_date) - 15 DAY), "
           "LAST_DAY(x.prod_date))")


def _sql(s: str):
    return text(s).bindparams(bindparam("branch_ids", expanding=True))


def trend_sql(stage: dict):
    lost = f"SUM(IFNULL({stage['lost']}, 0))" if stage["lost"] else "0"
    return _sql(f"""
        SELECT {_BUCKET} AS fortnight, COUNT(*) AS entries,
               SUM(IFNULL({stage['qty']}, 0)) AS qty, SUM(IFNULL(x.amount, 0)) AS amount,
               SUM(IFNULL({stage['hours']}, 0)) AS hours, {lost} AS lost_hours,
               COUNT(DISTINCT {stage['unit_id']}) AS units
        FROM {stage['table']} x
        WHERE x.active = 1 AND x.branch_id IN :branch_ids AND x.prod_date BETWEEN :f AND :t
        GROUP BY {_BUCKET}
    """)


def detail_sql(stage: dict):
    return _sql(f"""
        SELECT IFNULL(NULLIF(TRIM(x.shift), ''), '-') AS shift, {stage['quality']} AS quality,
               {stage['unit_id']} AS unit_id, {stage['code']} AS code, {stage['name']} AS name,
               IFNULL({stage['qty']}, 0) AS qty, IFNULL(x.amount, 0) AS amount,
               IFNULL({stage['hours']}, 0) AS hours
        FROM {stage['table']} x
        {stage['joins']}
        WHERE x.active = 1 AND x.branch_id IN :branch_ids AND x.prod_date BETWEEN :f AND :t
    """)


# ─── fortnight arithmetic ─────────────────────────────────────────────────


def fortnight_end(d: date) -> date:
    return d.replace(day=15) if d.day <= 15 else d.replace(day=monthrange(d.year, d.month)[1])


def fortnight_start(end: date) -> date:
    return end.replace(day=1) if end.day == 15 else end.replace(day=16)


def previous_fortnight(end: date) -> date:
    return end.replace(day=1) - timedelta(days=1) if end.day == 15 else end.replace(day=15)


def fortnights_back(end: date, n: int) -> list[date]:
    """The n fortnight end dates up to and including `end`, oldest first."""
    out = [end]
    while len(out) < n:
        out.append(previous_fortnight(out[-1]))
    return out[::-1]


def _num(v) -> float:
    return round(float(v or 0), 2)


def _totals(r: dict | None) -> dict | None:
    if not r:
        return None
    return {"entries": int(r["entries"]), "qty": _num(r["qty"]), "amount": _num(r["amount"]),
            "hours": _num(r["hours"]), "lost_hours": _num(r["lost_hours"]), "units": int(r["units"])}


_EMPTY = {"entries": 0, "qty": 0.0, "amount": 0.0, "hours": 0.0, "lost_hours": 0.0, "units": 0}


def _detail(rows: list[dict]) -> dict:
    """Quantity by shift, top qualities split by shift, top workers / machines."""
    shifts: dict[str, dict] = {}
    qualities: dict[str, dict] = {}
    units: dict = {}
    for r in rows:
        qty, amount, hours = float(r["qty"] or 0), float(r["amount"] or 0), float(r["hours"] or 0)
        s = shifts.setdefault(r["shift"], {"shift": r["shift"], "qty": 0.0, "entries": 0})
        s["qty"] += qty
        s["entries"] += 1
        q = qualities.setdefault(r["quality"], {"quality": r["quality"], "qty": 0.0, "parts": defaultdict(float)})
        q["qty"] += qty
        q["parts"][r["shift"]] += qty
        if r["unit_id"] is not None:
            u = units.setdefault(r["unit_id"], {"code": r["code"], "name": (r["name"] or "").strip() or None,
                                                "qty": 0.0, "hours": 0.0, "amount": 0.0, "entries": 0})
            u["qty"] += qty
            u["hours"] += hours
            u["amount"] += amount
            u["entries"] += 1

    top_q = sorted(qualities.values(), key=lambda q: -q["qty"])[:TOP_N]
    top_u = sorted(units.values(), key=lambda u: -u["qty"])[:TOP_N]
    return {
        "shifts": [{**s, "qty": _num(s["qty"])} for s in sorted(shifts.values(), key=lambda s: s["shift"])],
        "qualities": [{"quality": q["quality"], "qty": _num(q["qty"]),
                       "parts": {k: _num(v) for k, v in sorted(q["parts"].items())}} for q in top_q],
        "quality_count": len(qualities),
        "top": [{**u, "qty": _num(u["qty"]), "hours": _num(u["hours"]), "amount": _num(u["amount"])}
                for u in top_u],
    }


def build_summary(db: Session, branch_ids: list[int], fortnight: date | None, periods: int,
                  today: date | None = None) -> dict:
    """Assemble the dashboard payload; `fortnight` None means the latest fortnight with entries."""
    current = fortnight_end(today or date.today())
    end = current if fortnight is None or fortnight >= fortnights_back(current, periods)[0] else fortnight
    # one extra fortnight so the oldest shown one still has a "previous" to compare with
    buckets = fortnights_back(end, periods + 1)
    window = {"branch_ids": branch_ids, "f": fortnight_start(buckets[0]), "t": end}

    trends: dict[str, dict[date, dict]] = {}
    for st in STAGES:
        rows = (dict(m._mapping) for m in db.execute(trend_sql(st), window))
        # the driver may hand the bucket back as date, datetime or string
        trends[st["key"]] = {date.fromisoformat(str(r["fortnight"])[:10]): r for r in rows}

    if fortnight is None:
        # latest fortnight where at least two stages have entries (a lone early entry for a fortnight
        # still being keyed in shouldn't become the default), else the latest with any entry
        with_data = defaultdict(int)
        for t in trends.values():
            for b in t:
                with_data[b] += 1
        busy = [b for b, n in with_data.items() if n >= 2] or list(with_data)
        fortnight = max(busy) if busy else current
    fortnight = fortnight_end(fortnight)

    shown = buckets[1:]
    prev = previous_fortnight(fortnight)
    detail_window = {"branch_ids": branch_ids, "f": fortnight_start(fortnight), "t": fortnight}

    stages = []
    for st in STAGES:
        t = trends[st["key"]]
        rows = [dict(m._mapping) for m in db.execute(detail_sql(st), detail_window)]
        stages.append({
            "key": st["key"], "label": st["label"], "unit": st["unit"], "by": st["by"],
            "has_lost_hours": bool(st["lost"]), "path": st["path"],
            "current": _totals(t.get(fortnight)) or dict(_EMPTY),
            "previous": _totals(t.get(prev)),
            "trend": [{"day": b.isoformat(), **(_totals(t.get(b)) or _EMPTY)} for b in shown],
            **_detail(rows),
        })

    with_entries = sorted({b for t in trends.values() for b in t if b in shown}, reverse=True)
    return {
        "fortnight": fortnight.isoformat(),
        "fortnight_start": fortnight_start(fortnight).isoformat(),
        "periods": periods,
        "fortnights": [b.isoformat() for b in with_entries],
        "stages": stages,
    }


@router.get("/summary")
def production_dashboard_summary(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    try:
        branch_ids = _parse_branch_ids(request.query_params.get("branch_ids"))

        raw = request.query_params.get("fortnight")
        try:
            fortnight = date.fromisoformat(raw) if raw else None
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid fortnight format, expected YYYY-MM-DD")

        try:
            periods = int(request.query_params.get("periods") or DEFAULT_PERIODS)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid periods format")
        periods = max(2, min(periods, MAX_PERIODS))

        return {"data": build_summary(db, branch_ids, fortnight, periods)}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Production dashboard summary failed")
        raise HTTPException(status_code=500, detail=str(e))
