-- misc_earn_mst (nbjcl, branch 87): BEAM CHANGES rate as in legacy SP_WagesProcessing_Daily,
-- Rs 0.35 per regular hour (dept 07, category 07). Was 450 / 880 hrs x 60% = 0.3068.
-- Rollback:
--   UPDATE misc_earn_mst SET amount = 450, per_hrs = 880, rate_pct = 60,
--     remarks = 'BEAM CHANGES ALLOWANCE - CAT 7 ONLY: TOTAL VALUE/DIVISIBLE HRS = RATE * 60% PER HRS'
--   WHERE misc_earn_id = 5

UPDATE misc_earn_mst
SET amount = 0.35, per_hrs = 1, rate_pct = 100,
    remarks = 'BEAM CHANGES ALLOWANCE - CAT 7 ONLY: RS. 0.35 PER HR'
WHERE misc_earn_id = 5 AND branch_id = 87 AND dept_id = 15139
  AND earn_type = 'BEAM CHANGES' AND amount = 450 AND per_hrs = 880 AND rate_pct = 60;
