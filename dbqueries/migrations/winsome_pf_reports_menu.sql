-- Winsome portal: report sub menus under Provident Fund (legacy report form "Smart Eye Provident Fund", master ORPPF).
-- Target DB: winsome ONLY. Run after winsome_pf_menu.sql.
-- PF Slip and PF Card exist already (Winsome Reports > PF & ESI Reports) and are MOVED here; the other 7 are new.
-- "Provident Fund Reports" carries "(Winsome)": menu_name is unique and the NBJCL group has the plain name.
-- Role 13: groups view(1), reports edit(4). Idempotent.
--
-- Rollback:
--   UPDATE menu_mst c JOIN menu_mst p ON p.menu_name = 'PF & ESI Reports' SET c.menu_parent_id = p.menu_id, c.order_by = 60 WHERE c.menu_path = 'hrms/winsomereports/pfAndEsiReports/employeeProvidentFundStatementPfSlip';
--   UPDATE menu_mst c JOIN menu_mst p ON p.menu_name = 'PF & ESI Reports' SET c.menu_parent_id = p.menu_id, c.order_by = 50 WHERE c.menu_path = 'hrms/winsomereports/pfAndEsiReports/pfEmpWiseMonthWiseTransactionPfCard';
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst WHERE menu_path LIKE 'hrms/winsomereports/providentFundReports/%' OR menu_path LIKE 'hrms/winsomereports/nonRefundableLoan/%' OR (menu_path IS NULL AND menu_name IN ('Provident Fund Reports (Winsome)', 'Non-Refundable Loan')));
--   DELETE FROM menu_mst WHERE menu_path LIKE 'hrms/winsomereports/providentFundReports/%' OR menu_path LIKE 'hrms/winsomereports/nonRefundableLoan/%' OR (menu_path IS NULL AND menu_name IN ('Provident Fund Reports (Winsome)', 'Non-Refundable Loan'));

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT n.menu_name, NULL, 1, p.menu_id, 2, NULL, 1, n.order_by
FROM menu_mst p
JOIN (SELECT 'Provident Fund Reports (Winsome)' AS menu_name, 40 AS order_by
      UNION ALL SELECT 'Non-Refundable Loan', 50) n
WHERE p.menu_name = 'Provident Fund' AND p.menu_path IS NULL AND p.menu_parent_id IS NULL
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_name = n.menu_name)
ORDER BY n.order_by;

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT n.menu_name, n.menu_path, 1, g.menu_id, 2, NULL, 1, n.order_by
FROM menu_mst g
JOIN (SELECT 'Provident Fund Reports (Winsome)' AS grp, 'PF Settlement Register' AS menu_name, 'hrms/winsomereports/providentFundReports/pfSettlementRegister' AS menu_path, 10 AS order_by
      UNION ALL SELECT 'Provident Fund Reports (Winsome)', 'PF Final Paid Register', 'hrms/winsomereports/providentFundReports/pfFinalPaidRegister', 20
      UNION ALL SELECT 'Provident Fund Reports (Winsome)', 'PF Final Unpaid Register', 'hrms/winsomereports/providentFundReports/pfFinalUnpaidRegister', 30
      UNION ALL SELECT 'Provident Fund Reports (Winsome)', 'PF Trans Register Details', 'hrms/winsomereports/providentFundReports/pfTransRegisterDetails', 40
      UNION ALL SELECT 'Provident Fund Reports (Winsome)', 'PF PaySlip Monthly', 'hrms/winsomereports/providentFundReports/pfPaySlipMonthly', 70
      UNION ALL SELECT 'Provident Fund Reports (Winsome)', 'PF PaySlip Yearly', 'hrms/winsomereports/providentFundReports/pfPaySlipYearly', 80
      UNION ALL SELECT 'Non-Refundable Loan', 'NR Loan Register', 'hrms/winsomereports/nonRefundableLoan/nrLoanRegister', 10) n ON n.grp = g.menu_name
WHERE g.menu_path IS NULL
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = n.menu_path)
ORDER BY g.order_by, n.order_by;

UPDATE menu_mst c
JOIN menu_mst g ON g.menu_name = 'Provident Fund Reports (Winsome)' AND g.menu_path IS NULL
SET c.menu_parent_id = g.menu_id,
    c.order_by = IF(c.menu_path LIKE '%PfSlip', 50, 60)
WHERE c.menu_path IN ('hrms/winsomereports/pfAndEsiReports/employeeProvidentFundStatementPfSlip',
                      'hrms/winsomereports/pfAndEsiReports/pfEmpWiseMonthWiseTransactionPfCard');

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT 13, m.menu_id, CASE WHEN m.menu_path IS NULL THEN 1 ELSE 4 END, 4, NOW()
FROM menu_mst m
WHERE (m.menu_path LIKE 'hrms/winsomereports/providentFundReports/%' OR m.menu_path LIKE 'hrms/winsomereports/nonRefundableLoan/%'
       OR (m.menu_path IS NULL AND m.menu_name IN ('Provident Fund Reports (Winsome)', 'Non-Refundable Loan')))
  AND NOT EXISTS (SELECT 1 FROM role_menu_map r WHERE r.role_id = 13 AND r.menu_id = m.menu_id);
