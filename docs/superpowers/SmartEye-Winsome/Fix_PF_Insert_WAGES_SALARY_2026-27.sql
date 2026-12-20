-- SP_PF_Insert_WAGES_SALARY only runs when the period is inside 01/04/2025..31/03/2026:
--     if @SP_FromDate >='01/04/2025' and @SP_ToDate <= '31/03/2026'
-- For 2026-27 it does nothing, so no WAGES (P=2) / SALARY (P=3) rows reach PayPFTranDTL
-- and PF_TransactionSummary shows PF_EMP = 0.
-- Proc changes (each applied only if not done yet, so the script can be rerun):
--   1. end date 31/03/2026 -> 31/03/2027
--   2. FYear written as '2026-27' (the FYear master row is 'FY-2026-27'; earlier years' rows have no 'FY-')
USE Smart_Eye_Jute_Purnasar_Winsome_Live;
SET DATEFORMAT dmy;

DECLARE @def nvarchar(max) = OBJECT_DEFINITION(OBJECT_ID('dbo.SP_PF_Insert_WAGES_SALARY'));
DECLARE @new nvarchar(max) = REPLACE(REPLACE(@def,
    N'@SP_ToDate <= ''31/03/2026''', N'@SP_ToDate <= ''31/03/2027'''),
    N'(Select FName from FYEAR Where', N'(Select REPLACE(FName,''FY-'','''') from FYEAR Where');

IF @new <> @def
BEGIN
    -- keep a copy of the current version, same naming as the other backups
    DECLARE @bak sysname = N'SP_PF_Insert_WAGES_SALARY_' + FORMAT(GETDATE(), 'yyyyMMdd_HHmm');
    EXEC sp_rename 'dbo.SP_PF_Insert_WAGES_SALARY', @bak;
    EXEC (@new);  -- definition starts with CREATE Proc, so this recreates it under the original name
END;

SET @def = OBJECT_DEFINITION(OBJECT_ID('dbo.SP_PF_Insert_WAGES_SALARY'));
IF @def NOT LIKE '%31/03/2027%' OR @def NOT LIKE '%REPLACE(FName,''FY-'','''')%'
BEGIN RAISERROR('Proc change not applied - stopping.', 16, 1); RETURN; END;

-- Insert PF WAGES + SALARY month by month, April 2026 to August 2026.
-- The proc deletes its own rows for the month before inserting, so running this again is safe.
DECLARE @M date = '20260401';
DECLARE @Last date = '20260831';
DECLARE @E date;

SET XACT_ABORT ON;
BEGIN TRAN;
WHILE @M <= @Last
BEGIN
    SET @E = EOMONTH(@M);
    EXEC SP_PF_Insert_WAGES_SALARY 'WIL','FACTORY',@M,@E,'MILL-WORKMEN','','','WAGES','ADMIN','PRAKASHNAG-PC';
    EXEC SP_PF_Insert_WAGES_SALARY 'WIL','FACTORY',@M,@E,'STAFF','','','SALARY','ADMIN','PRAKASHNAG-PC';
    SET @M = DATEADD(month, 1, @M);
END;

-- PF_EMP here should match SUM(PFEmployee) in PayWages and SUM(PF_E) in PaySalary for each month; FYear should be 2026-27
SELECT FYear, WYear, WMonth, PType, COUNT(*) n, SUM(PF_EMP) PF_EMP, SUM(PF_Comp) PF_Comp, SUM(Pension) Pension
FROM PayPFTranDTL WHERE ToDate >= '20260401' AND P IN (2,3)
GROUP BY FYear, WYear, WMonth, PType ORDER BY WYear, WMonth, PType;
-- Check the totals above, then run ONE of:
 COMMIT;
-- ROLLBACK;
