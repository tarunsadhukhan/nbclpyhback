"""NBJCL Query Manager > Master Data (legacy OQCN 4 "Master Data"). See core.py for the conventions.

Worker rate tables PayOWagesRate / PayODARate carry eb_id in nbjcl (not ECode): a worker's ECode is its
hrms_ed_official_details.emp_code (branch 87, active). Staff rates PayOSAL stay on ECode. PayOEMP is
utf8mb4_unicode_ci, the hrms_* tables utf8mb4_0900_ai_ci, hence the COLLATE on the hrms side.
"""

from collections import OrderedDict

from src.hrms.nbjclqm.core import Param, Query, fetch

# ECode -> eb_id of the branch's workers (one eb_id per code, the active one first) and eb_id -> ECode
# (inactive official rows count too: rates of a worker who has left still belong to the code, as in legacy)
EB_OF_CODE = """(SELECT emp_code COLLATE utf8mb4_unicode_ci AS ECode,
                        COALESCE(MAX(CASE WHEN active = 1 THEN eb_id END), MAX(eb_id)) AS eb_id
                 FROM hrms_ed_official_details WHERE branch_id = :branch_id AND IFNULL(emp_code, '') <> ''
                 GROUP BY emp_code)"""
CODE_OF_EB = """(SELECT eb_id, MAX(emp_code) COLLATE utf8mb4_unicode_ci AS ECode
                 FROM hrms_ed_official_details WHERE branch_id = :branch_id AND IFNULL(emp_code, '') <> ''
                 GROUP BY eb_id)"""


def _pick(col: str) -> str:
    return f"SELECT {col}, {col} AS Value FROM PayOEMP GROUP BY {col} ORDER BY {col}"


def _da_rate_changed(db, v):
    """RPT_DA_RateChanged @FromDate, @ToDate, '': per worker, the DA amount of every DA effective date in the
    period, one column per date (dd/mm/yyyy, latest first), plus the worker's last DA (> 0) before ToDate."""
    _, dates = fetch(db, """SELECT DISTINCT EffDate FROM PayODARate
                            WHERE EffDate >= :FromDate AND EffDate <= :ToDate ORDER BY EffDate DESC""", v)
    heads = [d[0] for d in dates]  # ISO strings (core.cell)
    _, rows = fetch(db, f"""
        SELECT X.EffDate, X.ECode, X.EName, X.DA_Amt
        FROM (SELECT T0.EffDate, E0.ECode, E0.EName, T0.DA_Amt
              FROM PayODARate T0
              JOIN (SELECT eb_id, MAX(EffDate) AS MEDate FROM PayODARate
                    WHERE DA_Amt > 0 AND EffDate < :ToDate GROUP BY eb_id) T1
                ON T0.eb_id = T1.eb_id AND T0.EffDate = T1.MEDate
              JOIN {CODE_OF_EB} C ON C.eb_id = T0.eb_id
              JOIN PayOEMP E0 ON E0.ECode = C.ECode
              UNION ALL
              SELECT T0.EffDate, E0.ECode, E0.EName, T0.DA_Amt
              FROM PayODARate T0
              JOIN {CODE_OF_EB} C ON C.eb_id = T0.eb_id
              JOIN PayOEMP E0 ON E0.ECode = C.ECode
              WHERE T0.EffDate >= :FromDate AND T0.EffDate <= :ToDate) X
        GROUP BY X.EffDate, X.ECode, X.EName, X.DA_Amt""", v)
    out: OrderedDict = OrderedDict()
    for eff, ecode, ename, amt in sorted(rows, key=lambda r: (r[2] or "", r[1] or "")):
        line = out.setdefault((ecode, ename), {})
        if eff in heads:
            line[eff] = (line.get(eff) or 0) + (amt or 0)  # PIVOT SUM(DA_Amt)
    cols = ["ECode", "EName"] + [f"{h[8:10]}/{h[5:7]}/{h[:4]}" for h in heads]
    return cols, [[k[0], k[1]] + [line.get(h) for h in heads] for k, line in out.items()]


QUERIES: list[Query] = [
    Query(9, "Mill Workmen", (
        Param("Grade", "Grade", default="MILL-WORKMEN", options=_pick("Grade")),
        Param("EGroup", "EGroup", options=_pick("EGroup")),
        Param("SubGroup", "SubGroup", options=_pick("SubGroup")),
        Param("DoB", "Date of Birth"),
        Param("Active", "Active", options="SELECT Active, Active AS Value FROM PayOEMP GROUP BY Active"),
    ), sql="""
        SELECT *
        FROM PayOEMP T0
        WHERE (T0.Grade = :Grade OR :Grade = '')
          AND (T0.EGroup = :EGroup OR :EGroup = '')
          AND (T0.SubGroup = :SubGroup OR :SubGroup = '')
          AND (:DoB = '' OR DATE_FORMAT(T0.DoB, '%d/%m/%Y') = :DoB OR DATE_FORMAT(T0.DoB, '%Y-%m-%d') = :DoB)
          AND (T0.Active = :Active OR :Active = '')
        ORDER BY T0.Grade, T0.EGroup, T0.ECode"""),

    Query(57, "Staff Rate Master", (
        Param("EffDate", "EffDate", "date", "2024-12-31", required=True),
        Param("Location", "Location", default="FACTORY", required=True,
              options="SELECT DISTINCT Location, Location FROM PayOSAL ORDER BY Location"),
    ), sql="""
        SELECT E0.Location, E0.Grade, E0.EGroup, E0.DeptCode, E0.DeptName, E0.OcpCode, E0.Designation, T0.ECode,
               E0.EName, T0.BasicAmt, T0.BasicHR, T0.DAAmt, T0.DAHR, T0.HRA, T0.HRARate, T0.Gas, T0.GasAmt, T0.Coal,
               T0.CoalDays, T0.CoalRate, T0.Washing, T0.WashingAmt, T0.Conveyance, T0.ConveyanceAmt, T0.Mobile,
               T0.MobileAmt, T0.Fooding, T0.FoodingAmt, T0.Special, T0.SpecialAmt, T0.TA, T0.NightAllow, T0.OTAllow,
               T0.OTRate, T0.OTHR, T0.LTA, T0.`Leave`, T0.Bonus, T0.PF, T0.ESI, T0.PTax, T0.TDS, T0.ITAX, T0.HRD,
               T0.ELEC, T0.LIC, T0.LICAmt, T0.LIP, T0.LIPAmt, T0.EffDate, E0.Active
        FROM PayOSAL T0
        JOIN (SELECT ECode, Location, MAX(EffDate) AS MEDate FROM PayOSAL
              WHERE EffDate <= :EffDate AND Location = :Location GROUP BY ECode, Location) T1
          ON T0.ECode = T1.ECode AND T0.EffDate = T1.MEDate AND T0.Location = T1.Location
        LEFT JOIN PayOEMP E0 ON E0.ECode = T0.ECode COLLATE utf8mb4_unicode_ci
        ORDER BY E0.Location, E0.EGroup, E0.DeptCode, E0.EName"""),

    Query(42, "Worker DA Rate Changed", (
        Param("FromDate", "FromDate", "date", "2022-04-01", required=True),
        Param("ToDate", "ToDate", "date", "2023-03-31", required=True),
    ), run=_da_rate_changed),

    Query(51, "Worker Master - Rate [Per Day]", (Param("MinRate", "Min Rate", default="485", required=True),),
          sql=f"""
        WITH R0 AS (SELECT eb_id, FBasic, FBasic_HR, VBasic, VBasic_HR, DA_All, HRA, HRA_Rate, Quarter, HRD, ATDBNS,
                           FBas_EffDate
                    FROM (SELECT T0.*, T0.EffDate AS FBas_EffDate,
                                 RANK() OVER (PARTITION BY T0.eb_id ORDER BY T0.EffDate DESC) AS rk
                          FROM PayOWagesRate T0 WHERE T0.eb_id IS NOT NULL) x WHERE rk = 1),
             D0 AS (SELECT eb_id, DA_Amt, DA_HR, DA_EffDate
                    FROM (SELECT T0.eb_id, T0.DA_Amt, T0.DA_HR, T0.EffDate AS DA_EffDate,
                                 RANK() OVER (PARTITION BY T0.eb_id ORDER BY T0.EffDate DESC) AS rk
                          FROM PayODARate T0 WHERE T0.eb_id IS NOT NULL) x WHERE rk = 1),
             FN AS (SELECT ECode, MAX(EDate) AS EDate FROM paywages GROUP BY ECode),
             A0 AS (
            SELECT C.ECode, E0.EName, E0.Grade, E0.EGroup, E0.Active, R0.FBas_EffDate, R0.FBasic, R0.FBasic_HR,
                   D0.DA_EffDate, D0.DA_Amt, D0.DA_HR, R0.DA_All,
                   R0.HRA, R0.HRA_Rate, R0.Quarter, R0.HRD, R0.ATDBNS,
                   CASE WHEN R0.FBasic_HR > 0 THEN ROUND((R0.FBasic / R0.FBasic_HR) * 8.00, 3) ELSE 0.000 END
                       AS FBasicPerDay,
                   CASE WHEN D0.DA_HR > 0 AND R0.DA_All = 'Y' THEN ROUND((D0.DA_Amt / D0.DA_HR) * 8.00, 3)
                        ELSE 0.000 END AS DAPerDay
            FROM R0
            JOIN {CODE_OF_EB} C ON C.eb_id = R0.eb_id
            JOIN PayOEMP E0 ON E0.ECode = C.ECode
            LEFT JOIN D0 ON D0.eb_id = R0.eb_id
            WHERE E0.Grade = 'MILL-WORKMEN')
        SELECT A0.*, (A0.FBasicPerDay + A0.DAPerDay) AS PerDayRate, CAST(:MinRate AS SIGNED) AS MinRate,
               CASE WHEN CAST(:MinRate AS SIGNED) - (A0.FBasicPerDay + A0.DAPerDay) > 0
                    THEN CAST(:MinRate AS SIGNED) - (A0.FBasicPerDay + A0.DAPerDay) ELSE 0 END AS PerDay_ShortAmt,
               CASE WHEN CAST(:MinRate AS SIGNED) - (A0.FBasicPerDay + A0.DAPerDay) > 0
                    THEN ((CAST(:MinRate AS SIGNED) - (A0.FBasicPerDay + A0.DAPerDay)) / 8) * 208 ELSE 0 END
                   AS Add_Basic,
               IFNULL(DATE_FORMAT(FN.EDate, '%d/%m/%Y'), '') AS L_FNEDate
        FROM A0
        LEFT JOIN FN ON FN.ECode = A0.ECode
        WHERE A0.Active = 'Y'
        ORDER BY A0.EGroup, A0.ECode"""),

    Query(39, "Worker Rate Master", (
        Param("FromDate", "FromDate", "date", "2023-01-01", required=True),
        Param("ToDate", "ToDate", "date", "2023-01-15", required=True),
    ), sql=f"""
        WITH WK AS (SELECT A.ECode FROM vw_qm_attendance_report A
                    WHERE A.WDate >= :FromDate AND A.WDate <= :ToDate AND A.Work_HR > 0 GROUP BY A.ECode),
             T2 AS (SELECT * FROM (SELECT W.*, RANK() OVER (PARTITION BY W.eb_id ORDER BY W.EffDate DESC) AS rk
                                   FROM PayOWagesRate W WHERE W.eb_id IS NOT NULL AND W.EffDate <= :ToDate) x
                    WHERE rk = 1),
             DA AS (SELECT eb_id, DA_Amt FROM (
                        SELECT D.eb_id, D.DA_Amt,
                               ROW_NUMBER() OVER (PARTITION BY D.eb_id ORDER BY D.EffDate DESC, D.DocEntry DESC) AS rn
                        FROM PayODARate D WHERE D.eb_id IS NOT NULL) x WHERE rn = 1)
        SELECT T0.ECode, T0.EName, T0.DeptCode, T0.DeptName, T0.Grade, T0.EGroup, T0.SubGroup, T0.DoB, T0.DoJ,
               T0.Active, T2.RateType, T2.FBasic, T2.FBasic_HR, T2.Basic, T2.Basic_HR, T2.FBasicInc, T2.FBasicInc_HR,
               T2.DA_All,
               CASE WHEN T2.DA_All = 'Y' THEN IFNULL(DA.DA_Amt, 0) ELSE 0 END AS DA_Rate,
               T2.ATDBNS, T2.HRA, T2.HRD, T2.Quarter, T2.Spl_All, T2.Gas, T2.Clean, T2.Convence, T2.Mobile,
               T2.Tiffin, T2.PF, T2.ESI, T2.PTax
        FROM WK
        JOIN PayOEMP T0 ON T0.ECode = WK.ECode
        LEFT JOIN {EB_OF_CODE} C ON C.ECode = T0.ECode
        LEFT JOIN T2 ON T2.eb_id = C.eb_id
        LEFT JOIN DA ON DA.eb_id = C.eb_id
        ORDER BY T0.ECode"""),
]
