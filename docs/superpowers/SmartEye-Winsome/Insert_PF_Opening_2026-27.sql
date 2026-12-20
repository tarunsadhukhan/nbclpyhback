-- PF OPENING (P=1) for 2026-27, from the 2025-26 CLOSING rows already inserted.
-- Same as SP_PF_Insert_OPENING_PrevClosing, minus the 2025-26-only block (VPF merge + PF loan adjustment):
--   VPF is 0 for everyone and no PF loan is outstanding, so that block has nothing to do.
-- FYear is written as '2026-27' to match earlier years (the FYear master row is named 'FY-2026-27').
-- PFLOAN-OP for 2026-27 gives 0 rows: GetLoanEMI('01/04/2026') is empty, so it is not inserted.
--
-- Expected: PF OPENING 3085 rows (3851 CLOSING rows less 766 settled employees)
--           OP_PF_EMP 172584525.17, OP_VPF_EMP 0, OP_PF_Comp 68832994.67, OP_Pension 29326633.41
USE Smart_Eye_Jute_Purnasar_Winsome_Live;
SET XACT_ABORT ON;
BEGIN TRAN;

DECLARE @F date = '20250401', @T date = '20260331', @NF date = '20260401';
DECLARE @Now datetime = GETDATE(), @UserID nvarchar(20) = 'ADMIN', @PCName nvarchar(50) = 'PRAKASHNAG-PC';

IF EXISTS (SELECT 1 FROM PayPFTranDTL WHERE P = 1 AND PType = 'PF OPENING' AND FromDate = @NF AND ToDate = @NF)
BEGIN RAISERROR('2026-27 PF OPENING rows already exist - stopping', 16, 1); ROLLBACK; RETURN; END;

IF (SELECT COUNT(*) FROM PayPFTranDTL WHERE FromDate >= @F AND ToDate <= @T AND P = 8 AND PType = 'CLOSING') = 0
BEGIN RAISERROR('No 2025-26 CLOSING rows found - run the year-end first', 16, 1); ROLLBACK; RETURN; END;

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

SELECT PType, COUNT(*) n, SUM(OP_PF_EMP) OP_PF_EMP, SUM(OP_VPF_EMP) OP_VPF_EMP, SUM(OP_PF_Comp) OP_PF_Comp, SUM(OP_Pension) OP_Pension
FROM PayPFTranDTL WHERE P = 1 AND PType = 'PF OPENING' AND FromDate = @NF GROUP BY PType;
-- Check the totals above against Expected, then run ONE of:
-- COMMIT;
-- ROLLBACK;
