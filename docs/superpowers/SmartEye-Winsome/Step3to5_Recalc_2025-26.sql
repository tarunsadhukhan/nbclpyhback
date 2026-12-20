-- STEPS 3, 4 and 5 of "PF STEP pending jobs", redone after Step 2:
--   3. INTEREST (P=5) @8.25% as on 31/03/2026, interest base = OP_PF_EMP - NR loan taken in the year
--   4. CLOSING (P=8) for 2025-26
--   5. PF OPENING (P=1) for 2026-27, from the new closing
-- The rows inserted on 17/09/2026 are deleted first and rebuilt, the way the procedures do it.
-- Employees whose interest is stopped (PayPF_No_Int, highest YEARCODE = 'Y', incl. the 202526 rows
-- from Step 2) or who have an open final settlement get 0 interest.
--
-- Step 2 (PayPF_No_Int 202526) and a first pass of steps 3-5 were committed on 19/09/2026.
-- This is the RE-RUN after Step1_OpeningCorrection_2025-26.sql; commit that one first.
--
-- Expected after the opening correction (128 employees):
--           INTEREST   3851 rows, INT_PF_EMP 9706027, INT_PF_Comp 3832801        (now 9715365 / 3852237)
--           CLOSING    3851 rows, Cumm_PF_EMP 171844952.35, Cumm_PF_Comp 68398803.48, Cumm_Pension 29326633.41
--           PF OPENING 3085 rows, OP_PF_EMP 171844952.35, OP_PF_Comp 68398803.48, OP_Pension 29326633.41
--           68 employees' interest changes; pension is untouched.
USE Smart_Eye_Jute_Purnasar_Winsome_Live;
SET XACT_ABORT ON;
SET NOCOUNT ON;
BEGIN TRAN;

IF NOT EXISTS (SELECT 1 FROM PayPF_No_Int WHERE YEARCODE = '202526')
BEGIN RAISERROR('Step 2 (PayPF_No_Int 202526 rows) has not been run - stopping', 16, 1); ROLLBACK; RETURN; END;

IF (SELECT SUM(OP_PF_EMP) FROM PayPFTranDTL WHERE P = 1 AND PType = 'PF OPENING' AND FromDate = '20250401') = 168745741.84
BEGIN RAISERROR('Step 1 (opening correction) has not been committed - stopping', 16, 1); ROLLBACK; RETURN; END;

-- out with the old (same delete the procedures do)
DELETE FROM PayPFTranDTL WHERE FromDate >= '20250401' AND ToDate <= '20260331' AND ((P = 5 AND PType = 'INTEREST') OR (P = 8 AND PType = 'CLOSING'));
DELETE FROM PayPFTranDTL WHERE P = 1 AND PType = 'PF OPENING' AND FromDate = '20260401' AND ToDate = '20260401';
-- Read-only replica of SP_PF_Insert_PFInterest (P=5 INTEREST, P=8 CLOSING)
-- and the PFLOAN-OP part of SP_PF_Insert_OPENING_PrevClosing (P=11), all locations/grades.

DECLARE @F date = '20250401', @T date = '20260331', @R numeric(5,2) = 8.25, @UserID nvarchar(20) = 'ADMIN', @PCName nvarchar(50) = 'PRAKASHNAG-PC';
DECLARE @NF date = '20260401';
DECLARE @FY nvarchar(10) = (SELECT FName FROM FYear WHERE EndDate >= @F AND EndDate <= @T);
DECLARE @Now datetime = GETDATE();

WITH noint AS (
    SELECT T0.ECODE FROM PayPF_No_Int T0
    JOIN (SELECT ECode, MAX(YEARCODE) Y FROM PayPF_No_Int GROUP BY ECode) T1 ON T0.ECODE = T1.ECode AND T0.YEARCODE = T1.Y
    WHERE T0.Int_Cal_Stop = 'Y'),
sett AS (SELECT DISTINCT ECode FROM PayPFFinalOSettlement WHERE DocStatus = 'OPEN' AND DocDate <= @T),
man AS (SELECT ECode, MAX(Int_PF_Emp) Int_PF_Emp, MAX(Int_VPF_Emp) Int_VPF_Emp, MAX(Int_PF_Comp) Int_PF_Comp
        FROM PayPFTranInterest WHERE EDate = @T AND Int_Type = 'PF INT' GROUP BY ECode),
manNew AS (SELECT ECode, MAX(NewPFLoanInt) NewPFLoanInt FROM PayPFTranInterest WHERE EDate = @T AND Int_Type = 'NEW INT' GROUP BY ECode),
-- PF loan interest (#PFLoanINT): only for employees carrying OP/NEW PF loan in the year
loanEmp AS (SELECT DISTINCT ECode FROM PayPFTranDTL WHERE ToDate >= @F AND ToDate <= @T AND (OP_PF_LOAN <> 0 OR NEW_PF_LOAN <> 0)),
pfint AS (
    SELECT T0.ECode, SUM(T0.InterestAmt) InterestAmt FROM PayOLoan T0
    JOIN (SELECT ECode, LoanType, MAX(LoanDate) MEDate FROM PayOLoan
          WHERE DocStatus = 'OPEN' AND DocType = 'PFINT' AND Remarks <> 'INTEREST AGAINST NEW LOAN ADJUSTMENT VIA YEARLY PROCESSING'
            AND LoanDate >= @F AND LoanDate <= @T GROUP BY ECode, LoanType) T1
      ON T0.ECode = T1.ECode AND T0.LoanDate = T1.MEDate AND T0.LoanType = T1.LoanType
    GROUP BY T0.ECode),
newLoanMar AS (SELECT DISTINCT ECode FROM PayOLoan WHERE DocStatus = 'OPEN' AND DocType = 'PFLoan'
               AND LoanDate >= @F AND LoanDate <= @T AND YEAR(LoanDate) = YEAR(@T) AND MONTH(LoanDate) = MONTH(@T)),
base AS (
    SELECT E0.CompCode, E0.Location, E0.Grade, E0.EGroup, E0.SubGroup, E0.CardNo, E0.OldECode, E0.OrgECode, T0.ECode, E0.EName, E0.UAN, E0.PFNo, E0.PensionNo,
           SUM(OP_PF_EMP) OP_PF_EMP, SUM(OP_VPF_EMP) OP_VPF_EMP, SUM(OP_PF_Comp) OP_PF_Comp, SUM(OP_Pension) OP_Pension, SUM(NR_PF_EMP) NR_EMP,
           SUM(PF_EMP + NR_PF_EMP + INT_PF_EMP) ADD_EMP, SUM(VPF_EMP + NR_VPF_EMP + INT_VPF_EMP) ADD_VPF,
           SUM(PF_Comp + NR_PF_Comp + INT_PF_Comp) ADD_COMP, SUM(Pension) ADD_PEN
    FROM PayPFTranDTL T0 JOIN PayOEMP E0 ON T0.ECode = E0.ECode
    WHERE T0.ToDate >= @F AND T0.ToDate <= @T
      AND NOT (T0.P = 5 AND T0.PType = 'INTEREST') AND NOT (T0.P = 8 AND T0.PType = 'CLOSING')  -- proc deletes these first
    GROUP BY E0.CompCode, E0.Location, E0.Grade, E0.EGroup, E0.SubGroup, E0.CardNo, E0.OldECode, E0.OrgECode, T0.ECode, E0.EName, E0.UAN, E0.PFNo, E0.PensionNo),
intr AS (
    SELECT b.*,
        CASE WHEN m.ECode IS NOT NULL THEN m.Int_PF_Emp  WHEN s.ECode IS NOT NULL OR n.ECODE IS NOT NULL THEN 0 ELSE ROUND((b.OP_PF_EMP + b.NR_EMP) * @R / 100, 0) END I_EMP,
        CASE WHEN m.ECode IS NOT NULL THEN m.Int_VPF_Emp WHEN s.ECode IS NOT NULL OR n.ECODE IS NOT NULL THEN 0 ELSE ROUND(b.OP_VPF_EMP * @R / 100, 0) END I_VPF,
        CASE WHEN m.ECode IS NOT NULL THEN m.Int_PF_Comp WHEN s.ECode IS NOT NULL OR n.ECODE IS NOT NULL THEN 0 ELSE ROUND(b.OP_PF_Comp * @R / 100, 0) END I_COMP,
        CASE WHEN mn.ECode IS NOT NULL THEN mn.NewPFLoanInt
             WHEN le.ECode IS NULL OR s.ECode IS NOT NULL OR n.ECODE IS NOT NULL OR nl.ECode IS NOT NULL THEN 0
             ELSE ISNULL(pi.InterestAmt, 0) END I_LOAN,
        CASE WHEN s.ECode IS NOT NULL THEN 1 ELSE 0 END Settled
    FROM base b
    LEFT JOIN noint n ON n.ECODE = b.ECode LEFT JOIN sett s ON s.ECode = b.ECode LEFT JOIN man m ON m.ECode = b.ECode
    LEFT JOIN manNew mn ON mn.ECode = b.ECode AND mn.ECode IN (SELECT ECode FROM loanEmp)
    LEFT JOIN loanEmp le ON le.ECode = b.ECode LEFT JOIN pfint pi ON pi.ECode = b.ECode LEFT JOIN newLoanMar nl ON nl.ECode = b.ECode),
prevYr AS (SELECT DISTINCT ECode FROM PayPFTranDTL WHERE FromDate >= DATEADD(YY, -1, @F) AND ToDate <= DATEADD(YY, -1, @T)
           AND ECode NOT IN (SELECT ECode FROM PayPFFinalOSettlement WHERE DocStatus = 'OPEN' AND DocDate < @F)),
loanOp AS (SELECT E0.CompCode, E0.Location, E0.Grade, E0.EGroup, E0.SubGroup, E0.OrgECode, E0.ECode, E0.EName, E0.UAN, E0.PFNo, E0.PensionNo, C0.BalLoan
           FROM prevYr p JOIN PayOEMP E0 ON E0.ECode = p.ECode JOIN GetLoanEMI(@F, '') C0 ON C0.ECode = E0.ECode
           GROUP BY E0.CompCode, E0.Location, E0.Grade, E0.EGroup, E0.SubGroup, E0.OrgECode, E0.ECode, E0.EName, E0.UAN, E0.PFNo, E0.PensionNo, C0.BalLoan)

INSERT INTO PayPFTranDTL (P, PType, CompCode, Location, Grade, EGroup, SubGroup, EmpType, TokenNo, OldECode, OrgECode, ECode, EName, UANNo, PFNo, PensionNo, FYear, WYear, WMonth, FromDate, ToDate, OP_PF_EMP, OP_VPF_EMP, OP_PF_Comp, OP_Pension, Wages_Gross, PF_Gross, DLI_Gross, Pension_Gross, NCP_Days, PF_EMP, VPF_EMP, PF_Comp, Pension, NR_PF_EMP, NR_VPF_EMP, NR_PF_Comp, INT_PF_EMP, INT_VPF_EMP, INT_PF_Comp, INT_Rate, INT_Date, Cumm_PF_EMP, Cumm_VPF_EMP, Cumm_PF_Comp, Cumm_Pension, FF_PF_EMP, FF_VPF_EMP, FF_PF_Comp, FF_Pension, OP_PF_LOAN, NEW_PF_LOAN, REPAY_PF_LOAN, REPAYM_PF_LOAN, ADJ_PF_LOAN, CL_PF_LOAN, OP_PF_INT, NEW_PF_INT, REPAY_PF_INT, REPAYM_PF_INT, ADJ_PF_INT, CL_PF_INT, CreateDate, UserID, PCName)
SELECT * FROM (
SELECT 5 P, 'INTEREST' PType, CompCode, Location, Grade, EGroup, SubGroup,
    CASE WHEN Grade = 'MILL-WORKMEN' THEN 'WORKER' WHEN Grade = 'STAFF' THEN 'STAFF' ELSE '' END EmpType,
    CardNo TokenNo, OldECode, OrgECode, ECode, EName, UAN UANNo, PFNo, PensionNo, @FY FYear, CAST(YEAR(@T) AS nvarchar) WYear, CAST(MONTH(@T) AS nvarchar) WMonth, @F FromDate, @T ToDate,
    0 OP_PF_EMP, 0 OP_VPF_EMP, 0 OP_PF_Comp, 0 OP_Pension, 0 Wages_Gross, 0 PF_Gross, 0 DLI_Gross, 0 Pension_Gross, 0 NCP_Days, 0 PF_EMP, 0 VPF_EMP, 0 PF_Comp, 0 Pension,
    0 NR_PF_EMP, 0 NR_VPF_EMP, 0 NR_PF_Comp, I_EMP INT_PF_EMP, I_VPF INT_VPF_EMP, I_COMP INT_PF_Comp, @R INT_Rate, @T INT_Date,
    0 Cumm_PF_EMP, 0 Cumm_VPF_EMP, 0 Cumm_PF_Comp, 0 Cumm_Pension, 0 FF_PF_EMP, 0 FF_VPF_EMP, 0 FF_PF_Comp, 0 FF_Pension,
    0 OP_PF_LOAN, 0 NEW_PF_LOAN, 0 REPAY_PF_LOAN, 0 REPAYM_PF_LOAN, 0 ADJ_PF_LOAN, 0 CL_PF_LOAN,
    0 OP_PF_INT, I_LOAN NEW_PF_INT, 0 REPAY_PF_INT, 0 REPAYM_PF_INT, 0 ADJ_PF_INT, 0 CL_PF_INT, @Now CreateDate, @UserID UserID, @PCName PCName
FROM intr
UNION ALL
SELECT 8, 'CLOSING', CompCode, Location, Grade, EGroup, SubGroup,
    CASE WHEN Grade = 'MILL-WORKMEN' THEN 'WORKER' WHEN Grade = 'STAFF' THEN 'STAFF' ELSE '' END,
    CardNo, OldECode, OrgECode, ECode, EName, UAN, PFNo, PensionNo, @FY, CAST(YEAR(@T) AS nvarchar), CAST(MONTH(@T) AS nvarchar), @F, @T,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0, 0, @T,
    CASE WHEN Settled = 1 THEN 0 ELSE OP_PF_EMP + ADD_EMP + I_EMP END,
    CASE WHEN Settled = 1 THEN 0 ELSE OP_VPF_EMP + ADD_VPF + I_VPF END,
    CASE WHEN Settled = 1 THEN 0 ELSE OP_PF_Comp + ADD_COMP + I_COMP END,
    CASE WHEN Settled = 1 THEN 0 ELSE OP_Pension + ADD_PEN END,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, @Now, @UserID, @PCName
FROM intr
UNION ALL
SELECT 11, 'PFLOAN-OP', CompCode, Location, Grade, EGroup, SubGroup,
    CASE WHEN Grade = 'STAFF' THEN 'STAFF' ELSE 'WORKER' END,
    '', '', OrgECode, ECode, EName, UAN, PFNo, PensionNo, @FY, CAST(YEAR(@F) AS nvarchar), CAST(MONTH(@F) AS nvarchar), @F, @F,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0, 0, '19000101',
    0, 0, 0, 0, 0, 0, 0, 0,
    BalLoan, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, @Now, @UserID, @PCName
FROM loanOp
) X
;

-- STEP 5: PF OPENING 2026-27 from the closing just written
INSERT INTO PayPFTranDTL
(P, PType, CompCode, Location, Grade, EGroup, SubGroup, EmpType, TokenNo, OldECode, OrgECode, ECode, EName, UANNo, PFNo, PensionNo,
 FYear, WYear, WMonth, FromDate, ToDate, OP_PF_EMP, OP_VPF_EMP, OP_PF_Comp, OP_Pension, INT_Date, CreateDate, UserID, PCName)
SELECT 1, 'PF OPENING', E0.CompCode, E0.Location, E0.Grade, E0.EGroup, E0.SubGroup,
    CASE WHEN E0.Grade = 'STAFF' THEN 'STAFF' ELSE 'WORKER' END, '', '', E0.OrgECode, T0.ECode, E0.EName, E0.UAN, E0.PFNo, E0.PensionNo,
    '2026-27', CAST(YEAR(@NF) AS nvarchar), CAST(MONTH(@NF) AS nvarchar), @NF, @NF,
    ISNULL(C0.Cumm_PF_EMP, 0), ISNULL(C0.Cumm_VPF_EMP, 0), ISNULL(C0.Cumm_PF_Comp, 0), ISNULL(C0.Cumm_Pension, 0), '19000101',
    @Now, @UserID, @PCName
FROM PayPFTranDTL T0
JOIN PayOEMP E0 ON T0.ECode = E0.ECode
LEFT JOIN (SELECT * FROM PayPFTranDTL WHERE FromDate >= @F AND ToDate <= @T AND P = 8 AND PType = 'CLOSING') C0 ON T0.ECode = C0.ECode
WHERE T0.FromDate >= @F AND T0.ToDate <= @T
  AND T0.ECode NOT IN (SELECT ECode FROM PayPFFinalOSettlement WHERE DocStatus = 'OPEN' AND DocDate <= @T)
GROUP BY E0.CompCode, E0.Location, E0.Grade, E0.EGroup, E0.SubGroup, E0.OrgECode, T0.ECode, E0.EName, E0.UAN, E0.PFNo, E0.PensionNo,
         C0.Cumm_PF_EMP, C0.Cumm_VPF_EMP, C0.Cumm_PF_Comp, C0.Cumm_Pension;

SELECT 'INTEREST 2025-26' what, COUNT(*) n, SUM(INT_PF_EMP) PF_EMP, SUM(INT_VPF_EMP) VPF, SUM(INT_PF_Comp) PF_Comp, NULL Pension
FROM PayPFTranDTL WHERE FromDate >= @F AND ToDate <= @T AND P = 5 AND PType = 'INTEREST'
UNION ALL
SELECT 'CLOSING 2025-26', COUNT(*), SUM(Cumm_PF_EMP), SUM(Cumm_VPF_EMP), SUM(Cumm_PF_Comp), SUM(Cumm_Pension)
FROM PayPFTranDTL WHERE FromDate >= @F AND ToDate <= @T AND P = 8 AND PType = 'CLOSING'
UNION ALL
SELECT 'PF OPENING 2026-27', COUNT(*), SUM(OP_PF_EMP), SUM(OP_VPF_EMP), SUM(OP_PF_Comp), SUM(OP_Pension)
FROM PayPFTranDTL WHERE P = 1 AND PType = 'PF OPENING' AND FromDate = @NF;
-- Check the totals above against Expected, then run ONE of:
 COMMIT;
-- ROLLBACK;




select * from PayPFTranDTL pf where ecode='096170' 
-- and pf.FYear ='2026-27'
order by FYear ,p


select * from paywages where ecode='096175' order by edate desc