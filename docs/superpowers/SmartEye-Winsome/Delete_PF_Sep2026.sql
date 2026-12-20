-- Remove all PayPFTranDTL rows for September 2026 (month 9 of 2026-27), any P / PType.
-- These came from the first run of Fix_PF_Insert_WAGES_SALARY_2026-27.sql, which went up to the last month with data.
USE Smart_Eye_Jute_Purnasar_Winsome_Live;
SET XACT_ABORT ON;

DECLARE @F date = '20260901', @T date = '20260930';

-- what will be deleted
SELECT FYear, P, PType, COUNT(*) n, SUM(PF_EMP) PF_EMP, SUM(PF_Comp) PF_Comp, SUM(Pension) Pension
FROM PayPFTranDTL WHERE ToDate >= @F AND ToDate <= @T
GROUP BY FYear, P, PType ORDER BY P;

BEGIN TRAN;
DELETE FROM PayPFTranDTL WHERE ToDate >= @F AND ToDate <= @T;
SELECT @@ROWCOUNT deleted;

SELECT COUNT(*) sep_rows_left FROM PayPFTranDTL WHERE ToDate >= @F AND ToDate <= @T;
-- deleted should equal the total n above and sep_rows_left should be 0, then run ONE of:
-- COMMIT;
-- ROLLBACK;
