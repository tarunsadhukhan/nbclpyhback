-- misc_earn_mst (nbjcl, branch 87): 'MISC EARN' rules as in legacy SP_WagesProcessing_Daily.
--   1. Electric (Rs 25 / 104 hrs) is for occupation 1705 ELECTRICT HEAD MISTRY only; the rule had
--      no designation and paid the whole department.
--   2. Missing Preparing rules: 0316 FINISHER OPERATOR 1.25 / hr, 0322 DEPARTMENT MAZDOOR 0.78125 / hr.
-- Safe to re-run.
-- Rollback:
--   UPDATE misc_earn_mst SET designation_id = NULL WHERE misc_earn_id = 10
--   DELETE FROM misc_earn_mst WHERE branch_id = 87 AND earn_type = 'MISC EARN' AND designation_id IN (2069, 2075)

UPDATE misc_earn_mst
SET designation_id = 2211
WHERE misc_earn_id = 10 AND branch_id = 87 AND dept_id = 15146
  AND earn_type = 'MISC EARN' AND designation_id IS NULL;

INSERT INTO misc_earn_mst (branch_id, dept_id, designation_id, cata_id, earn_type, amount, per_hrs, rate_pct, remarks, active)
SELECT 87, 15136, 2069, NULL, 'MISC EARN', 120, 96, 100, 'RS. 120/- PER 96 HRS', 1
WHERE NOT EXISTS (SELECT 1 FROM misc_earn_mst x WHERE x.branch_id = 87 AND x.dept_id = 15136
                  AND x.designation_id = 2069 AND x.earn_type = 'MISC EARN');

INSERT INTO misc_earn_mst (branch_id, dept_id, designation_id, cata_id, earn_type, amount, per_hrs, rate_pct, remarks, active)
SELECT 87, 15136, 2075, NULL, 'MISC EARN', 75, 96, 100, 'RS. 75/- PER 96 HRS', 1
WHERE NOT EXISTS (SELECT 1 FROM misc_earn_mst x WHERE x.branch_id = 87 AND x.dept_id = 15136
                  AND x.designation_id = 2075 AND x.earn_type = 'MISC EARN');
