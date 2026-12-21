"""NBJCL Query Manager > Attendance (legacy OQCN 2). See core.py for the conventions.

Attendance always comes from vw_qm_atten / vw_qm_attendance_report (legacy ATTEN before the web cut-over, web
daily_attendance after). The views are read one fortnight at a time at most (they push the WDate filter down) and
never joined to themselves: queries over a year or the whole history (30, 40, 41) walk the period in fortnights and
merge in Python. SQL Server compares strings ignoring case and trailing spaces; MySQL's utf8mb4_0900_ai_ci is NO PAD,
so EGroup values with a trailing space ('02 - SPACEL ') are compared TRIMmed here.
"""

from calendar import monthrange
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException

from src.hrms.nbjclqm.core import Param, Query, fetch

SHIFT_LIST = "SELECT DES, DES AS MainShift FROM Shift GROUP BY DES ORDER BY DES"
YEAR = (Param("Year", "Year", required=True),)  # legacy optional, but the queries need a year (yyyy)
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _key(s) -> str:
    """SQL Server equality: case-insensitive, trailing spaces ignored."""
    return ("" if s is None else str(s)).rstrip().upper()


def _smax(a, b):
    """MAX() of two strings the SQL Server way (NULLs ignored, case-insensitive)."""
    if a is None:
        return b
    if b is None:
        return a
    return b if _key(b) > _key(a) else a


def _year(values) -> int:
    try:
        y = int(str(values.get("Year") or "").strip())
    except ValueError:
        y = 0
    if not 1900 <= y <= 2999:
        raise HTTPException(status_code=400, detail="Please enter Year (yyyy)")
    return y


def _fortnights(start: date, end: date):
    """(from, to) windows: 1st-15th and 16th-month end, clipped to [start, end]."""
    y, m = start.year, start.month
    while date(y, m, 1) <= end:
        last = monthrange(y, m)[1]
        for a, b in ((date(y, m, 1), date(y, m, 15)), (date(y, m, 16), date(y, m, last))):
            a, b = max(a, start), min(b, end)
            if a <= b:
                yield a, b
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def _num(x) -> Decimal:
    return Decimal(str(x or 0))


# ---------- 52 / 53 / 55: RPT_CatWiseOcpWiseHands, RPT_CatWiseOcpWiseHands2, RPT_CatWiseDeptWiseHands ----------
# The procedures build #RPT (ODPT rows [x work types]) with one NUMERIC(6,3) column per worker group (PayEGroup of
# grades MILL-WORKMEN / OUTSIDER) and fill it with SUM(Work_HR + Night_HR) / 8 of the period from AttendanceReport,
# where an OUTSIDER's group is 'OUTSIDER'.

WORK_TYPES = ((1, "DUTY"), (2, "VOUCHER"), (3, "OT"))


# Legacy PayEGrade x PayEGroup (EType WORKER, grades MILL-WORKMEN / OUTSIDER), in GrdCode, GrpCode order. PayEGroup
# was not copied to nbjcl; the names keep their legacy trailing spaces, as the legacy column names do.
GROUPS = ("01 - PERMANENT", "02 - SPACEL ", "03 - CASUAL ", "04 - EXT NPF VOUCHER", "05 - RETIRE BADLI",
          "06 - DEATH- RESIGN- LEFT", "07 - T-1 DAY PF", "08 - PF FROM DEC-11 NEW", "09 - EX-T (P.F.) OLD",
          "10 - EX-T 157 P.F.", "11 - OLD LEARNER - 257 N.P.F.", "12 - NPF", "13 - LEARNER", "14 - EXT NEW PF 2017",
          "15 - LPF", "OUTSIDER")


def _groups(db) -> list[str]:
    return list(GROUPS)


def _hands(x) -> float:
    return float((_num(x) / Decimal("8.00")).quantize(Decimal("0.001"), ROUND_HALF_UP))


def _atten(db, values, by_ocp: bool, by_shift: bool) -> dict:
    """{(EGroup, dept, [ocp,] work_type): Work_HR + Night_HR} for the period (keys normalised)."""
    ocp = "T0.ocp_code," if by_ocp else ""
    _, rows = fetch(db, f"""
        SELECT CASE WHEN T0.Grade = 'OUTSIDER' THEN T0.Grade ELSE T0.EGroup END AS EGroup, T0.dept_code, {ocp}
               T0.work_type, SUM(T0.Work_HR) + SUM(T0.Night_HR) AS Work_HR
        FROM vw_qm_attendance_report T0
        WHERE T0.WDate >= :FromDate AND T0.WDate <= :ToDate {"AND T0.MainShift = :MainShift" if by_shift else ""}
        GROUP BY 1, T0.dept_code, {ocp} T0.work_type""", values)
    out: dict = {}
    for r in rows:
        k = tuple(_key(v) for v in r[:-1])
        out[k] = out.get(k, Decimal(0)) + _num(r[-1])
    return out


def _sum(att: dict, group: str, *key, work_type: str | None = None):
    g, key = _key(group), tuple(_key(k) for k in key)
    if work_type is not None:
        return att.get((g, *key, _key(work_type)), 0)
    return sum((v for k, v in att.items() if k[0] == g and k[1:-1] == key), Decimal(0))


def _odpt_rows(db, values):
    _, rows = fetch(db, """
        SELECT LEFT(T3.MainShift, 1) AS MainShift, T0.DeptCode, T0.DeptName, T0.OCPCode, T0.OCPName
        FROM ODPT T0
        JOIN (SELECT DES AS MainShift FROM Shift WHERE DES = :MainShift GROUP BY DES) T3
        WHERE T0.EType = 'WORKER'""", values)
    return rows


def run_cat_ocp_hands(db, values):
    """RPT_CatWiseOcpWiseHands: one row per ODPT occupation and work type, one column per group."""
    groups = _groups(db)
    att = _atten(db, values, by_ocp=True, by_shift=True)
    rows = []
    for ms, dc, dn, oc, on in _odpt_rows(db, values):
        for wtp, wt in WORK_TYPES:
            rows.append([ms, dc, dn, oc, on, wtp, wt] + [_hands(_sum(att, g, dc, oc, work_type=wt)) for g in groups])
    rows.sort(key=lambda r: (_key(r[0]), _key(r[1]), _key(r[3]), r[5], _key(r[6])))
    return ["MainShift", "DeptCode", "DeptName", "OcpCode", "OcpName", "WTP", "WorkType"] + groups, rows


def _group_cols(groups):
    cols = []
    for g in groups:
        cols += [g, f"{g} DUTY", f"{g} VOUCHER", f"{g} OT"]
    return cols


def run_cat_ocp_hands2(db, values):
    """RPT_CatWiseOcpWiseHands2: one row per ODPT occupation; per group: all work types, DUTY, VOUCHER, OT."""
    groups = _groups(db)
    att = _atten(db, values, by_ocp=True, by_shift=True)
    rows = []
    for ms, dc, dn, oc, on in _odpt_rows(db, values):
        r = [ms, dc, dn, oc, on]
        for g in groups:
            r += [_hands(_sum(att, g, dc, oc))] + [_hands(_sum(att, g, dc, oc, work_type=w)) for _, w in WORK_TYPES]
        rows.append(r)
    rows.sort(key=lambda r: (_key(r[0]), _key(r[1]), _key(r[3])))
    return ["MainShift", "DeptCode", "DeptName", "OcpCode", "OcpName"] + _group_cols(groups), rows


def run_cat_dept_hands(db, values):
    """RPT_CatWiseDeptWiseHands: one row per worker department (ODPTMAST), all shifts."""
    groups = _groups(db)
    att = _atten(db, values, by_ocp=False, by_shift=False)
    # legacy reads ODPTMAST, which nbjcl does not have; ODPT carries its DeptName / EType per occupation
    _, depts = fetch(db, "SELECT '' AS MainShift, DeptCode, MAX(DeptName) AS DeptName FROM ODPT "
                         "WHERE EType = 'WORKER' GROUP BY DeptCode", {})
    rows = []
    for ms, dc, dn in depts:
        r = [ms, dc, dn]
        for g in groups:
            r += [_hands(_sum(att, g, dc))] + [_hands(_sum(att, g, dc, work_type=w)) for _, w in WORK_TYPES]
        rows.append(r)
    rows.sort(key=lambda r: _key(r[1]))
    return ["MainShift", "DeptCode", "DeptName"] + _group_cols(groups), rows


# ---------- 8: SP_WagesBook_NJB '', '', FromDate, ToDate ----------

COLS_8 = (["ECode", "EName", "EGroup", "DeptCode", "DeptName", "OcpCode", "OcpName"]
          + [f"D{i:02d}" for i in range(1, 17)]
          + ["W_Day", "W_HR", "NS_HR", "HolD_HR", "OT_HR", "Adj_HR", "Lost_HR", "RateCode", "Qnty", "Quality",
             "Advance", "BasicRate", "PFNo", "ESINo", "RestDay", "WShift", "CardNo", "Rate", "Rate_HR", "Rate_Type"])


def run_wages_book(db, values):
    """The procedure's correlated sub-selects become bulk reads merged here (PayWHoliday, PayOWagesRate and
    hrms_ed_official_details.emp_code have no indexes)."""
    f, t = values["FromDate"], values["ToDate"]
    days = list(range(1, 16)) + [0] if f.day == 1 else \
        list(range(16, 29)) + [d if t.day >= d else 0 for d in (29, 30, 31)]
    dates = [date(f.year, f.month, d) if d else None for d in days]
    _, att = fetch(db, """
        SELECT emp_code, dept_code, ocp_code, WShift, work_type, WDate, SUM(Work_HR) AS hr, SUM(Night_HR) AS nhr,
               SUM(CASE WHEN Work_HR > 0 THEN Work_HR ELSE 0 END) AS phr,
               SUM(CASE WHEN Work_HR > 0 THEN FBasic_Amt ELSE 0 END) AS amt
        FROM vw_qm_atten WHERE WDate >= :FromDate AND WDate <= :ToDate
        GROUP BY emp_code, dept_code, ocp_code, WShift, work_type, WDate""", values)
    g: dict = {}  # (emp, dept, ocp, shift) -> [day hours..., duty dates, W_HR]
    x: dict = {}  # (emp, dept, ocp) -> [NS_HR, OT_HR, FBasic_Amt, Work_HR]
    raw: dict = {}
    for ec, dc, oc, sh, wt, wd, hr, nhr, phr, amt in att:
        wd = date.fromisoformat(wd) if isinstance(wd, str) else wd
        k3 = (_key(ec), _key(dc), _key(oc))
        k4 = k3 + (_key(sh),)
        raw.setdefault(k4, (ec, dc, oc, sh))
        gg = g.setdefault(k4, [[Decimal(0)] * 16, set(), Decimal(0)])
        xx = x.setdefault(k3, [Decimal(0)] * 4)
        if _key(wt) == "DUTY":
            if wd in dates:
                gg[0][dates.index(wd)] += _num(hr)
            gg[1].add(wd)
            gg[2] += _num(hr)
            if _key(sh) in ("C", "C2"):
                xx[0] += _num(nhr)
            xx[2] += _num(amt)
            xx[3] += _num(phr)
        elif _key(wt) == "OT":
            xx[1] += _num(hr)
    _, emps = fetch(db, "SELECT ECode, EName, EGroup, PFNo, ESINo, RestDay, CardNo FROM PayOEMP", {})
    # a SQL join on the unindexed emp_code runs as a nested loop (~70M probes): map it here
    _, ebs = fetch(db, "SELECT emp_code, eb_id FROM hrms_ed_official_details WHERE branch_id = 87 AND active = 1", {})
    eb_of = {_key(r[0]): r[1] for r in ebs}
    emp = {_key(r[0]): list(r) + [eb_of.get(_key(r[0]))] for r in emps}
    _, hol = fetch(db, "SELECT ECode, COUNT(*) * 8 FROM PayWHoliday WHERE HolidayDate >= :FromDate "
                       "AND HolidayDate <= :ToDate GROUP BY ECode", values)
    hol = {_key(r[0]): r[1] for r in hol}
    _, wr = fetch(db, "SELECT eb_id, DocEntry, EffDate, FBasic, FBasic_HR FROM PayOWagesRate "
                      "WHERE EffDate <= :FromDate ORDER BY eb_id, EffDate, DocEntry", values)
    basic: dict = {}  # eb_id -> (DocEntry, FBasic / FBasic_HR): the highest DocEntry
    fbhr: dict = {}   # eb_id -> FBasic_HR of the latest EffDate
    for eb, de, ed, fb, fh in wr:
        if eb not in basic or (de or 0) > basic[eb][0]:
            basic[eb] = (de or 0, (_num(fb) / _num(fh)) if fh else 0)
        fbhr[eb] = fh
    _, ocp = fetch(db, "SELECT DeptCode, OcpCode, EFFDate, Rate_HR, RateType FROM PayOWagesRate_OCP "
                       "WHERE EFFDate <= :FromDate ORDER BY EFFDate", values)
    ocp_rate = {(_key(r[0]), _key(r[1])): (r[3], r[4]) for r in ocp}  # latest EFFDate wins
    _, odpt = fetch(db, "SELECT DeptCode, OCPCode, DeptName, OCPName FROM ODPT", {})
    dname, oname = {}, {}
    for dc, oc, dn, on in odpt:
        dname.setdefault(_key(dc), dn)
        oname.setdefault(_key(oc), on)
    rows = []
    for k4, (days_hr, dset, whr) in g.items():
        e = emp.get(k4[0])
        if not e:
            continue  # INNER JOIN PayOEMP
        ec, dc, oc, sh = raw[k4]
        ns, ot, amt, phr = x[k4[:3]]
        eb = e[7]
        rate_hr = (ocp_rate.get((k4[1], k4[2]), (0, None))[0] or 0) \
            if _key(e[2]) in ("02 - SPACEL", "03 - CASUAL") else (fbhr.get(eb) or 0)
        rows.append([e[0], e[1], (e[2] or "")[:2], dc, dname.get(_key(dc), ""), oc, oname.get(_key(oc), "")]
                    + [float(h) if d else 0 for h, d in zip(days_hr, days)]
                    + [len(dset), float(whr), float(ns), hol.get(k4[0], 0), float(ot), "", "", "", "", "", "",
                       float(basic.get(eb, (0, 0))[1]) if eb is not None else 0, e[3], e[4], e[5], sh, e[6],
                       float(amt / phr * 208) if phr else 0, float(rate_hr),
                       ocp_rate.get((k4[1], k4[2]), (None, "T"))[1] or "T"])
    rows.sort(key=lambda r: (_key(r[38]), _key(r[3]), _key(r[5]), _key(r[0])))
    return list(COLS_8), rows


# ---------- 30: Monthly Working Days As Per Attendance ----------

def run_month_days_atten(db, values):
    y = _year(values)
    x1: dict = {}    # (ECode, EName) -> [Work_HR sum, DeptName, OcpName, EGroup]
    days: dict = {}  # ECode -> {WDate} with Work_HR > 0
    for a, b in _fortnights(date(y, 1, 1), date(y, 12, 31)):
        _, rows = fetch(db, """
            SELECT ECode, EName, WDate, SUM(Work_HR) AS hr, MAX(Work_HR > 0) AS worked,
                   MAX(DeptName) AS DeptName, MAX(OcpName) AS OcpName, MAX(EGroup) AS EGroup
            FROM vw_qm_attendance_report WHERE WDate >= :a AND WDate <= :b
            GROUP BY ECode, EName, WDate""", {"a": a, "b": b})
        for ec, en, wd, hr, worked, dn, on, eg in rows:
            k = (_key(ec), en)
            s = x1.setdefault(k, [Decimal(0), None, None, None])
            s[0] += _num(hr)
            s[1], s[2], s[3] = _smax(s[1], dn), _smax(s[2], on), _smax(s[3], eg)
            if worked:
                days.setdefault(_key(ec), set()).add(wd)
    _, emps = fetch(db, """
        SELECT X2.ECode, X2.EName, X2.Designation, X2.EGroup, X2.Active,
               IFNULL((SELECT DeptName FROM ODPT WHERE DeptCode = X2.DeptCode LIMIT 1), '') AS ODeptName
        FROM PayOEMP X2 WHERE X2.Grade = 'MILL-WORKMEN' AND X2.Active = 'Y'""", {})
    by_code: dict = {}
    for k, s in x1.items():
        if s[0] >= 4:  # HAVING SUM(Work_HR) >= 4
            by_code.setdefault(k[0], []).append(s)
    out = []
    for ec, en, desig, eg, active, odn in emps:
        wd = {date.fromisoformat(d) if isinstance(d, str) else d for d in days.get(_key(ec), ())}
        for s in by_code.get(_key(ec), [None]):
            if s is None:
                m, tot = [0] * 12, 0
            else:
                # legacy month windows end the day before the next 1st; DEC stops at 30 Dec (DATEADD -1 of 31/12)
                m = [sum(1 for d in wd if d.month == i and not (i == 12 and d.day == 31)) for i in range(1, 13)]
                tot = len(wd)
            out.append([s[1] if s and s[1] is not None else odn, ec, en,
                        s[2] if s and s[2] is not None else desig, s[3] if s and s[3] is not None else eg,
                        *m, tot, active])
    out.sort(key=lambda r: (_key(r[0]), _key(r[1]), _key(r[2]), _key(r[3])))
    return ["DeptName", "ECode", "EName", "OcpName", "EGroup", *MONTHS, "TotalWDays", "Active"], out


# ---------- 31: Monthly Working Days As Per Wages ----------

def run_month_days_wages(db, values):
    y = _year(values)
    v = {"Y": y, "Y0": date(y, 1, 1), "Y1": date(y, 12, 31)}
    months = ", ".join(f"SUM(CASE WHEN MONTH(T0.EDate) = {i} THEN (T0.Work_HR + T0.Holiday_HR) / 8 END) AS `{m}`"
                       for i, m in enumerate(MONTHS, 1))
    sql = f"""
    SELECT xy.ECode, xy.EName, xy.ESINo, xy.DeptCode,
           IFNULL((SELECT DeptName FROM ODPT WHERE DeptCode = xy.DeptCode LIMIT 1), '') AS DeptName,
           xy.OcpCode, xy.Designation,
           IFNULL((SELECT EGroup FROM PayOEMP WHERE ECode = xy.ECode LIMIT 1), '') AS EGroup,
           {", ".join(f"IFNULL(CAST(SUM(xx.`{m}`) AS DECIMAL(10,2)), 0) AS `{m}`" for m in MONTHS)},
           IFNULL(CAST(SUM(xx.WorkDay) AS DECIMAL(10,2)), 0) AS TotalWDays,
           IFNULL((SELECT Active FROM PayOEMP WHERE ECode = xy.ECode LIMIT 1), '') AS Active,
           Z.L_FNEDate, Z.L_WagesRate
    FROM (
        SELECT T0.ECode, {months}, SUM((T0.Work_HR + T0.Holiday_HR) / 8) AS WorkDay
        FROM paywages T0 JOIN PayOEMP T1 ON T0.ECode = T1.ECode COLLATE utf8mb4_unicode_ci
        WHERE T0.EDate >= :Y0 AND T0.EDate <= :Y1 AND T0.PaySlipType = 'WAGES'
        GROUP BY T0.ECode
    ) xx
    RIGHT JOIN (SELECT * FROM PayOEMP WHERE Grade = 'MILL-WORKMEN' AND Active = 'Y') xy
           ON xx.ECode = xy.ECode COLLATE utf8mb4_unicode_ci
    LEFT JOIN (
        SELECT T0.ECode, T0.EDate AS L_FNEDate,
               CONCAT(LEFT(MONTHNAME(T0.EDate), 3), ' @ ',
                      CAST(CAST(CASE WHEN T0.PF_Gross > 0
                                     THEN T0.PF_Gross / ((T0.Work_HR + T0.NS_HR) + T0.Holiday_HR + T0.STL_HR)
                                     ELSE 0 END AS DECIMAL(10,2)) * 8 AS CHAR(10))) AS L_WagesRate
        FROM paywages T0
        JOIN (SELECT ECode, MAX(EDate) AS MEDate FROM paywages
              WHERE Grade = 'MILL-WORKMEN' AND PaySlipType = 'WAGES' AND EDate >= :Y0 AND EDate <= :Y1
              GROUP BY ECode) T1
          ON T0.ECode = T1.ECode AND T0.EDate = T1.MEDate AND T0.PaySlipType = 'WAGES'
    ) Z ON xx.ECode = Z.ECode
    GROUP BY xy.ECode, xy.EName, xy.ESINo, xy.DeptCode, xy.DeptName, xy.OcpCode, xy.Designation,
             Z.L_FNEDate, Z.L_WagesRate
    ORDER BY xy.DeptCode, xy.ECode"""
    return fetch(db, sql, v)


# ---------- 40 / 41: last working date / details over the whole history ----------
# The views would have to be read over the whole history, so these read the indexed base tables instead: legacy
# ATTEN before the cut-over (one GROUP BY scan, ~10 s) and the web daily_attendance after it, mapped as vw_qm_atten
# maps it. The AttendanceReport joins (ODPT / Shift / OUNIT) are applied to the chosen row only.

CUTOVER = date(2026, 7, 1)
WEB_ATTEN = """
    FROM daily_attendance da
    JOIN hrms_ed_official_details o ON o.eb_id = da.eb_id AND o.active = 1
    WHERE da.branch_id = 87 AND da.is_active = 1 AND CAST(da.status_id AS UNSIGNED) = 3
      AND da.attendance_date >= :cut"""


def _report_joins(db):
    """AttendanceReport's inner joins: ODPT (dept, ocp) -> names, Shift SHIFTMSTID -> DES, OUNIT codes."""
    _, odpt = fetch(db, "SELECT DeptCode, OCPCode, DeptName, OCPName FROM ODPT", {})
    _, shifts = fetch(db, "SELECT SHIFTMSTID, DES FROM Shift", {})
    _, units = fetch(db, "SELECT UCode FROM OUNIT", {})
    return ({(_key(r[0]), _key(r[1])): (r[2], r[3]) for r in odpt}, {_key(r[0]): r[1] for r in shifts},
            {_key(r[0]) for r in units})


def _legacy_last(db, order_col: str, extra: str):
    """Per legacy employee, ATTEN's row with the highest <order_col> that passes AttendanceReport's joins:
    {ECode: (WDate, WShift, dept, ocp, work_type, Work_HR)}. One scan picks the top row; the few employees whose
    top row fails the joins are looked up again (emp_code is indexed) over the valid rows only."""
    names, main, units = _report_joins(db)
    v = {"cut": CUTOVER}
    pack = (f"CONCAT({'LPAD(a.ID, 12, 0)' if order_col == 'ID' else 'a.WDate'}, CHAR(9), a.WDate, CHAR(9), "
            "IFNULL(a.WShift, ''), CHAR(9), IFNULL(a.dept_code, ''), CHAR(9), IFNULL(a.ocp_code, ''), CHAR(9), "
            "IFNULL(a.work_type, ''), CHAR(9), IFNULL(a.Work_HR, 0), CHAR(9), IFNULL(a.WUnit, ''))")
    _, rows = fetch(db, f"SELECT a.emp_code, MAX({pack}) FROM ATTEN a WHERE a.WDate < :cut {extra} "
                        "GROUP BY a.emp_code", v)

    def ok(f):
        return (_key(f[2]), _key(f[3])) in names and _key(f[1]) in main and _key(f[6]) in units

    out, retry = {}, []
    for ec, packed in rows:
        f = packed.split("\t")[1:]
        (out.__setitem__(_key(ec), f) if ok(f) else retry.append(ec))
    for i in range(0, len(retry), 500):
        part = retry[i:i + 500]
        binds = {f"e{j}": e for j, e in enumerate(part)}
        _, rows = fetch(db, f"""
            SELECT a.emp_code, MAX({pack}) FROM ATTEN a
            JOIN ODPT d ON d.DeptCode = a.dept_code AND d.OCPCode = a.ocp_code
            JOIN Shift s ON s.SHIFTMSTID = a.WShift
            JOIN OUNIT u ON u.UCode = a.WUnit
            WHERE a.emp_code IN ({", ".join(":" + k for k in binds)}) AND a.WDate < :cut {extra}
            GROUP BY a.emp_code""", {**v, **binds})
        for ec, packed in rows:
            out[_key(ec)] = packed.split("\t")[1:]
    return {k: (date.fromisoformat(f[0][:10]), f[1], f[2], f[3], f[4], float(f[5])) for k, f in out.items()}


def run_last_working_date(db, values):
    last = {k: r[0] for k, r in _legacy_last(db, "WDate", "AND a.Work_HR > 0").items()}
    _, rows = fetch(db, f"""
        SELECT o.emp_code, MAX(da.attendance_date) {WEB_ATTEN}
          AND IFNULL(da.working_hours, 0) - IFNULL(da.idle_hours, 0) > 0
        GROUP BY o.emp_code""", {"cut": CUTOVER})
    for ec, md in rows:
        last[_key(ec)] = date.fromisoformat(md) if isinstance(md, str) else md
    _, emps = fetch(db, "SELECT ECode, EName FROM PayOEMP WHERE Grade = 'MILL-WORKMEN' ORDER BY ECode", {})
    return ["ECode", "EName", "MDate"], [[ec, en, last[_key(ec)]] for ec, en in emps if _key(ec) in last]


COLS_41 = ["Grade", "EGroup", "SubGroup", "WDate", "MainShift", "dept_code", "DeptName", "ocp_code", "OcpName",
           "ECode", "EName", "work_type", "Work_HR"]


def run_last_working_details(db, values):
    v = {"cut": CUTOVER}
    last = _legacy_last(db, "ID", "")  # ECode -> (WDate, WShift, dept, ocp, work_type, Work_HR); web rows win
    _, rows = fetch(db, f"""
        SELECT o.emp_code, da.attendance_date, IFNULL(sp.spell_code, ''), IFNULL(d.dept_code, ''),
               IFNULL(g.occu_code, ''),
               CASE da.attendance_type WHEN 'R' THEN 'DUTY' WHEN 'C' THEN 'VOUCHER' WHEN 'O' THEN 'OT'
                    ELSE IFNULL(da.attendance_type, '') END,
               IFNULL(da.working_hours, 0) - IFNULL(da.idle_hours, 0)
        FROM daily_attendance da
        JOIN hrms_ed_official_details o ON o.eb_id = da.eb_id AND o.active = 1
        LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = da.worked_department_id
        LEFT JOIN dept_mst d ON d.dept_id = sd.dept_id
        LEFT JOIN designation_mst g ON g.designation_id = da.worked_designation_id
        LEFT JOIN spell_mst sp ON sp.spell_id = da.spell_id
        WHERE da.daily_atten_id IN (
            SELECT x.id FROM (SELECT da.daily_atten_id AS id, ROW_NUMBER() OVER (
                                  PARTITION BY da.eb_id ORDER BY da.attendance_date DESC, da.daily_atten_id DESC) AS rn
                              {WEB_ATTEN}) x
            WHERE x.rn = 1)""", v)
    names, main, _ = _report_joins(db)
    for ec, wd, sh, dc, oc, wt, hr in rows:
        if (_key(dc), _key(oc)) in names and _key(sh) in main:  # else keep the legacy row
            last[_key(ec)] = (date.fromisoformat(wd) if isinstance(wd, str) else wd, sh, dc, oc, wt, hr)
    _, emps = fetch(db, "SELECT ECode, EName, Grade, EGroup, SubGroup FROM PayOEMP WHERE Grade = 'MILL-WORKMEN'", {})
    out = []
    for ec, en, gr, eg, sg in emps:
        r = last.get(_key(ec))
        if not r or (_key(r[2]), _key(r[3])) not in names or _key(r[1]) not in main:
            continue  # AttendanceReport's inner joins
        dn, on = names[(_key(r[2]), _key(r[3]))]
        out.append([gr, eg, sg, r[0], main[_key(r[1])], r[2], dn, r[3], on, ec, en, r[4], r[5]])
    out.sort(key=lambda r: (_key(r[5]), _key(r[7]), _key(r[9])))
    return COLS_41, out


# ---------- 60: Active Master Roll Working Head ----------

EGROUPS = ("PERMANENT", "SPACEL", "CASUAL", "EXT NPF VOUCHER", "RETIRE BADLI", "DEATH- RESIGN- LEFT", "T-1 DAY PF",
           "PF FROM DEC-11 NEW", "EX-T (P.F.) OLD", "EX-T 157 P.F.", "OLD LEARNER - 257 N.P.F.", "NPF", "LEARNER",
           "EXT NEW PF 2017", "LPF")


def _q60() -> str:
    def counts(p):  # per department: distinct employees per MILL-WORKMEN group, plus all grades (TOTAL)
        return ", ".join(
            [f"SUM(CASE WHEN Grade = 'MILL-WORKMEN' AND TRIM(EGroup) = '{i:02d} - {g}' THEN 1 ELSE 0 END) "
             f"AS `{p}_{g}`" for i, g in enumerate(EGROUPS, 1)] + [f"COUNT(*) AS {p}_TOTAL"])

    def zeros(p):
        return ", ".join([f"0 AS `{p}_{g}`" for g in EGROUPS] + [f"0 AS {p}_TOTAL"])

    outer = ", ".join(f"SUM(`{p}_{g}`) AS `{p}_{g}`" if g else f"SUM({p}_TOTAL) AS {p}_TOTAL"
                      for p in ("M", "W") for g in EGROUPS + ("",))
    return f"""
    SELECT DeptCode, DeptName, {outer}
    FROM (
        SELECT DeptCode, DeptName, {counts("M")}, {zeros("W")}
        FROM (SELECT T0.DeptCode, T0.DeptName, T1.Grade, T1.EGroup, T1.ECode, T1.EName
              FROM ODPT T0 LEFT JOIN PayOEMP T1 ON T0.DeptCode = T1.DeptCode
              WHERE T1.Grade = 'MILL-WORKMEN' AND T1.Active = 'Y'
              GROUP BY T0.DeptCode, T0.DeptName, T1.Grade, T1.EGroup, T1.ECode, T1.EName) A
        GROUP BY DeptCode, DeptName
        UNION ALL
        SELECT DeptCode, DeptName, {zeros("M")}, {counts("W")}
        FROM (SELECT T1.dept_code AS DeptCode, T1.DeptName, T1.Grade, T1.EGroup, T1.ECode, T1.EName
              FROM vw_qm_attendance_report T1
              WHERE T1.Work_HR > 0 AND T1.WDate = :WDate
              GROUP BY T1.dept_code, T1.DeptName, T1.Grade, T1.EGroup, T1.ECode, T1.EName) W
        GROUP BY DeptCode, DeptName
    ) X
    GROUP BY DeptCode, DeptName
    ORDER BY DeptCode"""


def _hands_params(d):
    return (Param("FromDate", "FromDate", "date", default=d, required=True),
            Param("ToDate", "ToDate", "date", default=d, required=True))


QUERIES: list[Query] = [
    Query(2, "Attendance Report Detailed", (
        Param("FromDate", "FromDate", "date", default="2020-10-01"),
        Param("ToDate", "To Date", "date", default="2020-10-01"),
        Param("Shift", "Shift", multi=True, options=SHIFT_LIST),
        Param("Spell", "Spell", multi=True, options="SELECT SHIFTMSTID, SHIFTMSTID AS Shift FROM Shift "
                                                    "GROUP BY SHIFTMSTID ORDER BY SHIFTMSTID"),
        Param("Unit", "Unit", multi=True, options="SELECT UCode, UName FROM OUNIT ORDER BY UCode"),
        Param("Grade", "Grade", multi=True,
              options="SELECT Grade, Grade AS EGrade FROM PayOEMP GROUP BY Grade ORDER BY Grade"),
        Param("EGroup", "EGroup", multi=True,
              options="SELECT EGroup, EGroup AS `Group` FROM PayOEMP GROUP BY EGroup ORDER BY EGroup"),
        Param("SubGroup", "SubGroup", multi=True,
              options="SELECT SubGroup, SubGroup AS `Group` FROM PayOEMP GROUP BY SubGroup ORDER BY SubGroup"),
        Param("ECode", "ECode [Manual]"),
        Param("WorkType", "WorkType", multi=True, options="SELECT WType, WType AS WorkType FROM WType ORDER BY SLNO"),
        Param("Department", "Department", multi=True,
              options="SELECT DeptCode, DeptName FROM ODPT GROUP BY DeptCode, DeptName ORDER BY DeptCode"),
        Param("Occupation", "Occupation", multi=True,
              options="SELECT OCPCode, OCPName FROM ODPT ORDER BY OCPCode"),
    ), note="The Unit filter works here; the legacy query ignored it (it tested the wrong parameter name).", sql="""
        SELECT T0.ECode, T0.EName, T0.Grade, T0.EGroup, T0.SubGroup, T0.WDate, T0.MainShift, T0.WShift, T0.WTime,
               T0.Work_HR, T0.GatePass_HR, T0.work_type, T0.dept_code, T0.DeptName, T0.ocp_code, T0.OcpName,
               T0.mch1_code, T0.mch2_code, T0.Job1_code, T0.UserID
        FROM vw_qm_attendance_report T0
        WHERE T0.WDate >= :FromDate AND T0.WDate <= :ToDate
          AND (:Shift__all = 1 OR T0.MainShift IN :Shift)
          AND (:Spell__all = 1 OR T0.WShift IN :Spell)
          AND (:Unit__all = 1 OR T0.Wunit IN :Unit)
          AND (:Grade__all = 1 OR T0.Grade IN :Grade)
          AND (:EGroup__all = 1 OR T0.EGroup IN :EGroup)
          AND (:SubGroup__all = 1 OR T0.SubGroup IN :SubGroup)
          AND (:WorkType__all = 1 OR T0.work_type IN :WorkType)
          AND (:Department__all = 1 OR T0.dept_code IN :Department)
          AND (:Occupation__all = 1 OR T0.ocp_code IN :Occupation)
          AND (T0.ECode = :ECode OR :ECode = '')
        ORDER BY T0.Grade, T0.EGroup, T0.SubGroup, T0.ECode"""),

    Query(8, "F/N Attendance Report", (
        Param("FromDate", "FromDate", "date", default="2021-03-01", required=True),
        Param("ToDate", "ToDate", "date", default="2021-03-15", required=True),
    ), run=run_wages_book, note=(
        "Rate comes from the attendance wage amounts, which only the legacy attendance process filled: it is 0 for "
        "days from 2026-07-01 (web attendance).")),

    Query(30, "Monthly Working Days As Per Attendance", YEAR, run=run_month_days_atten),

    Query(31, "Monthly Working Days As Per Wages", YEAR, run=run_month_days_wages),

    Query(40, "Last Working Date", run=run_last_working_date),

    Query(41, "Last Working Details", run=run_last_working_details, note=(
        "Legacy took each worker's attendance row with the highest ID; for web attendance (from 2026-07-01) it is "
        "the row of the latest date, and web rows count as later than every legacy row.")),

    Query(52, "001. Cat. / Dept. / Ocp. Wise / Work Type Hands", _hands_params("2024-04-01") + (
        Param("MainShift", "MainShift", default="A", required=True, options=SHIFT_LIST),), run=run_cat_ocp_hands),

    Query(53, "002. Cat. / Work Type / Dept. / Ocp. Wise Hands", _hands_params("2024-04-01") + (
        Param("MainShift", "MainShift", default="A", required=True, options=SHIFT_LIST),), run=run_cat_ocp_hands2),

    Query(54, "F/N Attendance Report-2", (
        Param("FromDate", "FromDate", "date", default="2024-05-01", required=True),
        Param("ToDate", "ToDate", "date", default="2024-05-15", required=True),
    ), sql="""
        WITH ar AS (  -- referenced several times, so MySQL materialises it once
            SELECT ECode, EName, Grade, work_type, WDate, MainShift, WShift, dept_code, DeptName, ocp_code, OcpName,
                   Work_HR
            FROM vw_qm_attendance_report WHERE WDate >= :FromDate AND WDate <= :ToDate
        ),
        lw AS (  -- the row the legacy TOP 1 ... Order by MainShift Desc, WShift Desc picks, per worker / day / type
            SELECT ECode, WDate, work_type, CONCAT(dept_code, ' - ', DeptName) AS Dept,
                   CONCAT(ocp_code, ' - ', OcpName) AS Ocp,
                   ROW_NUMBER() OVER (PARTITION BY ECode, WDate, work_type ORDER BY MainShift DESC, WShift DESC) AS rn
            FROM ar
        ),
        X1 AS (
            SELECT ECode, EName,
                   SUM(CASE WHEN work_type = 'DUTY' THEN Work_HR ELSE 0 END) AS DUTY,
                   SUM(CASE WHEN work_type = 'OT' THEN Work_HR ELSE 0 END) AS OT,
                   SUM(CASE WHEN work_type = 'VOUCHER' THEN Work_HR ELSE 0 END) AS VOUCHER,
                   SUM(CASE WHEN work_type NOT IN ('DUTY', 'OT', 'VOUCHER') THEN Work_HR ELSE 0 END) AS OTHER
            FROM ar GROUP BY ECode, EName
        ),
        X3 AS (SELECT ECode, work_type AS Work_Type, MAX(WDate) AS LWDate FROM ar
               WHERE Grade = 'MILL-WORKMEN' AND work_type = 'DUTY' GROUP BY ECode, work_type),
        X4 AS (SELECT ECode, work_type AS Work_Type, MAX(WDate) AS LWDate FROM ar
               WHERE Grade = 'MILL-WORKMEN' AND work_type = 'VOUCHER' GROUP BY ECode, work_type),
        X5 AS (SELECT ECode, work_type AS Work_Type, MAX(WDate) AS LWDate FROM ar
               WHERE Grade = 'OUTSIDER' AND work_type = 'VOUCHER' GROUP BY ECode, work_type)
        SELECT X2.Grade, X1.ECode, X1.EName, X1.DUTY, X1.OT, X1.VOUCHER, X1.OTHER, X1.HOLIDAY,
               (X1.DUTY + X1.OT + X1.VOUCHER + X1.OTHER + X1.HOLIDAY) AS TOTAL,
               CASE WHEN X2.Grade = 'MILL-WORKMEN' THEN IFNULL(L3.Dept, L4.Dept)
                    WHEN X2.Grade = 'OUTSIDER' THEN L5.Dept END AS LW_Dept,
               CASE WHEN X2.Grade = 'MILL-WORKMEN' THEN IFNULL(L3.Ocp, L4.Ocp)
                    WHEN X2.Grade = 'OUTSIDER' THEN L5.Ocp END AS LW_Ocp,
               X2.EGroup, X2.Active,
               CASE WHEN X2.Grade = 'MILL-WORKMEN' AND X3.Work_Type = 'DUTY' THEN X3.LWDate
                    WHEN X2.Grade = 'MILL-WORKMEN' AND X4.Work_Type = 'VOUCHER' THEN X4.LWDate
                    WHEN X2.Grade = 'OUTSIDER' THEN X5.LWDate
                    ELSE DATE('1900-01-01') END AS LWDate,
               X3.Work_Type AS MW_Duty, X4.Work_Type AS MW_VCH, X5.Work_Type AS OS_VCH
        FROM (SELECT X1.*, IFNULL(H.HOLIDAY, 0) AS HOLIDAY  -- PayWHoliday has no index: one grouped read
              FROM X1
              LEFT JOIN (SELECT h.ECode, COUNT(*) * 8 AS HOLIDAY FROM PayWHoliday h
                         WHERE h.Eligible = 'Y' AND h.HolidayDate >= :FromDate AND h.HolidayDate <= :ToDate
                         GROUP BY h.ECode) H ON H.ECode = X1.ECode COLLATE utf8mb4_unicode_ci) X1
        JOIN PayOEMP X2 ON X1.ECode = X2.ECode
        LEFT JOIN X3 ON X1.ECode = X3.ECode
        LEFT JOIN X4 ON X1.ECode = X4.ECode
        LEFT JOIN X5 ON X1.ECode = X5.ECode
        LEFT JOIN lw L3 ON L3.rn = 1 AND L3.ECode = X1.ECode AND L3.WDate = X3.LWDate AND L3.work_type = X3.Work_Type
        LEFT JOIN lw L4 ON L4.rn = 1 AND L4.ECode = X1.ECode AND L4.WDate = X4.LWDate AND L4.work_type = X4.Work_Type
        LEFT JOIN lw L5 ON L5.rn = 1 AND L5.ECode = X1.ECode AND L5.WDate = X5.LWDate AND L5.work_type = X5.Work_Type
        ORDER BY X2.EGroup, X1.ECode"""),

    Query(55, "003. Cat. / Work Type / Dept. Wise Hands", _hands_params("2024-06-19"), run=run_cat_dept_hands, note=(
        "Departments come from ODPT (nbjcl has no ODPTMAST), so departments without occupations (Security, STAFF, "
        "HO SALES ...), which always showed 0, are not listed.")),

    Query(60, "Active Master Roll Working Head", (
        Param("WDate", "WDate", "date", default="2026-06-09", required=True),), sql=_q60()),
]
