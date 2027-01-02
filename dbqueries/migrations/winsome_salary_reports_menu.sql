-- Winsome portal: HRMS > Winsome Reports > Salary Reports, holding the legacy "Smart Eye Salary" report tree
-- (Check List, Abstract Report, Bonus), moved there from the STAFF menu. Pages and paths do not change.
-- Target DB: winsome ONLY. Run after winsome_staff_reports_menu.sql (do not rerun that one afterwards). Idempotent.
--
-- Rollback:
--   UPDATE menu_mst g JOIN menu_mst o ON o.menu_id = g.menu_parent_id AND o.menu_name = 'Salary Reports' JOIN menu_mst p ON p.menu_name = 'STAFF' AND p.menu_parent_id IS NULL SET g.menu_parent_id = p.menu_id, g.order_by = g.order_by + 20;
--   DELETE r FROM role_menu_map r JOIN menu_mst m ON m.menu_id = r.menu_id WHERE m.menu_name = 'Salary Reports';
--   DELETE FROM menu_mst WHERE menu_name = 'Salary Reports';

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'Salary Reports', NULL, 1, p.menu_id, 2, NULL, 1, 90
FROM menu_mst p
WHERE p.menu_path = 'hrms/winsomereports'
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_name = 'Salary Reports');

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT r.role_id, n.menu_id, r.access_type_id, r.updated_by, NOW()
FROM menu_mst n
JOIN role_menu_map r ON r.menu_id = n.menu_parent_id
WHERE n.menu_name = 'Salary Reports'
  AND NOT EXISTS (SELECT 1 FROM role_menu_map x WHERE x.role_id = r.role_id AND x.menu_id = n.menu_id);

UPDATE menu_mst g
JOIN menu_mst o ON o.menu_id = g.menu_parent_id AND o.menu_name = 'STAFF' AND o.menu_parent_id IS NULL
JOIN menu_mst n ON n.menu_name = 'Salary Reports'
SET g.menu_parent_id = n.menu_id, g.order_by = g.order_by - 20
WHERE g.menu_path IS NULL AND g.menu_name IN ('Check List', 'Abstract Report', 'Bonus');
