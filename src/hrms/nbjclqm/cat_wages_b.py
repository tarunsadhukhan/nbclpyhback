"""NBJCL Query Manager > Wages, part B (combined in cat_wages.py). See core.py for the conventions.

paywages is scoped to the branch's legacy CompCode / Location; paywagesot and PayM_AdjHR are keyed by eb_id in
nbjcl, so they reach the legacy ECode through hrms_ed_official_details (branch 87). Attendance is read through
vw_qm_atten / vw_qm_attendance_report. paywages / PayOPWG are utf8mb4_unicode_ci, PayOEMP and the attendance
views utf8mb4_0900_ai_ci: cross joins add COLLATE utf8mb4_unicode_ci.
"""

from src.hrms.nbjclqm.core import Param, Query, fetch  # noqa: F401

UCI = "COLLATE utf8mb4_unicode_ci"


def _from_to(f: str, t: str, ftext: str = "FromDate", ttext: str = "ToDate") -> tuple[Param, ...]:
    return (Param("FromDate", ftext, "date", f, required=True), Param("ToDate", ttext, "date", t, required=True))


def _start_end(s: str, e: str) -> tuple[Param, ...]:
    return (Param("StartDate", "StartDate", "date", s, required=True),
            Param("EndDate", "EndDate", "date", e, required=True))


# last attendance (dept/ocp and shift) of each worker in StartDate..EndDate: legacy TOP 1 ... ORDER BY WDate DESC
_LAST_WRK = f"""
    LEFT JOIN (SELECT a.emp_code {UCI} AS emp_code, CONCAT(a.dept_code, '/', a.ocp_code) AS LastWRK_Dept,
                      a.WShift AS LastWRK_Sft,
                      ROW_NUMBER() OVER (PARTITION BY a.emp_code ORDER BY a.WDate DESC, a.WShift DESC) AS rn
               FROM vw_qm_atten a
               WHERE a.WDate >= :StartDate AND a.WDate <= :EndDate) L ON L.emp_code = T0.ECode AND L.rn = 1
    LEFT JOIN hrms_ed_official_details o ON o.emp_code {UCI} = T0.ECode AND o.branch_id = 87 AND o.active = 1
    LEFT JOIN (SELECT eb_id, SUM(Adj_HR) AS Adj_HR FROM PayM_AdjHR WHERE FNEDate = :EndDate GROUP BY eb_id) J
           ON J.eb_id = o.eb_id"""

_WAGES_COLS = """
    T0.WYear, T0.WMonth, T0.WDay, T0.PCode, T0.EDate, T0.ECode, T0.EName, T0.Grade, T0.EGroup, T0.DoJ, T0.RestDay,
    T0.SrlNo, T0.SlNo, T0.Work_HR, IFNULL(J.Adj_HR, 0) AS AdjHR,
    T0.GP_HR, T0.Holiday_HR, T0.STL_HR, T0.NS_HR, {ot_hr}T0.Lost_HR, T0.LayOff_HR, T0.ESILeave_HR,
    T0.OFBasic, T0.OFBasic_HR, T0.FBasic_Rate, T0.FBasic_Amt, T0.OVBasic, T0.OVBasic_HR, T0.VBasic_Rate, T0.VBasic_Amt,
    T0.ODA_All, T0.DA_Rate, T0.DA_Amt, T0.ONS_All, T0.NS_Amt, T0.Holiday_Amt,
    T0.STL_Amt, T0.LostHR_Amt, T0.LayOffHR_Amt, T0.OOT_All, {ot_amt}
    T0.OBeamChange_All, T0.BeamChange_Amt, T0.PFEarnAdj, T0.NPFEarnAdj, T0.MiscEarn, T0.AdjBasic, T0.Increment,
    T0.OIncentive, T0.Incentive_Amt, T0.OExtra_All, T0.Extra_Amt, T0.OOil_All, T0.Oil_Amt, T0.Atten_Amt,
    T0.PF_Gross, T0.HRA_Gross, T0.OHRA_All, T0.HRA_Amt, T0.ESI_Gross, T0.PTax_Gross, T0.Pension_Gross, T0.Wages_Gross,
    T0.OPF, T0.PFEmployee, T0.OESI, T0.ESI_Amt, T0.OPTax, T0.PTax_Amt,
    T0.OLWF, T0.LWF_Amt, T0.STLAdv, T0.OQuarter, T0.HRDeduction, T0.UTHWAdv, T0.PFLoanCap, T0.PFLoanInt, T0.Advance,
    T0.SplAdvance, T0.Electricity,
    T0.TotalDeduction, T0.BF, T0.NetPay, T0.CF, T0.ROff, T0.NetPayable AS NetPAyable,
    T0.Pension, T0.COC,
    T0.FPF_Pension, T0.PF_Employer, T0.YTD_Days, T0.YTD_PFGross AS YTD_PFC,
    T0.YTD_LoanAmt, T0.YTD_IntAmt"""

# paywagesot per legacy ECode of one fortnight
_OT_BY_ECODE = f"""
    SELECT o2.emp_code {UCI} AS ECode, SUM(x.Work_HR) AS Work_HR, SUM(x.Rate) AS Rate, SUM(x.Amount) AS Amount,
           SUM(x.ESIAmt) AS ESIAmt, SUM(x.ROff) AS ROff, SUM(x.PayableAmt) AS PayableAmt
    FROM paywagesot x JOIN hrms_ed_official_details o2 ON o2.eb_id = x.eb_id
    WHERE x.FNEDate = {{fne}}
    GROUP BY o2.emp_code"""


# legacy F/N Dept/Shift Wise Hands: the correlated AttendanceReport sub-selects cover exactly the group's own rows,
# so they are conditional sums here
def _hands(detail: bool) -> str:
    emp = "T1.ECode, T1.EName, " if detail else ""
    return f"""
        SELECT T1.dept_code AS Dept_Code, T1.DeptName, T1.WShift, {emp}SUM(T1.Shift_HR) AS `Shift HR`,
               IFNULL(SUM(T1.GatePass_HR), 0) AS `G/P HR`,
               IFNULL(SUM(CASE WHEN T1.work_type = 'DUTY' THEN T1.Work_HR ELSE 0 END), 0) AS `Work HR`,
               IFNULL(SUM(CASE WHEN T1.work_type = 'DUTY' AND T1.WShift = 'C' THEN T1.Work_HR ELSE 0 END), 0)
                   AS `N/S HR`,
               IFNULL(SUM(CASE WHEN T1.work_type = 'OT' THEN T1.Work_HR ELSE 0 END), 0) AS `OT HR`
        FROM vw_qm_attendance_report T1
        WHERE T1.work_type IN ('DUTY', 'OT') AND T1.Grade <> 'OUTSIDER'
          AND T1.WDate >= :FromDate AND T1.WDate <= :ToDate
        GROUP BY T1.dept_code, T1.DeptName, T1.WShift{", T1.ECode, T1.EName" if detail else ""}
        ORDER BY T1.dept_code, T1.WShift{", T1.ECode" if detail else ""}"""


QUERIES: list[Query] = [
    Query(19, "01 - Worker Basic Rate = 0", _from_to("2021-07-16", "2021-07-31", "FromDate", "Todate"), sql="""
        SELECT T0.ECode, T0.EName, T0.Grade, T0.EGroup, T0.SubGroup
        FROM PayOEMP T0
        LEFT JOIN hrms_ed_official_details o ON o.emp_code = T0.ECode AND o.branch_id = 87 AND o.active = 1
        WHERE T0.Active = 'Y' AND T0.Grade = 'MILL-WORKMEN'
          AND NOT EXISTS (SELECT 1 FROM PayOWagesRate w WHERE w.eb_id = o.eb_id)
          AND T0.ECode IN (SELECT a.emp_code FROM vw_qm_atten a WHERE a.WDate >= :FromDate AND a.WDate <= :ToDate)"""),

    # legacy cross join kept: each bill row is repeated for every paywages fortnight of the worker up to FNEDate
    Query(46, "02 - Elec. Meter Bal.", (Param("FNEDate", "FNEDate", "date", "2023-05-31", required=True),), note=(
        "Electricity bills are read from the legacy bill table, which has no bills after 31-08-2026; bills entered "
        "in the web Electric Data page are not included."), sql=f"""
        SELECT :FNEDate AS FNEDate, T0.ECode, IFNULL(E0.EName, '') AS EName, SUM(T0.TotalAmt) AS ElecAmt,
               SUM(IFNULL(T1.Electricity, 0)) AS RcvAmt,
               SUM(T0.TotalAmt) - SUM(IFNULL(T1.Electricity, 0)) AS BalAmt,
               MAX(IFNULL(T1.EDate, DATE('1900-01-01'))) AS LastFNE
        FROM PayM_Elec T0
        LEFT JOIN PayOEMP E0 ON E0.ECode {UCI} = T0.ECode {UCI}
        LEFT JOIN paywages T1 ON T1.ECode {UCI} = T0.ECode {UCI}
        WHERE T0.EDate <= :FNEDate AND IFNULL(T1.EDate, DATE('1900-01-01')) <= :FNEDate
        GROUP BY T0.ECode, E0.EName
        ORDER BY T0.ECode, E0.EName"""),

    Query(13, "Bank Sheet", (Param("EDate", "EDate", "date", "2021-04-15", required=True),), sql=f"""
        SELECT * FROM (
            SELECT T0.ECode, T0.EName, T0.BankName, T0.IFSC, T0.AccNo,
                   T1.NetPayable + IFNULL(OT.PayableAmt, 0) AS NetPayable,
                   T1.NetPayable AS WagesAmt, IFNULL(OT.PayableAmt, 0) AS OTAmt
            FROM PayOEMP T0
            JOIN paywages T1 ON T1.ECode = T0.ECode {UCI}
            LEFT JOIN ({_OT_BY_ECODE.format(fne=":EDate")}) OT ON OT.ECode = T0.ECode {UCI}
            WHERE T0.Grade = 'MILL-WORKMEN' AND T1.EDate = :EDate
              AND T1.CompCode = :CompCode AND T1.Location = :Location
        ) x
        WHERE NetPayable > 0
        ORDER BY ECode"""),

    Query(21, "Daily Provisional Wages - Summary", _from_to("2021-08-15", "2021-08-31"), sql="""
        SELECT CompCode, Location, EffDate, DeptCode, DeptName,
               SUM(Shift_HR) AS Shift_HR, SUM(Work_HR) AS Work_HR, SUM(PaidAmt) AS PaidAmt
        FROM PayOPWG
        WHERE EffDate >= :FromDate AND EffDate <= :ToDate
        GROUP BY CompCode, Location, EffDate, DeptCode, DeptName
        ORDER BY EffDate, DeptCode"""),

    Query(3, "Dept. Wise Payment [VOUCHER]", _from_to("2021-01-01", "2021-01-01"), sql="""
        SELECT EffDate, WShift, DeptCode, DeptName, COUNT(*) AS Hands, SUM(PaidAmt) AS PaidAmt
        FROM PayOPWG
        WHERE EffDate >= :FromDate AND EffDate <= :ToDate
        GROUP BY EffDate, WShift, DeptCode, DeptName
        ORDER BY EffDate, WShift, DeptCode"""),

    Query(11, "Dept/Ocp/Cat/Emp/Work HR", _from_to("2021-03-16", "2021-03-31", "FNS Date", "FNE Date"), sql="""
        SELECT dept_code AS Dept_Code, DeptName, ocp_code AS Ocp_Code, OcpName, EGroup, ECode, EName,
               SUM(Work_HR) AS Work_HR
        FROM vw_qm_attendance_report
        WHERE WDate >= :FromDate AND WDate <= :ToDate
        GROUP BY dept_code, DeptName, ocp_code, OcpName, EGroup, ECode, EName
        ORDER BY dept_code, ocp_code, EGroup, ECode, EName"""),

    Query(14, "F/N OT Wages Check List - Detail",
          (Param("FNSDate", "FNSDate", "date", "2021-05-01", required=True),
           Param("FNEDate", "FNEDate", "date", "2021-05-15", required=True)), sql=f"""
        SELECT o.emp_code AS Ecode, T1.EName, T0.Work_HR AS Work_Hr, T0.Rate,
               T0.Amount, T0.ESIAmt, T0.ROff, T0.PayableAmt,
               IFNULL(N.NSHrs, 0) AS NSHrs
        FROM paywagesot T0
        JOIN hrms_ed_official_details o ON o.eb_id = T0.eb_id
        JOIN PayOEMP T1 ON T1.ECode = o.emp_code
        LEFT JOIN (SELECT a.emp_code, SUM(a.Night_HR) AS NSHrs FROM vw_qm_atten a
                   WHERE a.WDate >= :FNSDate AND a.WDate <= :FNEDate AND a.work_type = 'OT'
                   GROUP BY a.emp_code) N ON N.emp_code = o.emp_code
        WHERE T0.FNEDate = :FNEDate
        ORDER BY o.emp_code"""),

    Query(4, "F/N Wages Check List - Detail", _start_end("2021-05-01", "2021-05-15"), sql=f"""
        SELECT IFNULL(L.LastWRK_Dept, '') AS LastWRK_Dept, IFNULL(L.LastWRK_Sft, '') AS LastWRK_Sft,
               {_WAGES_COLS.format(ot_hr="T0.OT_HR, ", ot_amt="T0.OT_Amt,")}
        FROM paywages T0
        {_LAST_WRK}
        WHERE T0.EDate = :EndDate AND T0.Grade = 'Mill-Workmen' AND T0.PCode LIKE 'P%'
          AND T0.CompCode = :CompCode AND T0.Location = :Location
        ORDER BY T0.SrlNo"""),

    Query(45, "F/N Wages Check List - Detail [With OT]", _start_end("2021-05-01", "2021-05-15"), sql=f"""
        SELECT IFNULL(L.LastWRK_Dept, '') AS LastWRK_Dept, IFNULL(L.LastWRK_Sft, '') AS LastWRK_Sft,
               {_WAGES_COLS.format(ot_hr="", ot_amt="")},
               IFNULL(OT.Work_HR, 0) AS OT_Work_HR, IFNULL(OT.Rate, 0) AS OT_Rate, IFNULL(OT.Amount, 0) AS OT_Amount,
               IFNULL(OT.ESIAmt, 0) AS OT_ESIAmt, IFNULL(OT.ROff, 0) AS OT_ROff,
               IFNULL(OT.PayableAmt, 0) AS OT_PayableAmt,
               T0.ESI_Amt + IFNULL(OT.ESIAmt, 0) AS TotalESIAmt,
               T0.NetPayable + IFNULL(OT.PayableAmt, 0) AS TotalPayableAmt
        FROM paywages T0
        {_LAST_WRK}
        LEFT JOIN ({_OT_BY_ECODE.format(fne=":EndDate")}) OT ON OT.ECode = T0.ECode
        WHERE T0.EDate = :EndDate AND T0.Grade = 'Mill-Workmen' AND T0.PCode LIKE 'P%'
          AND T0.CompCode = :CompCode AND T0.Location = :Location
        ORDER BY T0.SrlNo"""),

    Query(5, "F/N Wages Check List - Summary", (Param("EndDate", "EndDate", "date", "2021-01-31", required=True),),
          sql="""
        SELECT PCode, EDate, Grade, EGroup, COUNT(*) AS Hands,
               SUM(Work_HR) AS Work_HR, SUM(GP_HR) AS GP_HR, SUM(Holiday_HR) AS Holiday_HR, SUM(STL_HR) AS STL_HR,
               SUM(NS_HR) AS NS_HR, SUM(OT_HR) AS OT_HR, SUM(Lost_HR) AS Lost_HR, SUM(LayOff_HR) AS LayOff_HR,
               SUM(FBasic_Amt) AS FBasic_Amt, SUM(VBasic_Amt) AS VBasic_Amt,
               SUM(DA_Amt) AS DA_Amt, SUM(NS_Amt) AS NS_Amt, SUM(Holiday_Amt) AS Holiday_Amt,
               SUM(STL_Amt) AS STL_Amt, SUM(LostHR_Amt) AS LostHR_Amt, SUM(LayOffHR_Amt) AS LayOffHR_Amt,
               SUM(OT_Amt) AS OT_Amt,
               SUM(BeamChange_Amt) AS BeamChange_Amt, SUM(PFEarnAdj) AS PFEarnAdj, SUM(MiscEarn) AS MiscEarn,
               SUM(AdjBasic) AS AdjBasic, SUM(Increment) AS Increment,
               SUM(Incentive_Amt) AS Incentive_Amt, SUM(Extra_Amt) AS Extra_Amt, SUM(Oil_Amt) AS Oil_Amt,
               SUM(PF_Gross) AS PF_Gross, SUM(HRA_Gross) AS HRA_Gross,
               SUM(HRA_Amt) AS HRA_Amt, SUM(ESI_Gross) AS ESI_Gross, SUM(PTax_Amt) AS PTax_Gross,
               SUM(Pension_Gross) AS Pension_Gross, SUM(Wages_Gross) AS Wages_Gross,
               SUM(PFEmployee) AS PFEmployee, SUM(ESI_Amt) AS ESI_Amt, SUM(PTax_Amt) AS PTax_Amt,
               SUM(LWF_Amt) AS LWF_Amt, SUM(STLAdv) AS STLAdv, SUM(HRDeduction) AS HRDeduction,
               SUM(UTHWAdv) AS UTHWAdv, SUM(PFLoanCap) AS PFLoanCap, SUM(PFLoanInt) AS PFLoanInt,
               SUM(Advance) AS Advance, SUM(SplAdvance) AS SplAdvance, SUM(Electricity) AS Electricity,
               SUM(TotalDeduction) AS TotalDeduction, SUM(BF) AS BF, SUM(NetPay) AS NetPay, SUM(ROff) AS ROff,
               SUM(NetPayable) AS NetPayable, SUM(CF) AS CF,
               SUM(FPF_Pension) AS FPF_Pension, SUM(PF_Employer) AS PF_Employer, SUM(YTD_Days) AS YTD_Days,
               SUM(YTD_PFGross) AS YTD_PFGross
        FROM paywages
        WHERE EDate = :EndDate AND Grade <> 'OUTSIDER' AND CompCode = :CompCode
        GROUP BY PCode, EDate, Grade, EGroup
        ORDER BY PCode, EDate, Grade, EGroup"""),

    Query(6, "F/N Wages Dept/Shift Wise Hands - Detail", _from_to("2021-01-16", "2021-01-31"), sql=_hands(True)),

    Query(7, "F/N Wages Dept/Shift Wise Hands - Summary", _from_to("2021-01-16", "2021-01-31"), sql=_hands(False)),
]
