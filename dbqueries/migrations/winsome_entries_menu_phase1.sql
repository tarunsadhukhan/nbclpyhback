-- Winsome portal menu "Winsome Entries", phase 1: only the sub-menus that have a working page.
-- Target DB: winsome ONLY. winsome_entries_menu.sql adds the rest later and can be run after this one.
--   new    Layoff Entry
--   moved  1018 Adjustment Entries -> Wages Adjustment, 1025 Delete Registration, 1017 Holiday Process/Entry,
--          777 Attendance Calendar (from HRMS; roles 21 and 28 have no Winsome Entries, they see it at top level),
--          766 Leave Request (from HRMS; same for roles 17 and 21)
-- Role 13: parent view(1), pages edit(4), as the other Winsome menus. Idempotent.
--
-- Rollback:
--   UPDATE menu_mst SET menu_parent_id = 741, order_by = 8 WHERE menu_id = 766;
--   UPDATE menu_mst SET menu_parent_id = 741, order_by = 2 WHERE menu_id = 777;
--   UPDATE menu_mst SET menu_parent_id = 762, order_by = 8 WHERE menu_id = 1025;
--   UPDATE menu_mst SET menu_parent_id = 1014, order_by = 210 WHERE menu_id = 1017;
--   UPDATE menu_mst SET menu_parent_id = 1014, order_by = 210, menu_name = 'Adjustment Entries', menu_path = 'hrms/adjustmentEntries' WHERE menu_id = 1018;
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst WHERE menu_name = 'Winsome Entries' OR menu_path = 'winsomeEntries/layoffEntry');
--   DELETE FROM menu_mst WHERE menu_name = 'Winsome Entries' OR menu_path = 'winsomeEntries/layoffEntry';

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'Winsome Entries', NULL, 1, NULL, 1, NULL, 1, NULL
WHERE NOT EXISTS (SELECT 1 FROM menu_mst WHERE menu_name = 'Winsome Entries');

UPDATE menu_mst SET menu_name = 'Wages Adjustment', menu_path = 'winsomeEntries/wagesAdjustment'
WHERE menu_path = 'hrms/adjustmentEntries';

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'Layoff Entry', 'winsomeEntries/layoffEntry', 1, p.menu_id, 2, NULL, 1, 30
FROM menu_mst p WHERE p.menu_name = 'Winsome Entries'
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = 'winsomeEntries/layoffEntry');

UPDATE menu_mst
SET menu_parent_id = (SELECT menu_id FROM (SELECT menu_id FROM menu_mst WHERE menu_name = 'Winsome Entries') p),
    order_by = CASE menu_path WHEN 'winsomeEntries/wagesAdjustment' THEN 40
        WHEN 'hrmsmasters/deleteRegistration' THEN 50 WHEN 'hrms/holidayProcessEntry' THEN 110 END
WHERE menu_path IN ('winsomeEntries/wagesAdjustment', 'hrmsmasters/deleteRegistration', 'hrms/holidayProcessEntry');

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT 13, m.menu_id, CASE WHEN m.menu_name = 'Winsome Entries' THEN 1 ELSE 4 END, 4, NOW()
FROM menu_mst m
WHERE (m.menu_name = 'Winsome Entries' OR m.menu_path LIKE 'winsomeEntries/%')
  AND NOT EXISTS (SELECT 1 FROM role_menu_map r WHERE r.role_id = 13 AND r.menu_id = m.menu_id);

UPDATE menu_mst
SET menu_parent_id = (SELECT menu_id FROM (SELECT menu_id FROM menu_mst WHERE menu_name = 'Winsome Entries') p), order_by = 5
WHERE menu_path = 'hrms/attendanceCalendar';

UPDATE menu_mst
SET menu_parent_id = (SELECT menu_id FROM (SELECT menu_id FROM menu_mst WHERE menu_name = 'Winsome Entries') p), order_by = 65
WHERE menu_path = 'hrms/LeaveRequest';
