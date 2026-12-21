"""NBJCL Query Manager > Gratuity (legacy OQCN 8 "GRATUITY"). See core.py for the conventions.

PayGratOGratuity / PayGratOSTL / PayGrat_Voucher are the legacy tables copied into nbjcl with the same columns
(dbqueries/migrations/migrate_gratuity_nbjcl.py, CompCode NJB only) and kept by the web Gratuity screens.
"""

from src.hrms.nbjclqm.core import Param, Query

QUERIES: list[Query] = [
    Query(47, "Eligible Retired Amt", sql="""
        SELECT ECode, EName, DoB, DoJ, DoP, DoL, TENo, TEDate, TEReason, FinalMaxApplicableYrs, FinalNonEligibleYrs,
               FinalNoOfApplicableYrs, WagesRate, GratuityAmt, FinalGratuityAmt, LCSAAmt, Advance, NetAmt,
               FinalNetAmt, SettledYrs, SettledAmt
        FROM PayGratOGratuity
        WHERE NetAmt > 0 AND TEReason = 'RETIRED'"""),

    Query(59, "GRATUITY PAID LIST", (Param("FromDate", "FromDate", "date", "2025-04-01", required=True),
                                     Param("ToDate", "ToDate", "date", "2026-03-31", required=True)), note=(
        "Legacy had no company filter and also listed the other company's (WIL) vouchers; this lists NJB only."),
          sql="""
        SELECT T0.LineID, T0.ECode, '' AS RecNo, T0.EName,
               IFNULL((SELECT E.DeptCode FROM PayOEMP E WHERE E.ECode = T0.ECode LIMIT 1), '') AS DeptCode,
               IFNULL((SELECT E.DeptName FROM PayOEMP E WHERE E.ECode = T0.ECode LIMIT 1), '') AS DepcName,
               IFNULL((SELECT E.EGroup FROM PayOEMP E WHERE E.ECode = T0.ECode LIMIT 1), '') AS EGroup,
               T0.GPAmt, T0.Remarks, T0.ChequeNo, T0.ChequeDate, T0.NomineeName, T0.NomineeRel
        FROM PayGrat_Voucher T0
        WHERE T0.CompCode = :CompCode AND T0.ChequeDate >= :FromDate AND T0.ChequeDate <= :ToDate
        ORDER BY T0.ChequeDate"""),

    Query(48, "NON RETIRED LIST", sql="""
        SELECT ROW_NUMBER() OVER (ORDER BY T0.DocEntry) AS SlNo, T0.DocEntry,
               ROW_NUMBER() OVER (ORDER BY T0.DocEntry) AS SL, T0.ECode, T0.EName, T0.LotNo, T0.Grade, T0.Occupation,
               T0.DoB, T0.DoJ, T0.DoP, T0.DoL, T0.TEReason, T0.MaxApplicableYrs, T0.NonEligibleYrs,
               T0.NoOfApplicableYrs, T0.WagesRate, T0.GratuityAmt, T0.Advance, T0.NetAmt, T0.ORemarks,
               T0.DocStatus, T0.DocMode
        FROM PayGratOSTL T0
        WHERE T0.CompCode = :CompCode AND T0.Location = :Location AND T0.TEReason IN ('NON-RETIRED', 'NON RETIRED')
        ORDER BY T0.DocEntry DESC, T0.ECode, T0.EName"""),

    Query(49, "RETIRED", sql="""
        SELECT ROW_NUMBER() OVER (ORDER BY T0.DocEntry) AS SlNo, T0.DocEntry,
               ROW_NUMBER() OVER (ORDER BY T0.DocEntry) AS SL, T0.ECode, T0.EName,
               IFNULL((SELECT DATE_FORMAT(E.DoB, '%d/%m/%Y') FROM PayOEMP E WHERE E.ECode = T0.ECode LIMIT 1), '')
                   AS DoB,
               T0.DoJ, T0.DoL, T0.MaxApplicableYrs, T0.NonEligibleYrs, T0.NoOfApplicableYrs, T0.WagesRate,
               T0.GratuityAmt, T0.Advance, T0.NetAmt, T0.ORemarks, T0.DocStatus, T0.DocMode
        FROM PayGratOGratuity T0
        WHERE T0.CompCode = :CompCode AND T0.Location = :Location
        ORDER BY T0.DocEntry DESC, T0.ECode, T0.EName"""),
]
