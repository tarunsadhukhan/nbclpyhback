"""NBJCL Query Manager > Wages, part A (combined in cat_wages.py). See core.py for the conventions.

The PF / ESIC / STL statements add up a worker's days from several sources. Each source is read on its own and
joined in Python by the legacy ECode, which keeps the collations apart (paywages is utf8mb4_unicode_ci, PayOEMP and
the hrms tables utf8mb4_0900_ai_ci) and lets attendance be read one fortnight at a time:

    legacy                      here
    PayWages                    paywages, scoped to the branch's CompCode / Location
    PayWHoliday (COUNT)         hrms_holiday_transactions x holiday_master (what the web wages process pays)
    PayJOLeave (LeaveDays)      the nbjcl PayJOLeave copy + the leave_transactions it lacks (one leave_tran_details
                                row per leave day)
    PaySTL_Temp                 not in nbjcl (legacy rows end 30/04/2022): counted as 0
    ATTEN / AttendanceReport    vw_qm_atten / vw_qm_attendance_report, one fortnight per statement
    PayM_AdjHR, PayWagesOT      PayM_AdjHR, paywagesot (keyed by eb_id here)
    PayMAtten, PayOSTL,         the nbjcl copies of the same name
    PayJOLeave (doc header)
    PayJLeaveOP / PayJLeave1    leave_ledger_tran / leave_ledger_allocation
    PayJLeave2                  not in nbjcl; its last fit-certificate line always ends on the document's ToDate

ECode <-> eb_id: hrms_ed_official_details (branch 87, active).
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import bindparam
from sqlalchemy.sql import text

from src.hrms.nbjclqm.core import Param, Query

NO_DATE = date(1900, 1, 1)  # T-SQL IsNULL(<date>, '') gives 1900-01-01
D0 = Decimal(0)


# ---------- helpers ----------

def _d(v) -> Decimal:
    if v is None:
        return D0
    return v if isinstance(v, Decimal) else Decimal(str(v))


def _round(v, n: int = 0) -> Decimal:
    """T-SQL ROUND: half away from zero."""
    return _d(v).quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP)


def _rows(db, sql: str, values: dict, expanding: tuple[str, ...] = ()) -> list:
    t = text(sql)
    if expanding:
        t = t.bindparams(*[bindparam(n, expanding=True) for n in expanding])
    return db.execute(t, values).fetchall()


def _fortnights(f: date, t: date):
    """[f, t] cut at every 15th and month end: no attendance statement reads more than one fortnight."""
    a = f
    while a <= t:
        end = a.replace(day=15) if a.day <= 15 else a.replace(day=calendar.monthrange(a.year, a.month)[1])
        b = min(end, t)
        yield a, b
        a = b + timedelta(days=1)


def _wday(values: dict, key: str = "WDay") -> Decimal:
    try:
        return _d(str(values.get(key) or "0").strip() or "0")
    except Exception:
        return D0


def _emp_by_eb(db) -> dict:
    return {r[0]: r[1] for r in _rows(db, "SELECT eb_id, emp_code FROM hrms_ed_official_details "
                                          "WHERE branch_id = 87 AND active = 1 AND emp_code IS NOT NULL", {})}


def _holidays(db, f: date, t: date) -> dict:
    """PayWHoliday COUNT(*) per worker."""
    return {r[0]: _d(r[1]) for r in _rows(db, """
        SELECT o.emp_code, COUNT(*)
        FROM hrms_holiday_transactions x
        JOIN holiday_master h ON h.holiday_id = x.holiday_id
        JOIN hrms_ed_official_details o ON o.eb_id = x.eb_id AND o.branch_id = 87 AND o.active = 1
        WHERE x.branch_id = 87 AND h.holiday_date >= :f AND h.holiday_date <= :t
        GROUP BY o.emp_code""", {"f": f, "t": t})}


def _leave_days(db, f: date, t: date) -> dict:
    """PayJOLeave SUM(LeaveDays) of leaves wholly inside [f, t] (legacy took every leave type and status): the nbjcl
    copy of PayJOLeave, plus the leave_transactions it lacks (entered in the web app, or loaded from Smart-Eye
    after the copy was taken)."""
    out: dict = defaultdict(lambda: D0)
    for code, v in _rows(db, "SELECT ECode, SUM(LeaveDays) FROM PayJOLeave WHERE FromDate >= :f AND ToDate <= :t "
                             "GROUP BY ECode", {"f": f, "t": t}):
        out[code] += _d(v)
    for code, v in _rows(db, """
            SELECT o.emp_code, COUNT(d.lvd_tran_id)
            FROM leave_transactions l
            JOIN leave_tran_details d ON d.ltran_id = l.leave_transaction_id AND IFNULL(d.is_active, 1) = 1
            JOIN hrms_ed_official_details o ON o.eb_id = l.eb_id AND o.branch_id = 87 AND o.active = 1
            WHERE l.branch_id = 87 AND l.leave_from_date >= :f AND l.leave_to_date <= :t
              AND IFNULL(l.status, '') NOT IN ('4', '6')
              AND (IFNULL(l.remarks, '') NOT LIKE 'Smart-Eye doc %'
                   OR NOT EXISTS (SELECT 1 FROM PayJOLeave j WHERE j.DocEntry =
                                  CAST(SUBSTRING_INDEX(SUBSTRING_INDEX(l.remarks, ' ', 3), ' ', -1) AS UNSIGNED)))
            GROUP BY o.emp_code""", {"f": f, "t": t}):
        out[code] += _d(v)
    return out


def _adj_days(db, f: date, t: date, emp: dict) -> dict:
    out: dict = defaultdict(lambda: D0)
    for eb, v in _rows(db, "SELECT eb_id, SUM(Adj_Day) FROM PayM_AdjHR WHERE FNEDate >= :f AND FNEDate <= :t "
                           "AND eb_id IS NOT NULL GROUP BY eb_id", {"f": f, "t": t}):
        if eb in emp:
            out[emp[eb]] += _d(v)
    return out


def _ot(db, f: date, t: date, emp: dict) -> dict:
    """paywagesot per worker: (Amount, ESIAmt, PayableAmt)."""
    out: dict = {}
    for eb, a, e, p in _rows(db, "SELECT eb_id, SUM(Amount), SUM(ESIAmt), SUM(PayableAmt) FROM paywagesot "
                                 "WHERE FNEDate >= :f AND FNEDate <= :t GROUP BY eb_id", {"f": f, "t": t}):
        if eb in emp:
            o = out.setdefault(emp[eb], [D0, D0, D0])
            o[0] += _d(a)
            o[1] += _d(e)
            o[2] += _d(p)
    return out


def _atten_ratio(db, f: date, t: date, duty_ot_only: bool) -> dict:
    """SUM(Work_HR / Shift_HR) of ATTEN rows with Work_HR > 0 (unrounded; legacy rounds the period total)."""
    where = "AND a.work_type IN ('DUTY', 'OT')" if duty_ot_only else ""
    out: dict = defaultdict(lambda: D0)
    for a, b in _fortnights(f, t):
        for code, v in _rows(db, f"""
                SELECT a.emp_code, SUM(a.Work_HR / NULLIF(a.Shift_HR, 0))
                FROM vw_qm_atten a
                WHERE a.WDate >= :a AND a.WDate <= :b AND a.Work_HR > 0 {where}
                GROUP BY a.emp_code""", {"a": a, "b": b}):
            out[code] += _d(v)
    return out


def _paymatten(db, f: date, t: date) -> dict:
    """PayMAtten per worker: (rows in [f, t], PresentDay+RestDay+Holiday+PLDay+CLDay+SLDay, AbsentDay on t)."""
    return {r[0]: (int(r[1]), _d(r[2]), _d(r[3])) for r in _rows(db, """
        SELECT ECode, COUNT(*), SUM(PresentDay + RestDay + Holiday + PLDay + CLDay + SLDay),
               SUM(CASE WHEN EDate = :t THEN AbsentDay ELSE 0 END)
        FROM PayMAtten WHERE EDate >= :f AND EDate <= :t GROUP BY ECode""", {"f": f, "t": t})}


def _last_work_date(db, codes: set, f: date, t: date) -> dict:
    """MAX(ATTEN.WDate) <= t per worker, never reading more than one fortnight per statement: the fortnights of
    [f, t], newest first; then, for the others, the fortnight of their last paywages with hours and the one after."""
    out: dict = {}
    codes = {c for c in codes if c}
    if not codes:
        return out

    def probe(a: date, b: date, want: list):
        for i in range(0, len(want), 2000):
            for code, d in _rows(db, """
                    SELECT a.emp_code, MAX(a.WDate) FROM vw_qm_atten a
                    WHERE a.WDate >= :a AND a.WDate <= :b AND a.emp_code IN :codes
                    GROUP BY a.emp_code""", {"a": a, "b": b, "codes": want[i:i + 2000]}, ("codes",)):
                if d and (code not in out or d > out[code]):
                    out[code] = d

    for a, b in reversed(list(_fortnights(f, t))):
        want = sorted(codes - out.keys())
        if not want:
            return out
        probe(a, b, want)
    rest = sorted(codes - out.keys())
    by_fne: dict = defaultdict(list)
    for i in range(0, len(rest), 2000):
        for code, e in _rows(db, """
                SELECT ECode, MAX(EDate) FROM paywages
                WHERE EDate < :s AND ECode IN :codes AND (Work_HR + NS_HR) > 0
                GROUP BY ECode""", {"s": f, "codes": rest[i:i + 2000]}, ("codes",)):
            if e:
                by_fne[e].append(code)
    for e, want in by_fne.items():
        probe(e.replace(day=1) if e.day <= 15 else e.replace(day=16), e, want)
        nxt = list(_fortnights(e + timedelta(days=1), min(e + timedelta(days=16), f - timedelta(days=1))))
        if nxt:
            probe(nxt[0][0], nxt[0][1], want)
    return out


def _wages_scope() -> str:
    return "T1.CompCode = :CompCode AND T1.Location = :Location"


# ---------- 17 / 27 Pension Statement ----------

def _pension(variant: int):
    def run(db, values):
        f, t, wd = values["SDate"], values["EDate"], _wday(values)
        master = {r[0]: r for r in _rows(db, "SELECT ECode, PensionNo, UAN, EName, Grade FROM PayOEMP", {})}
        wages = _rows(db, f"""
            SELECT T1.ECode, SUM(T1.PF_Gross), SUM(ROUND(T1.PF_Gross, 0)), SUM(T1.Pension_Gross),
                   SUM(CASE WHEN T1.PFEmployee > 0 THEN T1.PF_Gross ELSE 0 END),
                   SUM(ROUND(CASE WHEN T1.PFEmployee > 0 THEN T1.PF_Gross ELSE 0 END, 0)),
                   SUM(CASE WHEN T1.Pension > 0 THEN T1.Pension_Gross ELSE 0 END),
                   SUM(T1.PFEmployee), SUM(T1.Pension)
            FROM paywages T1
            WHERE {_wages_scope()} AND T1.EDate >= :f AND T1.EDate <= :t
            GROUP BY T1.ECode""", {**values, "f": f, "t": t})
        # the grade is PayOEMP's (legacy joins PayOEMP): the split and the HAVING are applied below
        emp = _emp_by_eb(db)
        hol, adj = _holidays(db, f, t), _adj_days(db, f, t, emp)
        if variant == 17:
            leave = _leave_days(db, f, t)
        else:
            leave = {r[0]: _d(r[1]) for r in _rows(db, """
                SELECT ECode, SUM(LeaveDays) FROM PayOSTL WHERE FNEDate >= :f AND FNEDate <= :t GROUP BY ECode""",
                {"f": f, "t": t})}
        att = _atten_ratio(db, f, t, True)
        pm = _paymatten(db, f, t)
        out = []
        for code, *sums in wages:
            m = master.get(code)
            if not m:
                continue
            grade = str(m[4] or "")
            mill = grade.upper() == "MILL-WORKMEN"
            # Pension Statement - 2 counts a mill worker's PF / pension gross only on lines with PF / pension
            pfg, pfn, peng = (_d(v) for v in (sums[3:6] if variant == 27 and mill else sums[0:3]))
            pfe, pen = _d(sums[6]), _d(sums[7])
            if mill:
                if variant == 17 and not pen > 0:
                    continue
                if variant == 27 and not (pfe > 0 or pen > 0):
                    continue
                ab = wd - (hol.get(code, D0) + leave.get(code, D0) + _round(att.get(code, D0))
                           + adj.get(code, D0))
            else:
                if variant == 17 and not pen > 0:
                    continue
                if variant == 27 and (grade.upper() != "STAFF" or not (pfe > 0 or pen > 0)):
                    continue
                ab = _round(pm.get(code, (0, D0, D0))[2])
            if pen > 0 and ab == wd:
                ab = wd - 1
            elif ab < 0:
                ab = D0
            cap = Decimal(15000)
            out.append([code, m[1], m[2], m[3], pfg, pfn if pfn <= cap else cap, peng if peng <= cap else cap,
                        Decimal("0.00"), pfe, pen, ab, grade])
        out.sort(key=lambda r: r[0])
        return (["ECode", "PensionNo", "UAN", "EName", "PF_Gross", "PF_Net", "Pension_Gross", "DLIWages",
                 "PFEmployee", "Pension", "ABDay", "Grade"], out)
    return run


# ---------- 18 / 26 ESIC Statement ----------

def _esic(variant: int):
    def run(db, values):
        f, t, wd = values["SDate"], values["EDate"], _wday(values)
        master = {r[0]: r for r in _rows(db, "SELECT ECode, ESINo, EName, Grade FROM PayOEMP", {})}
        wages = {r[0]: r for r in _rows(db, f"""
            SELECT T1.ECode, SUM(T1.ESI_Gross), SUM(CASE WHEN T1.ESI_Amt > 0 THEN T1.ESI_Gross ELSE 0 END),
                   SUM(T1.NetPayable), SUM(T1.ESI_Amt), SUM(T1.OT_HR), COUNT(*)
            FROM paywages T1
            WHERE {_wages_scope()} AND T1.EDate >= :f AND T1.EDate <= :t
            GROUP BY T1.ECode""", {**values, "f": f, "t": t})}
        emp = _emp_by_eb(db)
        hol, leave, adj, ot = _holidays(db, f, t), _leave_days(db, f, t), _adj_days(db, f, t, emp), _ot(db, f, t, emp)
        att_do = _atten_ratio(db, f, t, True)
        att_all = _atten_ratio(db, f, t, False) if variant == 18 else None
        pm = _paymatten(db, f, t)

        parts = []  # (code, esino, ename, wday, esigross, payable, reason, grade)
        for code, (_c, esig, esig_esi, net, esi_amt, ot_hr, n) in wages.items():
            m = master.get(code)
            if not m:
                continue
            esino, ename, grade = m[1] or "", m[2], m[3] or ""
            if variant == 18 and esino == "":
                continue
            if variant == 26 and not _d(esi_amt) > 0:
                continue
            otamt = _round(ot.get(code, (D0, D0, D0))[0])
            gross = otamt + _d(esig if variant == 18 else esig_esi)
            if grade.upper() == "MILL-WORKMEN":
                base = (leave.get(code, D0) + _round(att_do.get(code, D0)) + adj.get(code, D0))
                days = hol.get(code, D0) + base
                if variant == 18:
                    reason = "0" if leave.get(code, D0) + _round(att_all.get(code, D0)) > 0 else "11"
                else:
                    reason = "0" if days > 0 else "11"
            else:
                rows_pm, sumdays, _ab = pm.get(code, (0, D0, D0))
                # legacy  Select SUM(OT_HR)/8 from PayMAtten A ...  : OT_HR is PayWages' (PayMAtten has OT_Hrs)
                ot_days = _round(_d(ot_hr) / 8) if rows_pm else D0
                present = _round(sumdays) if rows_pm else D0
                days = ot_days + present
                reason = "0" if (present > 0 if variant == 18 else days > 0) else "11"
            parts.append([code, esino, ename, days, gross, _d(net), reason, grade])
        if variant == 26:
            for code, m in master.items():
                if str(m[3] or "").upper() == "MILL-WORKMEN" and (m[1] or "") != "":
                    parts.append([code, m[1], m[2], D0, D0, D0, "11", m[3]])
        lwd = _last_work_date(db, {p[0] for p in parts}, f, t)

        out = []
        if variant == 18:
            for code, esino, ename, days, gross, net, reason, grade in parts:
                w = 1 if net > 0 and days == 0 else (wd if days > wd else days)
                out.append([code, esino, ename, w, _round(gross), net, reason, lwd.get(code, NO_DATE), grade])
        else:
            agg: dict = {}
            for code, esino, ename, days, gross, net, reason, grade in parts:
                k = (code, ename, esino, grade)
                a = agg.setdefault(k, [D0, D0, D0, reason])
                a[0] += days
                a[1] += gross
                a[2] += net
                a[3] = min(a[3], reason)
            for (code, ename, esino, grade), (days, gross, net, reason) in agg.items():
                w = 1 if net > 0 and days == 0 else (wd if days > wd else days)
                out.append([code, esino, ename, w, gross, net, reason, lwd.get(code, NO_DATE), grade])
        out.sort(key=lambda r: r[0])
        return (["ECode", "ESINo", "EName", "WDay", "ESIGross", "PayableAmt", "Reason", "LWD", "Grade"], out)
    return run


# ---------- 28 ESIC Statement - All Worker-2 ----------

def _esic_2(db, values):
    f, t, wd, loc = values["SDate"], values["EDate"], _wday(values), values["Location"]
    master = {r[0]: r for r in _rows(db, "SELECT ECode, ESINo, EName, Grade FROM PayOEMP WHERE Location = :loc "
                                         "AND Grade IN ('Mill-Workmen', 'STAFF')", {"loc": loc})}
    # every paywages line with ESI in the period, whatever the scope (legacy NOT IN had none)
    esi_any = {r[0] for r in _rows(db, "SELECT DISTINCT ECode FROM paywages WHERE EDate >= :f AND EDate <= :t "
                                       "AND ESI_Amt > 0", {"f": f, "t": t})}
    wages = {r[0]: r for r in _rows(db, """
        SELECT T1.ECode, SUM(T1.ESI_Gross), SUM(T1.ESI_Amt), SUM(T1.NetPayable)
        FROM paywages T1
        WHERE T1.EDate >= :f AND T1.EDate <= :t AND T1.ESI_Amt > 0
        GROUP BY T1.ECode""", {"f": f, "t": t})}
    emp = _emp_by_eb(db)
    hol, adj, ot = _holidays(db, f, t), _adj_days(db, f, t, emp), _ot(db, f, t, emp)
    stl = {r[0]: _d(r[1]) for r in _rows(db, """
        SELECT L0.ECode, SUM(L1.LeaveDays) FROM PayJOLeave L0 JOIN PayOSTL L1 ON L0.DocEntry = L1.BaseDocEntry
        WHERE L0.DocStatus = 'OPEN' AND L0.LeaveType = 'STL Leave' AND L1.FNEDate >= :f AND L1.FNEDate <= :t
        GROUP BY L0.ECode""", {"f": f, "t": t})}
    stl_t = {r[0]: _d(r[1]) for r in _rows(db, """
        SELECT ECode, SUM(LeaveDays) FROM PayJOLeave
        WHERE DocStatus = 'OPEN' AND LeaveType = 'STL Leave' AND FNEDate = :t GROUP BY ECode""", {"t": t})}
    pm = _paymatten(db, f, t)
    # days with more than 4 duty / OT hours (AttendanceReport, same grade as the master)
    days4: dict = defaultdict(lambda: D0)
    for a, b in _fortnights(f, t):
        for code, n in _rows(db, """
                SELECT ECode, SUM(CASE WHEN hr > 4 THEN 1 ELSE 0 END) FROM (
                    SELECT r.WDate, r.ECode, SUM(r.Work_HR) AS hr FROM vw_qm_attendance_report r
                    WHERE r.WDate >= :a AND r.WDate <= :b AND r.work_type IN ('DUTY', 'OT')
                    GROUP BY r.WDate, r.ECode) x
                GROUP BY ECode""", {"a": a, "b": b}):
            days4[code] += _d(n)

    rows = []
    for code, m in master.items():
        if code not in wages:
            continue
        _c, esig, esia, net = wages[code]
        grade = m[3] or ""
        if grade.upper() == "MILL-WORKMEN":
            x = days4.get(code, D0) + adj.get(code, D0) + hol.get(code, D0) + stl.get(code, D0)
        else:
            rows_pm, sumdays, _ab = pm.get(code, (0, D0, D0))
            x = (_round(sumdays) if rows_pm else D0) + _round(stl_t.get(code, D0))
        o = ot.get(code, (D0, D0, D0))
        rows.append([code, m[1], m[2], wd if x > wd else x, o[0] + _d(esig), o[1] + _d(esia), o[2] + _d(net), 0,
                     None, grade])
    for code, m in master.items():
        if code not in esi_any and (m[1] or "") != "":
            rows.append([code, m[1], m[2], 0, 0, 0, 0, 11, None, m[3]])
    lwd = _last_work_date(db, {r[0] for r in rows}, f, t)
    for r in rows:
        r[8] = lwd.get(r[0], NO_DATE)
    rows.sort(key=lambda r: (str(r[9] or "").upper(), r[0]))
    return (["ECode", "ESINo", "EName", "WDay", "ESI_Gross", "ESI_Amt", "NetPayable", "Reason", "LWD", "Grade"], rows)


# ---------- 29 STL Working Details ----------

def _stl_working(db, values):
    f, t = values["FromDate"], values["ToDate"]
    data = _rows(db, f"""
        SELECT T1.EDate, T1.ECode, T1.EName, IFNULL(SUM(T1.Work_HR + T1.NS_HR), 0)
        FROM paywages T1
        WHERE {_wages_scope()} AND T1.EDate >= :f AND T1.EDate <= :t
        GROUP BY T1.EDate, T1.ECode, T1.EName""", {**values, "f": f, "t": t})
    dates = sorted({r[0] for r in data})
    grid: dict = {}
    for d, code, name, hr in data:
        hr = _d(hr)
        grid.setdefault((code, name, "W_HRS"), {})[d] = hr
        grid.setdefault((code, name, "WK_Days"), {})[d] = _round(hr / 8, 2)
    rows = [[code, name, w, *[v.get(d, Decimal("0.00")) for d in dates]]
            for (code, name, w), v in sorted(grid.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2] != "W_HRS"))]
    return ["ECode", "EName", "Working", *[d.isoformat() for d in dates]], rows


# ---------- 36 STL Eligiblety (RPT_STLEligiblety) ----------

MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def _stl_eligibility(db, values):
    f, t = values["FromDate"], values["ToDate"]
    y = f.year
    ys, ye = date(y, 1, 1), date(y, 12, 31)
    pf = {r[0] for r in _rows(db, "SELECT DISTINCT ECode FROM paywages WHERE PFEmployee > 0 "
                                  "AND EDate >= :f AND EDate <= :t", {"f": f, "t": t})}
    # one pass over every fortnight of the calendar year and of [f, t], split at f and t
    cuts = sorted({ys, ye + timedelta(days=1), f, t + timedelta(days=1)})
    lo, hi = min(ys, f), max(ye, t)
    names: dict = {}
    members: set = set()
    month: dict = defaultdict(lambda: [D0] * 12)
    a = lo
    while a <= hi:
        nxt = min([c for c in cuts if c > a] or [hi + timedelta(days=1)])
        for ca, cb in _fortnights(a, nxt - timedelta(days=1)):
            in_range, in_year = f <= ca and cb <= t, ys <= ca and cb <= ye
            for code, name, grade, mth, hc in _rows(db, """
                    SELECT r.ECode, r.EName, r.Grade, MONTH(r.WDate),
                           SUM(CASE WHEN r.Work_HR > 0 THEN r.HeadCount ELSE 0 END)
                    FROM vw_qm_attendance_report r
                    WHERE r.WDate >= :a AND r.WDate <= :b AND r.work_type = 'DUTY'
                    GROUP BY r.ECode, r.EName, r.Grade, MONTH(r.WDate)""", {"a": ca, "b": cb}):
                names.setdefault(code, name)
                if in_range and str(grade or "").upper() == "MILL-WORKMEN" and code in pf:
                    members.add(code)
                if in_year:
                    month[code][mth - 1] += _d(hc)
        a = nxt
    rows = []
    for code in sorted(members):
        m = month[code]
        tot = sum(m, D0)
        q = tot / Decimal("20.00")
        stl = Decimal("15.00") if q >= 15 else _round(_round(q, 2))
        rows.append([code, names[code], *m, tot, stl])
    return ["ECode", "EName", *[f"{x}Days" for x in MONTHS], "TOTDays", "STLDays"], rows


# ---------- 24 / 32 / 38 / 50 / 58: single statements ----------

PAYWAGES_COLS = (
    "CompCode,Location,UnitCode,WYear,WMonth,WDay,PCode,EDate,DeptCode,OccpCode,TP,RecNo,OrgECode,ECode,EName,Grade,"
    "EGroup,SubGroup,OcpDptSft,C_P_Q,DoB,DoJ,Active,RestDay,SrlNo,SlNo,PaySlipType,Work_HR,Adj_HR,GP_HR,Holiday_HR,"
    "STL_HR,ESILeave_HR,NS_HR,OT_HR,Lost_HR,LayOff_HR,TotalDays,Work_Day,OFBasic,OFBasic_HR,FBasic_Rate,FBasic_Amt,"
    "OBasic,OBasic_HR,Basic_Rate,Basic_Amt,OVBasic,OVBasic_HR,VBasic_Rate,VBasic_Amt,ODA_All,ODA_Rate,ODA_HR,DA_Rate,"
    "DA_Amt,LostHR_Amt,LayOffHR_Amt,LSWgsRate,LSWgs_Amt,OADHOC_Rate,OADHOC_Amt,Holiday_Amt,STL_Amt,ONS_All,NS_Amt,"
    "OOT_All,OT_Amt,OBeamChange_All,BeamChange_Amt,PFEarnAdj,NPFEarnAdj,MiscEarn,AdjBasic,Increment,OIncentive,"
    "Incentive_Amt,OExtra_All,Extra_Amt,OOil_All,Oil_Amt,PF_Gross,HRA_Gross,OHRA_All,HRA_Rate,HRA_Amt,Spl_All_Amt,"
    "TA_Amt,Gas_All_Amt,Coal_All_Amt,Washing_Amt,Conv_Amt,Mobile_Amt,Tiffin_Amt,OAtndRate,Atten_Amt,ESI_Gross,"
    "PTax_Gross,Pension_Gross,Wages_Gross,LTAAmt,OPF,PFEmployee,OESI,ESI_Amt,OPTax,PTax_BAmt,PTax_Amt,ITaxAmt,TDSAmt,"
    "OLWF,LWF_Amt,STLAdv,OQuarter,OHRD_All,HRDeduction,UTHWAdv,PFLoanCap,PFLoanInt,SplAdvance,Advance,Electricity,"
    "LIC,LIP,OtherDeduction,TotalDeduction,NetPay,BF,ROff,NetPayable,CF,Pension,FPF_Pension,CoC,PF_Employer,ESIC,"
    "BNSGrs,YTD_Days,YTD_BNSGrs,YTD_PFGross,YTD_UTHWAdv,YTD_PFEmployee,YTD_Pension,YTD_FPF,YTD_LoanAmt,YTD_IntAmt,"
    "YTD_SplAdvance,YTD_Advance,BankName,Branch,IFSC,AccNo,BenificiaryName,JobNo,CreatedDate,UpdatedDate,PCName,"
    "UserID,UserName").split(",")

SDATE_EDATE = lambda s, e, w: (Param("SDate", "SDate", "date", s, required=True),  # noqa: E731
                               Param("EDate", "EDate", "date", e, required=True),
                               Param("WDay", "WDay", "string", w, required=True))
FROM_TO = lambda f, t: (Param("FromDate", "FromDate", "date", f, required=True),  # noqa: E731
                        Param("ToDate", "ToDate", "date", t, required=True))

STL_TEMP_NOTE = "PaySTL_Temp (STL days of 2021-2022 only) is not in this database and counts as 0."
LEAVE_NOTE = ("Holidays come from the web holiday entries (which hold the legacy ones too); leave days from the "
              "copied Smart-Eye leave documents plus leave entered in the web app.")
LWD_NOTE = ("LWD is looked up in this period and around the worker's last paid fortnight, not in all past "
            "attendance: a worker who last attended without being paid hours can show an earlier date or 01/01/1900.")

QUERIES: list[Query] = [
    Query(17, "Pension Statement", SDATE_EDATE("2021-04-01", "2021-04-30", "30"), run=_pension(17),
          note=f"{LEAVE_NOTE} {STL_TEMP_NOTE}"),
    Query(18, "ESIC Statement", SDATE_EDATE("2021-04-01", "2021-04-30", "30"), run=_esic(18),
          note=f"{LEAVE_NOTE} {STL_TEMP_NOTE} {LWD_NOTE}"),
    Query(24, "Wages List of Worker", (), sql=f"""
        SELECT {', '.join('T1.' + c for c in PAYWAGES_COLS)}
        FROM paywages T1 WHERE T1.ECode = '031311' ORDER BY T1.EDate"""),
    Query(26, "ESIC Statement - All Worker", SDATE_EDATE("2021-10-01", "2021-10-31", "31"), run=_esic(26),
          note=f"{LEAVE_NOTE} {STL_TEMP_NOTE} {LWD_NOTE}"),
    Query(27, "Pension Statement - 2", SDATE_EDATE("2021-04-01", "2021-04-30", "30"), run=_pension(27),
          note=f"Holidays come from the web holiday entries. {STL_TEMP_NOTE}"),
    Query(28, "ESIC Statement - All Worker-2", (
        *SDATE_EDATE("2021-10-01", "2021-10-31", "31"),
        Param("Location", "Location", "string", "FACTORY", required=True,
              options="SELECT DISTINCT Location, Location FROM PayOEMP WHERE Location <> '' ORDER BY Location"),
    ), run=_esic_2, note=f"Holidays come from the web holiday entries. {LWD_NOTE}"),
    Query(29, "STL Working Details", FROM_TO("2021-04-01", "2022-03-31"), run=_stl_working),
    Query(32, "Worker Bonus Earning Statement", FROM_TO("2024-04-01", "2025-03-31"), sql="""
        SELECT * FROM PayBonusProcessed_Worker
        WHERE PB = CONCAT(YEAR(:FromDate), ' - ', YEAR(:ToDate))"""),
    Query(36, "STL Eligiblety", FROM_TO("2021-01-01", "2021-12-31"), run=_stl_eligibility),
    Query(38, "YTD - Days", (*FROM_TO("2022-04-01", "2023-03-31"),
                            Param("ECode", "ECode", "string", "010133", required=True)), sql="""
        SELECT T1.EDate, T1.ECode, T1.EName, (T1.Work_HR + T1.NS_HR) AS Work_HR, T1.Work_Day, T1.YTD_Days
        FROM paywages T1
        WHERE T1.CompCode = :CompCode AND T1.Location = :Location
          AND T1.EDate >= :FromDate AND T1.EDate <= :ToDate AND T1.ECode = :ECode
        ORDER BY T1.EDate"""),
    Query(50, "ESIC Statement [Leave Status]", FROM_TO("2023-12-01", "2023-12-31"), sql="""
        SELECT T0.ECode, T0.EName,
               IFNULL((SELECT e.ESINo FROM PayOEMP e
                       WHERE e.ECode COLLATE utf8mb4_unicode_ci = T0.ECode LIMIT 1), '') AS ESINo,
               T0.DocDate AS EntryDate, DATE_FORMAT(T0.FromDate, '%d/%m/%Y') AS LeaveFrom,
               CASE WHEN T0.FitCertificateNo = '' THEN '' ELSE DATE_FORMAT(T0.ToDate, '%d/%m/%Y') END AS LeaveUpto,
               CASE WHEN T0.FitCertificateNo = '' THEN ''
                    ELSE CAST(DATEDIFF(T0.ToDate, T0.FromDate) + 1 AS CHAR) END AS TotDays,
               CASE WHEN T0.FitCertificateNo = '' THEN '' ELSE DATE_FORMAT(T0.ToDate, '%d/%m/%Y') END AS FitDate,
               T0.FitCertificateNo
        FROM PayJOLeave T0
        WHERE T0.DocStatus = 'OPEN' AND T0.LeaveType = 'ESI Leave'
          AND T0.DocDate >= :FromDate AND T0.DocDate <= :ToDate""",
          note=("Reads the Smart-Eye leave documents copied into this database (PayJOLeave). FitDate is the leave's "
                "ToDate: the fit-certificate lines (PayJLeave2) are not here, and their last line always ends on "
                "that date.")),
    Query(58, "STL Balance", (Param("ECode", "ECode", "string", "", options=(
        "SELECT ECode, EName FROM PayOEMP WHERE Grade = 'Mill-Workmen'")),), sql="""
        SELECT e.OrgECode, o.emp_code AS ECode, e.EName, e.EGroup, 'STL' AS LeaveType,
               CAST(YEAR(l.entitled_from_date) AS CHAR) AS STLYear, l.no_of_leaves_entitled AS STLDays,
               IFNULL(a.taken, 0) AS STLDaysTaken, l.no_of_leaves_entitled - IFNULL(a.taken, 0) AS STLDaysBal
        FROM leave_ledger_tran l
        JOIN hrms_leave_types_mst t ON t.leave_type_id = l.leave_type_id AND t.leave_type_code = 'L'
        JOIN hrms_ed_official_details o ON o.eb_id = l.eb_id AND o.branch_id = 87 AND o.active = 1
        LEFT JOIN PayOEMP e ON e.ECode = o.emp_code
        LEFT JOIN (SELECT leave_ledger_id, SUM(days_taken) AS taken FROM leave_ledger_allocation
                   GROUP BY leave_ledger_id) a ON a.leave_ledger_id = l.leave_ledger_id
        WHERE (o.emp_code = :ECode OR :ECode = '')
        ORDER BY o.emp_code, STLYear""",
          note=("Read from the web paid-leave ledger, which holds the legacy openings and also leave entered in "
                "the web app.")),
]
