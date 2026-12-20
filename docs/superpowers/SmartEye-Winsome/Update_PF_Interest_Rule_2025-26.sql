-- New rule: PF interest for 2025-26 only for employees with a contribution in the last 3 years
-- (2023-24, 2024-25, 2025-26), i.e. a P=2 WAGES or P=3 SALARY row with PF_EMP <> 0 or PF_Gross <> 0.
-- Staff never have P=2 rows - their contributions arrive as P=3 SALARY - so both are counted.
--
-- Everyone else: INTEREST (P=5) set to 0, their CLOSING (P=8) reduced by the same amount,
-- and their PF OPENING (P=1) for 2026-27 refreshed from the corrected closing.
-- Affects 2025-26 only; no other year's interest is touched.
--
-- Expected: EXPECTED_BLOCK
USE Smart_Eye_Jute_Purnasar_Winsome_Live;
SET XACT_ABORT ON;
BEGIN TRAN;

DECLARE @F date = '20250401', @T date = '20260331', @C3 date = '20230401', @NF date = '20260401';

-- Employees with NO contribution in the 3-year window, holding the interest about to be removed
SELECT i.ECode, i.INT_PF_EMP, i.INT_VPF_EMP, i.INT_PF_Comp
INTO #NoContrib
FROM PayPFTranDTL i
WHERE i.FromDate >= @F AND i.ToDate <= @T AND i.P = 5 AND i.PType = 'INTEREST'
  AND NOT EXISTS (SELECT 1 FROM PayPFTranDTL w
                  WHERE w.ECode = i.ECode AND w.P IN (2, 3) AND w.ToDate >= @C3 AND w.ToDate <= @T
                    AND (w.PF_EMP <> 0 OR w.PF_Gross <> 0));

-- 1. CLOSING first, while the interest figures are still in place
UPDATE c SET c.Cumm_PF_EMP  = c.Cumm_PF_EMP  - z.INT_PF_EMP,
             c.Cumm_VPF_EMP = c.Cumm_VPF_EMP - z.INT_VPF_EMP,
             c.Cumm_PF_Comp = c.Cumm_PF_Comp - z.INT_PF_Comp
FROM PayPFTranDTL c JOIN #NoContrib z ON z.ECode = c.ECode
WHERE c.FromDate >= @F AND c.ToDate <= @T AND c.P = 8 AND c.PType = 'CLOSING';

-- 2. INTEREST to zero
UPDATE i SET i.INT_PF_EMP = 0, i.INT_VPF_EMP = 0, i.INT_PF_Comp = 0
FROM PayPFTranDTL i JOIN #NoContrib z ON z.ECode = i.ECode
WHERE i.FromDate >= @F AND i.ToDate <= @T AND i.P = 5 AND i.PType = 'INTEREST';

-- 3. 2026-27 PF OPENING back in step with the corrected closing
UPDATE o SET o.OP_PF_EMP  = c.Cumm_PF_EMP,  o.OP_VPF_EMP = c.Cumm_VPF_EMP,
             o.OP_PF_Comp = c.Cumm_PF_Comp, o.OP_Pension = c.Cumm_Pension
FROM PayPFTranDTL o
JOIN PayPFTranDTL c ON c.ECode = o.ECode AND c.FromDate >= @F AND c.ToDate <= @T AND c.P = 8 AND c.PType = 'CLOSING'
JOIN #NoContrib z ON z.ECode = o.ECode
WHERE o.P = 1 AND o.PType = 'PF OPENING' AND o.FromDate = @NF AND o.ToDate = @NF;

DROP TABLE #NoContrib;

SELECT 'INTEREST 2025-26' what, COUNT(*) n, SUM(INT_PF_EMP) PF_EMP, SUM(INT_VPF_EMP) VPF, SUM(INT_PF_Comp) PF_Comp, NULL Pension
FROM PayPFTranDTL WHERE FromDate >= @F AND ToDate <= @T AND P = 5 AND PType = 'INTEREST'
UNION ALL
SELECT 'CLOSING 2025-26', COUNT(*), SUM(Cumm_PF_EMP), SUM(Cumm_VPF_EMP), SUM(Cumm_PF_Comp), SUM(Cumm_Pension)
FROM PayPFTranDTL WHERE FromDate >= @F AND ToDate <= @T AND P = 8 AND PType = 'CLOSING'
UNION ALL
SELECT 'PF OPENING 2026-27', COUNT(*), SUM(OP_PF_EMP), SUM(OP_VPF_EMP), SUM(OP_PF_Comp), SUM(OP_Pension)
FROM PayPFTranDTL WHERE P = 1 AND PType = 'PF OPENING' AND FromDate = @NF;
-- Check the totals above against Expected, then run ONE of:
-- COMMIT;
-- ROLLBACK;
