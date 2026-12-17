-- Tenant Admin sidebar: "Clear Approve" under "User Management Portal" (con_menu_id 6),
-- next to "User Management" (23). Page: /dashboardadmin/clearApprove.
-- Given to every admin role that already has User Management (23).
--
-- Central DB (DATABASE_DEFAULT: nbclmain here; vowconsole3 on vowerp installs).
-- nbjcl and winsome admins both use role 3 (SuperAdmin).
--
-- Rollback:
--   DELETE FROM con_role_menu_map WHERE con_menu_id =
--       (SELECT con_menu_id FROM con_menu_master WHERE con_menu_path = '/dashboardadmin/clearApprove');
--   DELETE FROM con_menu_master WHERE con_menu_path = '/dashboardadmin/clearApprove';

INSERT INTO con_menu_master (con_menu_name, con_menu_parent_id, active, con_menu_path, con_menu_icon, order_by)
SELECT 'Clear Approve', 6, 1, '/dashboardadmin/clearApprove', NULL, NULL
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM con_menu_master WHERE con_menu_path = '/dashboardadmin/clearApprove');

INSERT INTO con_role_menu_map (con_role_id, con_menu_id)
SELECT DISTINCT um.con_role_id, ca.con_menu_id
FROM con_role_menu_map um
JOIN con_menu_master ca ON ca.con_menu_path = '/dashboardadmin/clearApprove'
WHERE um.con_menu_id = 23
  AND NOT EXISTS (SELECT 1 FROM con_role_menu_map x
                  WHERE x.con_role_id = um.con_role_id AND x.con_menu_id = ca.con_menu_id);
