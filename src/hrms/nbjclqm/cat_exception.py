"""NBJCL Query Manager > Exception (legacy OQCN 3 "Exeption"). See core.py for the conventions."""

from src.hrms.nbjclqm.core import Param, Query

FROM_TO = (Param("FromDate", "FromDate", "date", required=True), Param("ToDate", "ToDate", "date", required=True))
HOURS = (Param("FromDate", "FromDate", "date", required=True), Param("ToDate", "ToDate", "date", required=True),
         Param("Hour", "Hour", default="8"))

QUERIES: list[Query] = [
    Query(10, "Emp. Wise Basic/DA", (Param("EffDate", "FNS Date", "date", required=True),), sql="""
        SELECT T0.ECode, T0.EName, IFNULL(w.FBasic, 0) AS Basic, IFNULL(d.DA_Amt, 0) AS DA
        FROM PayOEMP T0
        LEFT JOIN (SELECT emp_code, eb_id,  -- leavers too; the active record first
                          ROW_NUMBER() OVER (PARTITION BY emp_code ORDER BY active DESC, eb_id DESC) AS rn
                   FROM hrms_ed_official_details WHERE branch_id = 87) o ON o.emp_code = T0.ECode AND o.rn = 1
        LEFT JOIN (SELECT eb_id, FBasic, ROW_NUMBER() OVER (PARTITION BY eb_id ORDER BY EffDate DESC) AS rn
                   FROM PayOWagesRate WHERE EffDate <= :EffDate) w ON w.eb_id = o.eb_id AND w.rn = 1
        LEFT JOIN (SELECT eb_id, DA_Amt, ROW_NUMBER() OVER (PARTITION BY eb_id ORDER BY EffDate DESC) AS rn
                   FROM PayODARate WHERE EffDate <= :EffDate) d ON d.eb_id = o.eb_id AND d.rn = 1
        WHERE T0.Active = 'Y' AND T0.Grade = 'Mill-Workmen'
        ORDER BY T0.ECode"""),

    Query(20, "Gate Pass Without Reason", FROM_TO, note=(
        "Legacy kept gate-pass reasons in ATTEN_GP, which the web app does not have: a gate pass is listed when "
        "its attendance row has no remarks."), sql="""
        SELECT T0.ID, T0.entry_id AS Entry_ID, T0.WDate, T0.dept_code AS Dept_Code, T0.ocp_code AS Ocp_Code,
               T0.WShift, T0.work_type AS Work_Type, T0.emp_code AS Emp_Code, T0.Shift_HR, T0.Work_HR,
               T0.GatePass_HR, IFNULL(T0.Remarks, '') AS Reason
        FROM vw_qm_atten T0
        WHERE T0.WDate >= :FromDate AND T0.WDate <= :ToDate AND T0.GatePass_HR > 0
          AND IFNULL(T0.Remarks, '') = ''
        ORDER BY T0.WDate, T0.WShift, T0.dept_code, T0.emp_code"""),

    Query(43, "Working Extra Hours", HOURS, sql="""
        SELECT T0.WDate, T0.ECode, T0.EName, SUM(T0.Work_HR) AS Work_HR
        FROM vw_qm_attendance_report T0
        WHERE T0.WDate >= :FromDate AND T0.WDate <= :ToDate
        GROUP BY T0.WDate, T0.ECode, T0.EName
        HAVING SUM(T0.Work_HR) > CAST(:Hour AS SIGNED)
        ORDER BY T0.ECode, T0.EName, T0.WDate"""),

    Query(44, "Working Extra Hours Detailed", HOURS, sql="""
        SELECT T10.*, T11.WDate AS WDate_1, T11.ECode AS ECode_1, T11.EName AS EName_1, T11.Work_HR AS Work_HR_1
        FROM vw_qm_attendance_report T10
        JOIN (SELECT T0.WDate, T0.ECode, T0.EName, SUM(T0.Work_HR) AS Work_HR
              FROM vw_qm_attendance_report T0
              WHERE T0.WDate >= :FromDate AND T0.WDate <= :ToDate
              GROUP BY T0.WDate, T0.ECode, T0.EName
              HAVING SUM(T0.Work_HR) > CAST(:Hour AS SIGNED)) T11
          ON T10.WDate = T11.WDate AND T10.ECode = T11.ECode
        WHERE T10.WDate >= :FromDate AND T10.WDate <= :ToDate  -- each view reference needs its own date filter
        ORDER BY T10.ECode, T10.EName, T10.WDate, T10.MainShift, T10.WShift"""),
]
