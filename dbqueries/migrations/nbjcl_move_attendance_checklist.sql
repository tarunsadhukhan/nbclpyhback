-- nbjcl: move "Attendance Checklist" (menu_mst 971) from HRMS > HRMS Reports (955)
-- to HRMS > NBJCL Reports (1112) > Attendance Register (NBJCL) (1113), last in the group.
-- The page path (hrms/attendanceChecklist) is unchanged.
--
-- A report is reachable only when the role holds every parent in the sidebar tree.
-- Roles 21 (viewer), 28 (attuserjuterole) and 29 (attuserbtgrole) see the checklist
-- today through 955 but do not hold 1112 / 1113, so they get read access (1) to those
-- two groups; they still see only the reports they are granted one by one.
-- Roles 13 and 35 already hold both groups. updated_by 4 = the tenant admin, as on the
-- existing grants.
--
-- Rollback:
--   UPDATE menu_mst SET menu_parent_id = 955, order_by = 85 WHERE menu_id = 971;
--   DELETE FROM role_menu_map WHERE role_id IN (21, 28, 29) AND menu_id IN (1112, 1113);

UPDATE menu_mst SET menu_parent_id = 1113, order_by = 180 WHERE menu_id = 971;

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT r.role_id, m.menu_id, 1, 4, NOW()
FROM (SELECT 21 AS role_id UNION ALL SELECT 28 UNION ALL SELECT 29) r
CROSS JOIN (SELECT 1112 AS menu_id UNION ALL SELECT 1113) m
WHERE NOT EXISTS (SELECT 1 FROM role_menu_map x
                  WHERE x.role_id = r.role_id AND x.menu_id = m.menu_id);
