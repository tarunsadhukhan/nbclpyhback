-- Portal menu "Winsome Salary" (Wages Menus > Winsome Salary) for the winsome tenant DB only.
-- Page: nxtfront src/app/dashboardportal/wagesmenus/winsomeSalary, backend src/hrms/winsomeSalaryProcess.py.
-- Roles copied from "Winsome Wages". No new tables: it uses PayMAtten, PayOSAL, PaySalary, PaySalaryPeriod. Idempotent.
INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'Winsome Salary', 'wagesmenus/winsomeSalary', 1, b.menu_parent_id, b.menu_type_id, b.menu_icon, b.module_mst_id, 4
FROM menu_mst b
WHERE b.menu_path = 'wagesmenus/winsomeWages'
  AND NOT EXISTS (SELECT 1 FROM menu_mst e WHERE e.menu_path = 'wagesmenus/winsomeSalary');

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT r.role_id, m.menu_id, r.access_type_id, r.updated_by, NOW()
FROM role_menu_map r
JOIN menu_mst b ON b.menu_id = r.menu_id AND b.menu_path = 'wagesmenus/winsomeWages'
JOIN menu_mst m ON m.menu_path = 'wagesmenus/winsomeSalary'
WHERE NOT EXISTS (SELECT 1 FROM role_menu_map x WHERE x.role_id = r.role_id AND x.menu_id = m.menu_id);
-- Rollback:
-- DELETE r FROM role_menu_map r JOIN menu_mst m ON m.menu_id = r.menu_id WHERE m.menu_path = 'wagesmenus/winsomeSalary';
-- DELETE FROM menu_mst WHERE menu_path = 'wagesmenus/winsomeSalary';
