-- STEP 2 of "PF STEP pending jobs": stop interest for employees with no PF contribution
-- in the last 3 years (2023-24, 2024-25, 2025-26) by adding YEARCODE 202526 rows to PayPF_No_Int.
-- Contribution = a P=2 WAGES or P=3 SALARY row with PF_EMP <> 0 or PF_Gross <> 0.
-- Staff have no P=2 rows (their contributions come as P=3 SALARY), so both are counted.
-- Only 'Y' rows are added, as in earlier years. Employees already stopped by an earlier YEARCODE
-- stay stopped, because SP_PF_Insert_PFInterest reads the row with the highest YEARCODE.
--
-- Expected: 2586 rows inserted (2213 of them are already stopped by the 202425 list,
--           so only 97 employees actually lose interest that they hold today).
-- Run this BEFORE Step3to5_Recalc_2025-26.sql.
USE Smart_Eye_Jute_Purnasar_Winsome_Live;
SET XACT_ABORT ON;
BEGIN TRAN;

DECLARE @F date = '20250401', @T date = '20260331', @C3 date = '20230401', @YC nvarchar(20) = '202526';

IF EXISTS (SELECT 1 FROM PayPF_No_Int WHERE YEARCODE = @YC)
BEGIN RAISERROR('PayPF_No_Int already has 202526 rows - stopping', 16, 1); ROLLBACK; RETURN; END;

INSERT INTO PayPF_No_Int (SLNO, YEARCODE, ECODE, PFNo, ENAME, Int_Cal_Stop, PF_E, PF_C)
SELECT CAST(ROW_NUMBER() OVER (ORDER BY x.ECode) AS nvarchar), @YC, x.ECode, E0.PFNo, E0.EName, 'Y', 0, 0
FROM (SELECT DISTINCT ECode FROM PayPFTranDTL WHERE FromDate >= @F AND ToDate <= @T) x
JOIN PayOEMP E0 ON E0.ECode = x.ECode
WHERE NOT EXISTS (SELECT 1 FROM PayPFTranDTL w
                  WHERE w.ECode = x.ECode AND w.P IN (2, 3) AND w.ToDate >= @C3 AND w.ToDate <= @T
                    AND (w.PF_EMP <> 0 OR w.PF_Gross <> 0));

SELECT YEARCODE, Int_Cal_Stop, COUNT(*) n FROM PayPF_No_Int GROUP BY YEARCODE, Int_Cal_Stop ORDER BY YEARCODE;
-- Expect a new line: 202526 | Y | 2586.  Then run ONE of:
-- COMMIT;
-- ROLLBACK;
