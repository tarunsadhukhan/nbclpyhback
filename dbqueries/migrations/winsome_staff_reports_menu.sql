-- Winsome portal: report sub menus under STAFF (legacy report form "Smart Eye Salary", report master ORPSalary).
-- Target DB: winsome ONLY. The like-named Winsome Reports items (Bonus Register, Bonus Slip, New Loan Check List,
-- PF & ESI Payable) are the WORKERS' reports, so nothing is moved. Run after winsome_staff_menu.sql.
-- menu_name is unique: names the workers' menus already use carry "(Staff)".
-- Role 13: groups view(1), reports edit(4), as the rest of STAFF. Idempotent.
--
-- Rollback:
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst WHERE menu_path LIKE 'hrms/winsomereports/staff%');
--   DELETE FROM menu_mst WHERE menu_path LIKE 'hrms/winsomereports/staff%';
--   DELETE r FROM role_menu_map r JOIN menu_mst g ON g.menu_id = r.menu_id JOIN menu_mst p ON p.menu_id = g.menu_parent_id WHERE p.menu_name = 'STAFF' AND p.menu_parent_id IS NULL AND g.menu_path IS NULL AND g.menu_name IN ('Check List', 'Abstract Report', 'Bonus');
--   DELETE g FROM menu_mst g JOIN menu_mst p ON p.menu_id = g.menu_parent_id WHERE p.menu_name = 'STAFF' AND p.menu_parent_id IS NULL AND g.menu_path IS NULL AND g.menu_name IN ('Check List', 'Abstract Report', 'Bonus');

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT n.menu_name, NULL, 1, p.menu_id, 2, NULL, 1, n.order_by
FROM menu_mst p
JOIN (SELECT 'Check List' AS menu_name, 30 AS order_by
      UNION ALL SELECT 'Abstract Report', 40
      UNION ALL SELECT 'Bonus', 50) n
WHERE p.menu_name = 'STAFF' AND p.menu_path IS NULL AND p.menu_parent_id IS NULL
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_parent_id = p.menu_id AND m.menu_name = n.menu_name)
ORDER BY n.order_by;

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT n.menu_name, n.menu_path, 1, g.menu_id, 2, NULL, 1, n.order_by
FROM menu_mst p
JOIN menu_mst g ON g.menu_parent_id = p.menu_id AND g.menu_path IS NULL
JOIN (SELECT 'Check List' AS grp, 'Attendance Checklist (Staff)' AS menu_name, 'hrms/winsomereports/staffCheckList/attendanceChecklist' AS menu_path, 10 AS order_by
      UNION ALL SELECT 'Check List', 'Salary Sheet', 'hrms/winsomereports/staffCheckList/salarySheet', 20
      UNION ALL SELECT 'Check List', 'Salary Slip', 'hrms/winsomereports/staffCheckList/salarySlip', 30
      UNION ALL SELECT 'Check List', 'New Loan Checklist', 'hrms/winsomereports/staffCheckList/newLoanChecklist', 40
      UNION ALL SELECT 'Abstract Report', 'Monthly Abstract', 'hrms/winsomereports/staffAbstractReport/monthlyAbstract', 10
      UNION ALL SELECT 'Abstract Report', 'Staff PF & ESI Payable [ Month Wise ]', 'hrms/winsomereports/staffAbstractReport/pfEsiPayableMonthWise', 20
      UNION ALL SELECT 'Bonus', 'Bonus Register (Staff)', 'hrms/winsomereports/staffBonus/bonusRegister', 10
      UNION ALL SELECT 'Bonus', 'Bonus Slip (Staff)', 'hrms/winsomereports/staffBonus/bonusSlip', 20) n ON n.grp = g.menu_name
WHERE p.menu_name = 'STAFF' AND p.menu_path IS NULL AND p.menu_parent_id IS NULL
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = n.menu_path)
ORDER BY g.order_by, n.order_by;

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT 13, m.menu_id, CASE WHEN m.menu_path IS NULL THEN 1 ELSE 4 END, 4, NOW()
FROM menu_mst m
LEFT JOIN menu_mst p ON p.menu_id = m.menu_parent_id
WHERE (m.menu_path LIKE 'hrms/winsomereports/staff%'
       OR (p.menu_name = 'STAFF' AND p.menu_parent_id IS NULL AND m.menu_path IS NULL
           AND m.menu_name IN ('Check List', 'Abstract Report', 'Bonus')))
  AND NOT EXISTS (SELECT 1 FROM role_menu_map r WHERE r.role_id = 13 AND r.menu_id = m.menu_id);
