-- Wages step 27h now reads press_production instead of payoprodpress (legacy PayOProdPress copy).
-- Copies the fortnights press_production does not have yet, and the keyed divisible hours.
-- Re-runnable. Target DB: nbjcl. Needs add_press_div_hrs.sql.
-- Rollback: DELETE FROM press_production WHERE remarks = 'PayOProdPress history'
--           (the divisible hours of 15/09/2026 PM0002 go back with UPDATE ... SET div_hrs = NULL)

UPDATE press_production p
INNER JOIN machine_mst mc ON mc.machine_id = p.machine_id
INNER JOIN tbl_nbcl_wages_quality_mst q ON q.quality_id = p.quality_id
INNER JOIN payoprodpress o
    ON o.branch_id = p.branch_id AND o.FNEDate = p.prod_date AND o.WShift = p.shift
   AND o.MachCode = mc.machine_name AND o.QCode = q.quality_code AND o.Prod_HR = p.wk_hrs
SET p.div_hrs = o.Prod_DivHR
WHERE p.active = 1 AND p.div_hrs IS NULL AND o.Prod_DivHR <> p.divisible_hrs;

INSERT INTO press_production
    (branch_id, prod_date, shift, machine_id, quality_id, prod_qty, rate, wk_hrs, div_hrs, lost_hrs, remarks, active)
SELECT o.branch_id, o.FNEDate, o.WShift, mc.machine_id, q.quality_id, o.Prod_KG, o.Rate,
       o.Prod_HR, o.Prod_DivHR, o.Prod_LHR, 'PayOProdPress history', 1
FROM payoprodpress o
INNER JOIN dept_mst d ON d.dept_desc = 'FINISHING' AND d.dept_code = o.DeptCode
INNER JOIN machine_mst mc ON mc.dept_id = d.dept_id AND mc.machine_name = o.MachCode
INNER JOIN tbl_nbcl_wages_quality_mst q ON q.dept_id = d.dept_id AND q.quality_code = o.QCode
WHERE NOT EXISTS (
    SELECT 1 FROM (SELECT branch_id, prod_date FROM press_production) x
    WHERE x.branch_id = o.branch_id AND x.prod_date = o.FNEDate
)
ORDER BY o.FNEDate, o.WShift, o.LineID;
