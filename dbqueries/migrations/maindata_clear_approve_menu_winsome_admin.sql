-- Production central DB `maindata` (DATABASE_DEFAULT of the nbclerp containers that
-- serve *.punrasargroup.com). nbclmain (dev, :8010) already has both changes.
--
-- 1. Tenant Admin sidebar: "Clear Approve" under "User Management Portal" (6), given to
--    every admin role that has User Management (23): same as clear_approve_admin_menu.sql.
-- 2. The Winsome tenant admin (con_user_id 24, sls@vowerp.com, org 2) gets role 3
--    (SuperAdmin), as in nbclmain; without a role its admin sidebar is empty. Needed
--    once winsome.punrasargroup.com is served by the nbclerp stack (2026-12-17).
--
-- Rollback:
--   DELETE FROM con_user_role_mapping WHERE con_user_id = 24 AND con_role_id = 3;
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

INSERT INTO con_user_role_mapping (con_role_id, con_user_id, created_date_time, created_by)
SELECT 3, 24, NOW(), 4
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM con_user_role_mapping WHERE con_user_id = 24);
