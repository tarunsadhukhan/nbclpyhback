"""NBJCL Query Manager > Loan (legacy OQCN 7). See core.py for the conventions.

Legacy 22 "Loan Balance" and 23 "Loan Details" no longer run on the live legacy database: they read
PayLoanAdjust.RepayInst and PayLoanChange.LoanAmt / IntAmt, columns that were renamed to RepayCapital and
EMICapital / EMIInterest, and their PFLoan filter (DocType LIKE 'PFLoan1') matches no loan. The ports read the
renamed columns and the PF loan capital rows (LoanType 'PFLoan'), and take only PF loan repayments.
"""

from src.hrms.nbjclqm.core import Param, Query

FROM_TO_FY = (Param("FromDate", "FromDate", "date", "2021-04-01", required=True),
              Param("ToDate", "ToDate", "date", "2022-03-31", required=True))

# ---------- 22 / 23: PF loan balance ----------

_LOAN_NOTE = ("Legacy query no longer runs (renamed columns): repayments are read from RepayCapital of PF loan "
              "adjustments, the current instalments from the EMICapital / EMIInterest of the loan changes, and new "
              "loans are the PF loan capital rows.")

Q22 = Query(22, "Loan Balance", (Param("FromDate", "FromDate", "date", "2021-04-01"),
                                 Param("ToDate", "ToDate", "date", "2021-08-31")),
            note=_LOAN_NOTE + " Legacy fixed the period at 01/04/2021 - 31/08/2021 whatever was entered; here the "
                              "entered dates are used (those are the defaults).", sql="""
    SELECT xx.*, Loan1OP + NewLoan - Deduction - Repay AS Balance FROM (
      SELECT T0.ECode, T0.EName,
        IFNULL((SELECT SUM(Loan1Bal) FROM paypfloanop WHERE FNEDate < :FromDate AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0)
        + IFNULL((SELECT SUM(LoanAmt) FROM payoloan WHERE LoanType = 'PFLoan' AND LoanDate < :FromDate
                  AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0) AS Loan1OP,
        IFNULL((SELECT SUM(LoanAmt) FROM payoloan WHERE LoanType = 'PFLoan' AND LoanDate >= :FromDate
                  AND LoanDate <= :ToDate AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0) AS NewLoan,
        IFNULL((SELECT SUM(PFLoanCap) FROM paywages WHERE EDate >= :FromDate AND EDate <= :ToDate
                  AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0) AS Deduction,
        IFNULL((SELECT SUM(RepayCapital) FROM payloanadjust WHERE LoanType = 'PFLoan' AND FNEDate >= :FromDate
                  AND FNEDate <= :ToDate AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0) AS Repay,
        IFNULL((SELECT EMICapital FROM payloanchange WHERE FromDate >= :FromDate AND ToDate <= :ToDate
                  AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci ORDER BY FromDate DESC LIMIT 1), 0) AS CurrentLoanInst,
        IFNULL((SELECT EMIInterest FROM payloanchange WHERE FromDate >= :FromDate AND ToDate <= :ToDate
                  AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci ORDER BY FromDate DESC LIMIT 1), 0) AS CurrentInterestInst,
        IFNULL((SELECT SUM(Loan2Bal) FROM paypfloanop WHERE FNEDate < :FromDate AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0) AS Loan2,
        IFNULL((SELECT SUM(Loan3Bal) FROM paypfloanop WHERE FNEDate < :FromDate AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0) AS Loan3
      FROM PayOEMP T0 WHERE T0.Grade = 'Mill-Workmen'
    ) xx
    WHERE (Loan1OP <> 0 OR NewLoan <> 0 OR Deduction <> 0 OR Repay <> 0 OR CurrentLoanInst <> 0
           OR CurrentInterestInst <> 0)
    ORDER BY ECode""")

# legacy 23: the fortnights of Apr..Aug 2021 as fixed columns
_FN = ["2021-04-15", "2021-04-30", "2021-05-15", "2021-05-31", "2021-06-15", "2021-06-30",
       "2021-07-15", "2021-07-31", "2021-08-15", "2021-08-31"]


def _tag(d: str) -> str:
    y, m, dd = d.split("-")
    return f"{dd}{m}{y[2:]}"


_new = ",\n".join(f"IFNULL((SELECT SUM(LoanAmt) FROM payoloan WHERE LoanType = 'PFLoan' AND LoanDate = '{d}' "
                  f"AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0) AS NEW{_tag(d)}" for d in _FN)
_ded = ",\n".join(f"IFNULL((SELECT SUM(PFLoanCap) FROM paywages WHERE EDate = '{d}' AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0) "
                  f"AS Ded{_tag(d)}" for d in _FN)
_rep = ",\n".join(f"IFNULL((SELECT SUM(RepayCapital) FROM payloanadjust WHERE LoanType = 'PFLoan' "
                  f"AND FNEDate = '{d}' AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0) AS Repay{_tag(d)}" for d in _FN)
_any = " OR ".join(f"{k}{_tag(d)} <> 0" for k in ("NEW", "Ded", "Repay") for d in _FN)

Q23 = Query(23, "Loan Details", note=_LOAN_NOTE + " Like legacy, the period is fixed at April - August 2021.", sql=f"""
    SELECT * FROM (
      SELECT T0.ECode, T0.EName,
        IFNULL((SELECT SUM(Loan1Bal) FROM paypfloanop WHERE FNEDate <= '2021-03-31' AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0)
        + IFNULL((SELECT SUM(LoanAmt) FROM payoloan WHERE LoanType = 'PFLoan' AND LoanDate < '2021-04-15'
                  AND ECode = T0.ECode COLLATE utf8mb4_unicode_ci), 0) AS Loan1OP,
        {_new},
        {_ded},
        {_rep}
      FROM PayOEMP T0 WHERE T0.Grade = 'Mill-Workmen'
    ) xx
    WHERE (Loan1OP <> 0 OR {_any})""")

# ---------- 25: Auto Interest Calculation ----------

Q25 = Query(25, "Auto Interest Calculation", (Param("ToDate", "ToDate", "date", "2021-10-15", required=True),),
            sql="""
    WITH k AS (
      SELECT :ToDate AS SP_ToDate,
             DATE_ADD(:ToDate, INTERVAL 1 DAY) AS LoanDate,
             CASE WHEN DAY(DATE_ADD(:ToDate, INTERVAL 1 DAY)) = 1 THEN DATE_ADD(:ToDate, INTERVAL 15 DAY)
                  ELSE LAST_DAY(DATE_ADD(:ToDate, INTERVAL 1 DAY)) END AS EMIDate,
             CAST(IFNULL((SELECT InterestRate FROM payloantype WHERE LoanName = 'PFLoan' LIMIT 1), 8.25)
                  AS DECIMAL(5,2)) AS IntRate
    )
    SELECT X.CompCode, X.Location, X.FrmName,
      IFNULL((SELECT MAX(SLNO) FROM payoloan), 0) + ROW_NUMBER() OVER (ORDER BY X.ECode) AS SlNo,
      IFNULL((SELECT MAX(DocEntry) FROM payoloan), 0) + 1 AS DocEntry,
      X.FYear, X.Period, k.LoanDate, 'PFINT' AS LoanType, 'APROVED' AS DocMode, 'OPEN' AS DocStatus,
      'FortNight' AS LoanCycle, ROW_NUMBER() OVER (ORDER BY X.ECode) AS DocLineID,
      X.OrgECode, X.ECode, X.EName, X.DeptCode, X.DeptName, X.Grade, '' AS EGroup, '' AS SubGroup,
      X.InterestRate, X.LoanSanction, X.NoOfInst, X.InterestAmt, X.LoanAmt, 0 AS EMICapital,
      X.EMIInterest, k.EMIDate, X.BankName, X.IFSCCode, X.BankAccNo
    FROM (
      SELECT T0.CompCode, T0.Location, T0.FrmName, '' AS FYear, '' AS Period,
        T0.OrgECode, T0.ECode, T0.EName, T0.DeptCode, T0.DeptName, T0.Grade, k.IntRate AS InterestRate,
        T0.LoanSanction, CAST(0 AS DECIMAL(5,2)) AS NoOfInst,
        ROUND(T0.LoanSanction * LEAST(CEILING(DATEDIFF(k.SP_ToDate, T0.LoanDate) / 365.00), 5) * k.IntRate / 100, 0)
          AS InterestAmt,
        ROUND(T0.LoanSanction * LEAST(CEILING(DATEDIFF(k.SP_ToDate, T0.LoanDate) / 365.00), 5) * k.IntRate / 100, 0)
          AS LoanAmt,
        T0.EMICapital, T0.EMICapital AS EMIInterest, T0.EMIDate,
        '' AS BankName, '' AS IFSCCode, '' AS BankAccNo,
        IFNULL((SELECT SUM(PFLoanCap) FROM paywages W WHERE W.ECode = T0.ECode AND W.EDate <= k.SP_ToDate), 0)
          AS RecoCap
      FROM payoloan T0 CROSS JOIN k
      WHERE T0.Grade = 'MILL-WORKMEN' AND T0.LoanType = 'PFLOAN' AND T0.LoanDate <= k.SP_ToDate
        AND T0.LoanSanction > 0 AND T0.InterestAmt = 0
        AND T0.DocEntry = (SELECT L.DocEntry FROM payoloan L WHERE L.ECode = T0.ECode AND L.LoanType = 'PFLOAN'
                             AND L.LoanDate <= k.SP_ToDate AND L.LoanSanction > 0 AND L.InterestAmt = 0
                           ORDER BY L.LoanDate DESC, L.DocEntry DESC, L.DocLineID DESC LIMIT 1)
        AND T0.ECode IN (SELECT W.ECode FROM paywages W WHERE W.EDate = k.SP_ToDate AND W.PFLoanCap > 0
                           AND W.YTD_LoanAmt = 0 AND W.YTD_IntAmt = 0)
      GROUP BY T0.CompCode, T0.Location, T0.FrmName, T0.DocEntry, T0.DocLineID, T0.LoanDate,
        T0.OrgECode, T0.ECode, T0.EName, T0.DeptCode, T0.DeptName, T0.Grade, T0.InterestRate, T0.LoanSanction,
        T0.NoOfInst, T0.EMICapital, T0.EMIDate, k.IntRate, k.SP_ToDate
    ) X CROSS JOIN k
    WHERE X.LoanSanction - X.RecoCap >= 0""")

# ---------- 33 / 34: Advance Balance ----------

_ADV_NOTE = ("Legacy query no longer runs (PayOEMP gained a DocStatus column, making it ambiguous); the loan's own "
             "DocStatus is used.")
# Legacy quirks kept: the Spl Advance balances subtract PayWages.Advance (not SplAdvance) and the Advance
# opening subtracts SplAdvance; UNION (not UNION ALL) drops identical rows.

_ADV_UNION = """
    SELECT 1.1 AS P, 'OP' AS LoanType, :FromDate AS LoanDate, T0.ECode, T1.CardNo, T1.EName,
      IFNULL((SELECT SUM(LoanAmt) FROM payoloan L WHERE L.DocStatus = 'OPEN' AND L.LoanType = T0.LoanType
                AND L.ECode = T0.ECode AND L.LoanDate < :FromDate), 0)
      - IFNULL((SELECT SUM(Advance) FROM paywages W WHERE W.ECode = T0.ECode AND W.EDate < :FromDate), 0)
      - IFNULL((SELECT SUM(RepayCapital) FROM payloanadjust A WHERE A.LoanType = T0.LoanType AND A.ECode = T0.ECode
                AND A.FromDate < :FromDate), 0) AS OP_SplAdvance,
      0 AS G_SplAdvance, 0 AS R_SplAdvance, 0 AS A_SplAdvance, 0 AS CL_SplAdvance,
      0 AS OP_Advance, 0 AS G_Advance, 0 AS R_Advance, 0 AS A_Advance, 0 AS CL_Advance
    FROM payoloan T0 LEFT JOIN PayOEMP T1 ON T0.ECode = T1.ECode COLLATE utf8mb4_unicode_ci
    WHERE T0.DocStatus = 'OPEN' AND T0.LoanType = 'Spl Advance' AND T1.Grade = 'MILL-WORKMEN'
      AND T0.LoanDate < :FromDate
    GROUP BY T0.ECode, T1.CardNo, T1.EName, T0.LoanType
    UNION
    SELECT 1.2, T0.LoanType, T0.LoanDate, T0.ECode, T1.CardNo, T1.EName,
      0, T0.LoanAmt, 0, 0, 0, 0, 0, 0, 0, 0
    FROM payoloan T0 LEFT JOIN PayOEMP T1 ON T0.ECode = T1.ECode COLLATE utf8mb4_unicode_ci
    WHERE T0.DocStatus = 'OPEN' AND T0.LoanType = 'Spl Advance' AND T1.Grade = 'MILL-WORKMEN'
      AND T0.LoanDate >= :FromDate AND T0.LoanDate <= :ToDate
    UNION
    SELECT 1.3, 'Recover', T0.EDate, T0.ECode, T1.CardNo, T1.EName,
      0, 0, T0.SplAdvance, 0, 0, 0, 0, 0, 0, 0
    FROM paywages T0 LEFT JOIN PayOEMP T1 ON T0.ECode = T1.ECode COLLATE utf8mb4_unicode_ci
    WHERE T1.Grade = 'MILL-WORKMEN' AND T0.SplAdvance > 0 AND T0.EDate >= :FromDate AND T0.EDate <= :ToDate
    UNION
    SELECT 1.4, 'Adjustment', T0.ToDate, T0.ECode, T1.CardNo, T1.EName,
      0, 0, 0, SUM(T0.RepayCapital), 0, 0, 0, 0, 0, 0
    FROM payloanadjust T0 LEFT JOIN PayOEMP T1 ON T0.ECode = T1.ECode COLLATE utf8mb4_unicode_ci
    WHERE T1.Grade = 'MILL-WORKMEN' AND T0.LoanType = 'Spl Advance' AND T0.ToDate >= :FromDate AND T0.ToDate <= :ToDate
    GROUP BY T0.ToDate, T0.ECode, T1.CardNo, T1.EName
    UNION
    SELECT 1.5, 'CL', :ToDate, T0.ECode, T1.CardNo, T1.EName,
      0, 0, 0, 0,
      IFNULL((SELECT SUM(LoanAmt) FROM payoloan L WHERE L.DocStatus = 'OPEN' AND L.LoanType = T0.LoanType
                AND L.ECode = T0.ECode AND L.LoanDate <= :ToDate), 0)
      - IFNULL((SELECT SUM(Advance) FROM paywages W WHERE W.ECode = T0.ECode AND W.EDate <= :ToDate), 0)
      - IFNULL((SELECT SUM(RepayCapital) FROM payloanadjust A WHERE A.LoanType = T0.LoanType AND A.ECode = T0.ECode
                AND A.FromDate <= :ToDate), 0),
      0, 0, 0, 0, 0
    FROM payoloan T0 LEFT JOIN PayOEMP T1 ON T0.ECode = T1.ECode COLLATE utf8mb4_unicode_ci
    WHERE T0.DocStatus = 'OPEN' AND T0.LoanType = 'Spl Advance' AND T1.Grade = 'MILL-WORKMEN'
      AND T0.LoanDate <= :ToDate
    GROUP BY T0.ECode, T1.CardNo, T1.EName, T0.LoanType
    UNION
    SELECT 2.1, 'OP', :FromDate, T0.ECode, T1.CardNo, T1.EName,
      0, 0, 0, 0, 0,
      IFNULL((SELECT SUM(LoanAmt) FROM payoloan L WHERE L.DocStatus = 'OPEN' AND L.LoanType = T0.LoanType
                AND L.ECode = T0.ECode AND L.LoanDate < :FromDate), 0)
      - IFNULL((SELECT SUM(SplAdvance) FROM paywages W WHERE W.ECode = T0.ECode AND W.EDate < :FromDate), 0)
      - IFNULL((SELECT SUM(RepayCapital) FROM payloanadjust A WHERE A.LoanType = T0.LoanType AND A.ECode = T0.ECode
                AND A.FromDate < :FromDate), 0),
      0, 0, 0, 0
    FROM payoloan T0 LEFT JOIN PayOEMP T1 ON T0.ECode = T1.ECode COLLATE utf8mb4_unicode_ci
    WHERE T0.DocStatus = 'OPEN' AND T0.LoanType = 'Advance' AND T1.Grade = 'MILL-WORKMEN'
      AND T0.LoanDate < :FromDate
    GROUP BY T0.ECode, T1.CardNo, T1.EName, T0.LoanType
    UNION
    SELECT 2.2, T0.LoanType, T0.LoanDate, T0.ECode, T1.CardNo, T1.EName,
      0, 0, 0, 0, 0, 0, T0.LoanAmt, 0, 0, 0
    FROM payoloan T0 LEFT JOIN PayOEMP T1 ON T0.ECode = T1.ECode COLLATE utf8mb4_unicode_ci
    WHERE T0.DocStatus = 'OPEN' AND T0.LoanType = 'Advance' AND T1.Grade = 'MILL-WORKMEN'
      AND T0.LoanDate >= :FromDate AND T0.LoanDate <= :ToDate
    UNION
    SELECT 2.3, 'Recover', T0.EDate, T0.ECode, T1.CardNo, T1.EName,
      0, 0, 0, 0, 0, 0, 0, T0.Advance, 0, 0
    FROM paywages T0 LEFT JOIN PayOEMP T1 ON T0.ECode = T1.ECode COLLATE utf8mb4_unicode_ci
    WHERE T1.Grade = 'MILL-WORKMEN' AND T0.Advance > 0 AND T0.EDate >= :FromDate AND T0.EDate <= :ToDate
    UNION
    SELECT 2.4, 'Adjustment', T0.ToDate, T0.ECode, T1.CardNo, T1.EName,
      0, 0, 0, 0, 0, 0, 0, 0, SUM(T0.RepayCapital), 0
    FROM payloanadjust T0 LEFT JOIN PayOEMP T1 ON T0.ECode = T1.ECode COLLATE utf8mb4_unicode_ci
    WHERE T1.Grade = 'MILL-WORKMEN' AND T0.LoanType = 'Advance' AND T0.ToDate >= :FromDate AND T0.ToDate <= :ToDate
    GROUP BY T0.ToDate, T0.ECode, T1.CardNo, T1.EName
    UNION
    SELECT 2.5, 'CL', :ToDate, T0.ECode, T1.CardNo, T1.EName,
      0, 0, 0, 0, 0, 0, 0, 0, 0,
      IFNULL((SELECT SUM(LoanAmt) FROM payoloan L WHERE L.DocStatus = 'OPEN' AND L.LoanType = T0.LoanType
                AND L.ECode = T0.ECode AND L.LoanDate <= :ToDate), 0)
      - IFNULL((SELECT SUM(Advance) FROM paywages W WHERE W.ECode = T0.ECode AND W.EDate <= :ToDate), 0)
      - IFNULL((SELECT SUM(RepayCapital) FROM payloanadjust A WHERE A.LoanType = T0.LoanType AND A.ECode = T0.ECode
                AND A.FromDate <= :ToDate), 0)
    FROM payoloan T0 LEFT JOIN PayOEMP T1 ON T0.ECode = T1.ECode COLLATE utf8mb4_unicode_ci
    WHERE T0.DocStatus = 'OPEN' AND T0.LoanType = 'Advance' AND T1.Grade = 'MILL-WORKMEN'
      AND T0.LoanDate <= :ToDate
    GROUP BY T0.ECode, T1.CardNo, T1.EName, T0.LoanType"""

Q33 = Query(33, "Advance Balance - Summary", FROM_TO_FY, note=_ADV_NOTE, sql=f"""
    SELECT ECode, CardNo, EName,
      SUM(OP_SplAdvance) AS OP_SplAdvance, SUM(G_SplAdvance) AS Given_SplAdvance, SUM(R_SplAdvance) AS Reco_SplAdvance,
      SUM(A_SplAdvance) AS Adj_SplAdvance, SUM(CL_SplAdvance) AS Bal_SplAdvance,
      SUM(OP_Advance) AS OP_Advance, SUM(G_Advance) AS Given_Advance, SUM(R_Advance) AS Reco_Advance,
      SUM(A_Advance) AS Adj_Advance, SUM(CL_Advance) AS Bal_Advance
    FROM ({_ADV_UNION}
    ) X
    GROUP BY ECode, CardNo, EName
    ORDER BY ECode""")

Q34 = Query(34, "Advance Balance - Details", FROM_TO_FY, note=_ADV_NOTE, sql=f"""
    SELECT P, LoanType, LoanDate, ECode, CardNo, EName,
      OP_SplAdvance, G_SplAdvance AS Given_SplAdvance, R_SplAdvance AS Reco_SplAdvance,
      A_SplAdvance AS Adj_SplAdvance, CL_SplAdvance,
      OP_Advance, G_Advance AS Given_Advance, R_Advance AS Reco_Advance, A_Advance AS Adj_Advance, CL_Advance
    FROM ({_ADV_UNION}
    ) X
    ORDER BY ECode, LoanDate, P""")

# legacy category order (OUQR by DocEntry desc as listed in the brief)
QUERIES: list[Query] = [Q34, Q33, Q25, Q22, Q23]
