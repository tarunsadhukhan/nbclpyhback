-- NBJCL Reports > Daily Shift Wise Hands (legacy workbook "DLY HAND.xlsx", sheet FINAL).
-- Target: nbjcl only. The report's layout tables: nbjcl_hands_complement_tables.sql.
--
-- Menu leaf under HRMS > NBJCL Reports > Attendance Register (last), granted like the other NBJCL attendance
--    reports (copied from 'Department Wise Summary (NBJCL)').
--
-- Rollback:
--   DELETE r FROM role_menu_map r JOIN menu_mst m ON m.menu_id = r.menu_id
--    WHERE m.menu_path = 'hrms/nbjclreports/attendanceRegister/dailyShiftWiseHands';
--   DELETE FROM menu_mst WHERE menu_path = 'hrms/nbjclreports/attendanceRegister/dailyShiftWiseHands';

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by, report)
SELECT 'Daily Shift Wise Hands', 'hrms/nbjclreports/attendanceRegister/dailyShiftWiseHands', 1, g.menu_id,
       NULL, 'assessment', NULL, 170, 1
  FROM menu_mst h
  JOIN menu_mst g ON g.menu_parent_id = h.menu_id AND g.menu_name IN ('Attendance Register', 'Attendance Register (NBJCL)')
 WHERE h.menu_path = 'hrms/nbjclreports'
   AND NOT EXISTS (SELECT 1 FROM menu_mst WHERE menu_path = 'hrms/nbjclreports/attendanceRegister/dailyShiftWiseHands');

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by)
SELECT s.role_id, n.menu_id, s.access_type_id, 1
  FROM role_menu_map s
  JOIN menu_mst src ON src.menu_id = s.menu_id AND src.menu_path = 'hrms/nbjclreports/attendanceRegister/departmentWiseSummary'
  JOIN menu_mst n ON n.menu_path = 'hrms/nbjclreports/attendanceRegister/dailyShiftWiseHands'
 WHERE NOT EXISTS (SELECT 1 FROM role_menu_map x WHERE x.role_id = s.role_id AND x.menu_id = n.menu_id);
