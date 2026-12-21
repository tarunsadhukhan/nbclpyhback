-- NBJCL portal: HRMS > NBJCL Reports > Attendance Register (NBJCL) > Hands Summary Report HO.
-- Target DB: nbjcl ONLY. Page = nbjclreports/attendanceRegister/[report]; report key handsSummaryReportHo
-- (src/hrms/nbjclAttendanceReports.py -> src/hrms/nbjclreports/hands_ho.py). Needs table hands_summary_ho_input
-- (hands_summary_ho_input.sql). Roles as the other Attendance Register reports: 13 edit (4), 35 view (1).
-- The new mappings get the highest role_menu_mapping_id, so the menu shows last in the group.
-- Idempotent.
--
-- Rollback:
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst WHERE menu_path = 'hrms/nbjclreports/attendanceRegister/handsSummaryReportHo');
--   DELETE FROM menu_mst WHERE menu_path = 'hrms/nbjclreports/attendanceRegister/handsSummaryReportHo';

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by, report)
SELECT 'Hands Summary Report HO', 'hrms/nbjclreports/attendanceRegister/handsSummaryReportHo', 1, p.menu_id, NULL, 'assessment', NULL, 190, 1
FROM menu_mst p
WHERE p.menu_name = 'Attendance Register (NBJCL)' AND p.menu_path IS NULL
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = 'hrms/nbjclreports/attendanceRegister/handsSummaryReportHo');

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT g.role_id, m.menu_id, g.access_type_id, 4, NOW()
FROM menu_mst m
JOIN (SELECT 13 AS role_id, 4 AS access_type_id UNION ALL SELECT 35, 1) g
WHERE m.menu_path = 'hrms/nbjclreports/attendanceRegister/handsSummaryReportHo'
  AND NOT EXISTS (SELECT 1 FROM role_menu_map r WHERE r.role_id = g.role_id AND r.menu_id = m.menu_id);
