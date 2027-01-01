-- Portal menu HRMS > Process Reports > Winsome Attendance Process (Bulk), winsome tenant DB only.
-- Page: nxtfront hrms/processReports/winsomeAttendanceProcessBulk, backend src/hrms/winsomeAttenBulk.py.
-- Roles copied from "Attendance Process - BULK". Idempotent.
INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'Winsome Attendance Process (Bulk)', 'hrms/processReports/winsomeAttendanceProcessBulk', 1, b.menu_parent_id,
       b.menu_type_id, b.menu_icon, b.module_mst_id, 3
FROM menu_mst b
WHERE b.menu_path = 'hrms/processReports/attendanceProcessBulk'
  AND NOT EXISTS (SELECT 1 FROM menu_mst e WHERE e.menu_path = 'hrms/processReports/winsomeAttendanceProcessBulk');

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT r.role_id, m.menu_id, r.access_type_id, r.updated_by, NOW()
FROM role_menu_map r
JOIN menu_mst b ON b.menu_id = r.menu_id AND b.menu_path = 'hrms/processReports/attendanceProcessBulk'
JOIN menu_mst m ON m.menu_path = 'hrms/processReports/winsomeAttendanceProcessBulk'
WHERE NOT EXISTS (SELECT 1 FROM role_menu_map x WHERE x.role_id = r.role_id AND x.menu_id = m.menu_id);
-- Rollback:
-- DELETE r FROM role_menu_map r JOIN menu_mst m ON m.menu_id = r.menu_id
--   WHERE m.menu_path = 'hrms/processReports/winsomeAttendanceProcessBulk';
-- DELETE FROM menu_mst WHERE menu_path = 'hrms/processReports/winsomeAttendanceProcessBulk';
