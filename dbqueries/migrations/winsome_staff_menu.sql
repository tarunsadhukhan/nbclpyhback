-- Winsome portal menu "STAFF" (legacy Smart-Eye Winsome menu STAFF): Salary Rate Setup, Staff Attendance.
-- Target DB: winsome ONLY. No existing menu matches these two, so nothing is moved.
-- Role 13: parent view(1), pages edit(4), as Winsome Entries. Idempotent.
--
-- Rollback:
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst WHERE menu_path LIKE 'winsomeStaff/%' OR (menu_name = 'STAFF' AND menu_path IS NULL AND menu_parent_id IS NULL));
--   DELETE FROM menu_mst WHERE menu_path LIKE 'winsomeStaff/%' OR (menu_name = 'STAFF' AND menu_path IS NULL AND menu_parent_id IS NULL);

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'STAFF', NULL, 1, NULL, 1, NULL, 1, NULL
WHERE NOT EXISTS (SELECT 1 FROM menu_mst WHERE menu_name = 'STAFF' AND menu_path IS NULL AND menu_parent_id IS NULL);

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT n.menu_name, n.menu_path, 1, p.menu_id, 2, NULL, 1, n.order_by
FROM menu_mst p
JOIN (SELECT 'Salary Rate Setup' AS menu_name, 'winsomeStaff/salaryRateSetup' AS menu_path, 10 AS order_by
      UNION ALL SELECT 'Staff Attendance', 'winsomeStaff/staffAttendance', 20) n
WHERE p.menu_name = 'STAFF' AND p.menu_path IS NULL AND p.menu_parent_id IS NULL
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = n.menu_path)
ORDER BY n.order_by;

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT 13, m.menu_id, CASE WHEN m.menu_path IS NULL THEN 1 ELSE 4 END, 4, NOW()
FROM menu_mst m
WHERE (m.menu_path LIKE 'winsomeStaff/%' OR (m.menu_name = 'STAFF' AND m.menu_path IS NULL AND m.menu_parent_id IS NULL))
  AND NOT EXISTS (SELECT 1 FROM role_menu_map r WHERE r.role_id = 13 AND r.menu_id = m.menu_id);
