-- Winsome portal: HRMS > Winsome Reports > Attendance Register (Winsome) > Hands Summary Report HO.
-- Target DB: winsome ONLY. Page = the generic winsomereports page; report key attendanceRegister/handsSummaryReportHo
-- (src/hrms/winsomereports/attendance.py). Role 13 gets edit (4), like the other Attendance Register reports.
-- The new mapping gets the highest role_menu_mapping_id, so it shows last in the group (after Dept. Wise Ocp. Wise Hands Summary).
-- Idempotent.
--
-- Rollback:
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst WHERE menu_path = 'hrms/winsomereports/attendanceRegister/handsSummaryReportHo');
--   DELETE FROM menu_mst WHERE menu_path = 'hrms/winsomereports/attendanceRegister/handsSummaryReportHo';

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by, report)
SELECT 'Hands Summary Report HO', 'hrms/winsomereports/attendanceRegister/handsSummaryReportHo', 1, p.menu_id, NULL, 'assessment', NULL, 120, 1
FROM menu_mst p
WHERE p.menu_name = 'Attendance Register (Winsome)' AND p.menu_path IS NULL
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = 'hrms/winsomereports/attendanceRegister/handsSummaryReportHo');

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT 13, m.menu_id, 4, 4, NOW()
FROM menu_mst m
WHERE m.menu_path = 'hrms/winsomereports/attendanceRegister/handsSummaryReportHo'
  AND NOT EXISTS (SELECT 1 FROM role_menu_map r WHERE r.role_id = 13 AND r.menu_id = m.menu_id);
