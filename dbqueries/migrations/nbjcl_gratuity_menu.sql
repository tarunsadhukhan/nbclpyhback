-- NBJCL portal menu "Gratuity" with the sub-menus of the legacy Smart-Eye menu, in its order.
-- Target DB: nbjcl ONLY. Run after migrate_gratuity_nbjcl.py. Pages: nxtfront
-- src/app/dashboardportal/gratuity/*, backend pyhback src/hrms/winsomeGratuity.py.
-- Same access as "Loan Transactions": role 13 parent view(1) + pages edit(4), role 35 view(1). Idempotent.
--
-- Rollback:
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst WHERE menu_path = 'gratuity' OR menu_path LIKE 'gratuity/%');
--   DELETE FROM menu_mst WHERE menu_path LIKE 'gratuity/%';
--   DELETE FROM menu_mst WHERE menu_path = 'gratuity';

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'Gratuity', 'gratuity', 1, NULL, 1, NULL, 1, NULL
WHERE NOT EXISTS (SELECT 1 FROM menu_mst WHERE menu_path = 'gratuity');

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT c.name, c.path, 1, p.menu_id, 2, NULL, 1, c.ord
FROM (SELECT 'TSW' name, 'gratuity/tsw' path, 10 ord
      UNION ALL SELECT 'Gratuity Calculation', 'gratuity/calculation', 20
      UNION ALL SELECT 'Gratuity STL', 'gratuity/stl', 30
      UNION ALL SELECT 'Gratuity Details', 'gratuity/details', 40
      UNION ALL SELECT 'Gratuity Payment Request', 'gratuity/paymentRequest', 50
      UNION ALL SELECT 'Gratuity Payment Approval', 'gratuity/paymentApproval', 60) c
JOIN menu_mst p ON p.menu_path = 'gratuity'
WHERE NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = c.path)
ORDER BY c.ord;

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT r.role_id, m.menu_id, IF(r.role_id = 13 AND m.menu_path <> 'gratuity', 4, 1), 4, NOW()
FROM menu_mst m
JOIN roles_mst r ON r.role_id IN (13, 35)
WHERE (m.menu_path = 'gratuity' OR m.menu_path LIKE 'gratuity/%')
  AND NOT EXISTS (SELECT 1 FROM role_menu_map x WHERE x.role_id = r.role_id AND x.menu_id = m.menu_id);
