-- Winsome portal menu "Winsome Entries": the sub-menus of the legacy Smart-Eye Winsome menu "Entry", in its order.
-- Target DB: winsome ONLY.
-- Existing menus that match a legacy entry are MOVED here (same menu_id, so their role access is kept):
--   1025 Delete Registration       HRMS Master -> here
--   1017 Holiday Process/Entry     Wages Menus -> here   (one page for legacy Holiday Process + Holiday Entry - Manual)
--   1020 Gate Pass/Corrections     HRMS        -> here, as Attendance Correction
--   1018 Adjustment Entries        Wages Menus -> here, as Wages Adjustment
--   1015 Daily Attendance Process  Wages Menus -> here, as Daily Wages Process
-- The last three had no page behind their old path. Rows are matched by path, not id. Idempotent.
-- Role 13 gets the same access as the other Winsome menus: parent view(1), pages edit(4).
--
-- Rollback:
--   UPDATE menu_mst SET menu_parent_id = 762, order_by = 8 WHERE menu_path = 'hrmsmasters/deleteRegistration';
--   UPDATE menu_mst SET menu_parent_id = 1014, order_by = 210 WHERE menu_path = 'hrms/holidayProcessEntry';
--   UPDATE menu_mst SET menu_parent_id = 741, order_by = 210, menu_name = 'Gate Pass/Corrections', menu_path = 'hrms/gatePasscorrection' WHERE menu_id = 1020;
--   UPDATE menu_mst SET menu_parent_id = 1014, order_by = 210, menu_name = 'Adjustment Entries', menu_path = 'hrms/adjustmentEntries' WHERE menu_id = 1018;
--   UPDATE menu_mst SET menu_parent_id = 1014, order_by = 2, menu_name = 'Daily Attendance Process', menu_path = 'wagesmenus/daily_wagesProcess' WHERE menu_id = 1015;
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst WHERE menu_name = 'Winsome Entries' OR (menu_path LIKE 'winsomeEntries/%' AND menu_id NOT IN (1015, 1018, 1020)));
--   DELETE FROM menu_mst WHERE menu_name = 'Winsome Entries' OR (menu_path LIKE 'winsomeEntries/%' AND menu_id NOT IN (1015, 1018, 1020));

-- group row: NULL path (a path makes the sidebar navigate to a page that does not exist)
INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'Winsome Entries', NULL, 1, NULL, 1, NULL, 1, NULL
WHERE NOT EXISTS (SELECT 1 FROM menu_mst WHERE menu_name = 'Winsome Entries');

UPDATE menu_mst SET menu_name = 'Attendance Correction', menu_path = 'winsomeEntries/attendanceCorrection'
WHERE menu_path = 'hrms/gatePasscorrection';
UPDATE menu_mst SET menu_name = 'Wages Adjustment', menu_path = 'winsomeEntries/wagesAdjustment'
WHERE menu_path = 'hrms/adjustmentEntries';
UPDATE menu_mst SET menu_name = 'Daily Wages Process', menu_path = 'winsomeEntries/dailyWagesProcess'
WHERE menu_path = 'wagesmenus/daily_wagesProcess';

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT c.name, c.path, 1, p.menu_id, 2, NULL, 1, c.ord
FROM (SELECT 'Manual Entry' name, 'winsomeEntries/manualEntry' path, 20 ord
      UNION ALL SELECT 'Layoff Entry', 'winsomeEntries/layoffEntry', 30
      UNION ALL SELECT 'ESI Leave Entry', 'winsomeEntries/esiLeaveEntry', 70
      UNION ALL SELECT 'Auth. Leave Entry', 'winsomeEntries/authLeaveEntry', 80
      UNION ALL SELECT 'Leave Dashboard', 'winsomeEntries/leaveDashboard', 90
      UNION ALL SELECT 'PL / CL', 'winsomeEntries/plCl', 100) c
JOIN menu_mst p ON p.menu_name = 'Winsome Entries'
WHERE NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = c.path)
ORDER BY c.ord;

-- the derived table lets MySQL read menu_mst while updating it (error 1093)
UPDATE menu_mst
SET menu_parent_id = (SELECT menu_id FROM (SELECT menu_id FROM menu_mst WHERE menu_name = 'Winsome Entries') p),
    order_by = CASE menu_path
        WHEN 'winsomeEntries/attendanceCorrection' THEN 10
        WHEN 'winsomeEntries/wagesAdjustment' THEN 40
        WHEN 'hrmsmasters/deleteRegistration' THEN 50
        WHEN 'winsomeEntries/dailyWagesProcess' THEN 60
        WHEN 'hrms/holidayProcessEntry' THEN 110 END
WHERE menu_path IN ('winsomeEntries/attendanceCorrection', 'winsomeEntries/wagesAdjustment',
                    'hrmsmasters/deleteRegistration', 'winsomeEntries/dailyWagesProcess', 'hrms/holidayProcessEntry');

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT 13, m.menu_id, CASE WHEN m.menu_name = 'Winsome Entries' THEN 1 ELSE 4 END, 4, NOW()
FROM menu_mst m
WHERE (m.menu_name = 'Winsome Entries' OR m.menu_path LIKE 'winsomeEntries/%')
  AND NOT EXISTS (SELECT 1 FROM role_menu_map r WHERE r.role_id = 13 AND r.menu_id = m.menu_id);
