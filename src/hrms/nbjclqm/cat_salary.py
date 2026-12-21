"""NBJCL Query Manager > Salary (legacy OQCN 6). See core.py for the conventions.

Staff rows stay keyed by the legacy ECode (PaySalary / PayOSAL / PayOEMP / paywages).
"""

from src.hrms.nbjclqm.core import Param, Query

LOCATION = Param("Location", "Location", default="FACTORY", required=True)

QUERIES: list[Query] = [
    Query(37, "Advance/Deduction Transaction", (Param("ToDate", "ToDate", "date", "2022-07-31", required=True),
                                                Param("ECode", "ECode", default="250147", required=True)), sql="""
        SELECT ECode, EName, LoanType, LoanDate, LoanAmt
        FROM payoloan WHERE LoanDate > '2021-03-31' AND DocStatus = 'OPEN' AND LoanType = 'ADVANCE'
          AND LoanDate <= :ToDate AND ECode = :ECode
        UNION
        SELECT ECode, EName, 'ADJ', ToDate, -1 * RepayCapital
        FROM payloanadjust WHERE FromDate > '2021-03-31' AND LoanType = 'ADVANCE'
          AND ToDate <= :ToDate AND ECode = :ECode
        UNION
        SELECT ECode, EName, 'DED', EDate, -1 * Advance
        FROM paywages WHERE EDate > '2021-03-31' AND Advance > 0
          AND EDate <= :ToDate AND ECode = :ECode
        ORDER BY LoanDate"""),

    Query(15, "Bank Sheet - Staff", (Param("EDate", "EDate", "date", "2021-04-30", required=True),), sql="""
        SELECT T0.ECode, T0.EName, T0.BankName, T0.IFSC, T0.AccNo, T1.NetPayable, T0.Grade, T0.SubGroup
        FROM PayOEMP T0 INNER JOIN paywages T1 ON T0.ECode COLLATE utf8mb4_unicode_ci = T1.ECode
        WHERE T0.Grade = 'STAFF' AND T1.EDate = :EDate AND T1.NetPayable > 0
        ORDER BY T0.Grade, T0.SubGroup, T0.ECode"""),

    Query(16, "Pay Register", (Param("ToDate", "EDate", "date", "2021-04-30", required=True), LOCATION), sql="""
        SELECT T0.Grade, T0.SubGroup, T0.EGroup, T0.DeptCode, T0.DeptName, T0.ECode, T0.EName,
          T1.Work_Day AS PayableDays,
          IFNULL((SELECT SUM(Present) FROM PaySalary S WHERE S.PCode = T1.PCode AND S.ECode = T1.ECode), 0) AS PDay,
          IFNULL((SELECT SUM(FHDays) FROM PaySalary S WHERE S.PCode = T1.PCode AND S.ECode = T1.ECode), 0) AS FHDay,
          IFNULL((SELECT SUM(CL) FROM PaySalary S WHERE S.PCode = T1.PCode AND S.ECode = T1.ECode), 0) AS CLDay,
          IFNULL((SELECT SUM(PL) FROM PaySalary S WHERE S.PCode = T1.PCode AND S.ECode = T1.ECode), 0) AS PlDay,
          T1.NS_HR, T1.OT_HR, T1.OFBasic, T1.FBasic_Amt AS FBASIC_AMT, T1.ODA_Rate, T1.DA_Amt AS DA_AMT,
          T1.NS_Amt AS NS_AMT, T1.PFEarnAdj AS PFEarnADJ, T1.PF_Gross AS PF_GROSS,
          T1.Spl_All_Amt, T1.HRA_Amt AS HRA_AMT, T1.OT_Amt AS OT_AMT, T1.NPFEarnAdj AS NPFEarnADJ, T1.MiscEarn,
          0 AS TA_AMT, T1.Gas_All_Amt AS GAS_All_Amt, T1.Coal_All_Amt, T1.Washing_Amt, T1.Conv_Amt AS CONV_AMT,
          T1.Mobile_Amt, T1.Tiffin_Amt, T1.LTAAmt, T1.Wages_Gross AS GROSS_SAL,
          T1.PFEmployee, T1.ESI_Amt, T1.PTax_Amt AS PTAX_Amt, T1.ITaxAmt AS ITAXAmt, T1.PFLoanCap AS PFLOANCap,
          T1.PFLoanInt AS PFLOANInt, T1.Advance AS ADVANCE, T1.SplAdvance AS SPLADVANCE, 0 AS SAL_ADV,
          T1.Electricity, T1.LIC, T1.LIP, T1.TotalDeduction, T1.ROff AS ROFF, T1.NetPayable AS NETPayable
        FROM PayOEMP T0 INNER JOIN paywages T1 ON T0.ECode COLLATE utf8mb4_unicode_ci = T1.ECode
        WHERE T0.CompCode = :CompCode AND T0.Location = :Location AND T1.EDate = :ToDate AND T0.Grade = 'STAFF'
        ORDER BY T0.Grade, T0.SubGroup, T0.DeptCode, T0.ECode"""),

    Query(12, "Salary Checklist", (Param("EDate", "EDate", "date", "2021-04-30", required=True), LOCATION), sql="""
        SELECT T0.Location, T0.SubGroup, T0.PCode, T0.EDate, T0.ECode, T0.EName, T0.EGroup, T0.TotalDays,
          T0.Work_Day AS PayableDay, T0.OT_HR, T0.NS_HR,
          IFNULL((SELECT SUM(Present) FROM PaySalary S WHERE S.PCode = T0.PCode AND S.ECode = T0.ECode), 0) AS PDay,
          IFNULL((SELECT SUM(FHDays) FROM PaySalary S WHERE S.PCode = T0.PCode AND S.ECode = T0.ECode), 0) AS FHDay,
          IFNULL((SELECT SUM(CL) FROM PaySalary S WHERE S.PCode = T0.PCode AND S.ECode = T0.ECode), 0) AS CLDay,
          IFNULL((SELECT SUM(PL) FROM PaySalary S WHERE S.PCode = T0.PCode AND S.ECode = T0.ECode), 0) AS PlDay,
          T0.OFBasic, T0.FBasic_Amt, T0.ODA_Rate, T0.DA_Amt, T0.NS_Amt,
          IFNULL((SELECT OTRate / OTHR FROM PayOSAL O WHERE O.OTHR > 0 AND O.EffDate <= T0.EDate AND O.ECode = T0.ECode
                  ORDER BY O.EffDate DESC LIMIT 1), 0) AS OT_Rate,
          T0.OT_Amt, T0.PF_Gross, T0.PFEarnAdj, T0.NPFEarnAdj, T0.MiscEarn,
          T0.HRA_Amt, T0.Spl_All_Amt, T0.TA_Amt, T0.Gas_All_Amt, T0.Coal_All_Amt, T0.Washing_Amt, T0.Conv_Amt,
          T0.Mobile_Amt, T0.Tiffin_Amt, T0.LTAAmt, T0.Wages_Gross AS Sal_Gross,
          T0.PFEmployee, T0.ESI_Amt, T0.PTax_Amt, T0.ITaxAmt, T0.PFLoanCap, T0.PFLoanInt, T0.Advance, T0.SplAdvance,
          T0.Electricity, T0.LIC, T0.LIP, T0.LWF_Amt,
          T0.OtherDeduction, T0.TotalDeduction, T0.BF, T0.CF, T0.NetPay, T0.ROff, T0.NetPayable,
          T0.Pension, T0.COC,
          T0.FPF_Pension, T0.PF_Employer, T0.YTD_Days, T0.YTD_PFGross AS YTD_PFC,
          T0.YTD_LoanAmt, T0.YTD_IntAmt
        FROM paywages T0
        WHERE LEFT(T0.PCode, 1) = 'S' AND T0.Location = :Location AND T0.EDate = :EDate
        ORDER BY T0.Location, T0.SubGroup, T0.EGroup, T0.ECode"""),

    Query(56, "Staff Bonus Earning Statement [ FINAL ]",
          (Param("FYear", "FYear", default="2023 - 2024", required=True,
                 options="SELECT PB, PB FROM PayBonusProcessed_Staff GROUP BY PB ORDER BY PB DESC"),),
          sql="SELECT * FROM PayBonusProcessed_Staff WHERE PB = :FYear"),
]
