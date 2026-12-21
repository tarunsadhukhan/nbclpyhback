-- HRMS > Daily Hands Entry: hands typed in by hand per date for the staff rows of NBJCL Reports >
-- Attendance Register > Daily Shift Wise Hands (201 CLERK ... 303 Cont.Labour), as the legacy workbook
-- "DLY HAND.xlsx" (sheet FINAL) had them typed. The report adds these to the hands it counts from attendance.
-- Target DB: nbjcl ONLY (the hands_complement_* tables exist there). Run once: the ALTER is not repeatable.
--
--   hands_complement_row_mst.manual_entry  1 = the row is offered on the entry screen (sections 2-4)
--   hands_complement_manual_col            report columns that belong to no category (V, as on the workbook)
--   hands_complement_manual                the entered hands: one value per date / row / main shift / column
--
-- Rollback:
--   DELETE FROM role_menu_map WHERE menu_id = (SELECT menu_id FROM (SELECT menu_id FROM menu_mst
--     WHERE menu_path = 'hrms/dailyHandsEntry') x);
--   DELETE FROM menu_mst WHERE menu_path = 'hrms/dailyHandsEntry';
--   UPDATE menu_mst SET order_by = 2 WHERE menu_path = 'hrms/hrmsreports';
--   DROP TABLE hands_complement_manual;
--   DROP TABLE hands_complement_manual_col;
--   ALTER TABLE hands_complement_row_mst DROP COLUMN manual_entry;

ALTER TABLE hands_complement_row_mst ADD COLUMN manual_entry INT NOT NULL DEFAULT 0;

UPDATE hands_complement_row_mst r
  JOIN hands_complement_section_mst s ON s.section_id = r.section_id
   SET r.manual_entry = 1
 WHERE s.branch_id = 87 AND s.section_order IN (2, 3, 4);

CREATE TABLE IF NOT EXISTS hands_complement_manual_col (
    branch_id INT NOT NULL,
    abbr      VARCHAR(20) NOT NULL,
    col_order INT NOT NULL,
    PRIMARY KEY (branch_id, abbr)
);

-- V sits between RB (40) and EXT (60), as columns H / I of the workbook
INSERT INTO hands_complement_manual_col (branch_id, abbr, col_order)
SELECT 87, 'V', 50 FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM hands_complement_manual_col WHERE branch_id = 87 AND abbr = 'V');

CREATE TABLE IF NOT EXISTS hands_complement_manual (
    hands_manual_id INT NOT NULL AUTO_INCREMENT,
    branch_id       INT NOT NULL,
    entry_date      DATE NOT NULL,
    row_id          INT NOT NULL,
    shift_name      VARCHAR(5) NOT NULL,
    abbr            VARCHAR(20) NOT NULL,
    hands           DECIMAL(10, 2) NOT NULL,
    PRIMARY KEY (hands_manual_id),
    UNIQUE KEY uq_hcm (branch_id, entry_date, row_id, shift_name, abbr),
    CONSTRAINT fk_hcm_row FOREIGN KEY (row_id) REFERENCES hands_complement_row_mst (row_id)
);

-- Menu: HRMS > Daily Hands Entry, directly below Attendance Calendar (siblings sort by order_by, menu_id:
-- HRMS Reports moves from 2 to 3 so the new row lands between it and Attendance Calendar).
UPDATE menu_mst SET order_by = 3 WHERE menu_path = 'hrms/hrmsreports' AND order_by = 2;

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'Daily Hands Entry', 'hrms/dailyHandsEntry', 1, p.menu_parent_id, p.menu_type_id, NULL, p.module_mst_id, 2
  FROM menu_mst p
 WHERE p.menu_path = 'hrms/attendanceCalendar'
   AND NOT EXISTS (SELECT 1 FROM menu_mst WHERE menu_path = 'hrms/dailyHandsEntry');

-- Roles as Attendance Calendar (13 slssuperadmin edit, 28 edit, 21 / 35 view)
INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT rm.role_id, n.menu_id, rm.access_type_id, 4, NOW()
  FROM role_menu_map rm
  JOIN menu_mst a ON a.menu_id = rm.menu_id AND a.menu_path = 'hrms/attendanceCalendar'
  JOIN menu_mst n ON n.menu_path = 'hrms/dailyHandsEntry'
 WHERE NOT EXISTS (SELECT 1 FROM role_menu_map x WHERE x.role_id = rm.role_id AND x.menu_id = n.menu_id);

-- ── Sidebar position (applied to nbjcl 2026-12-21, after the above) ─────────
-- The portal sidebar lists a role's menus in role_menu_map.role_menu_mapping_id order (get_portal_user_menus
-- has no ORDER BY), so the new mapping (largest id) landed last under HRMS. The HRMS siblings after
-- Attendance Calendar got new ids above it, keeping their own order; nothing references these ids.
-- Old -> new role_menu_mapping_id (role: menu):
--   13: HRMS Reports 8671->9019, Attendance Open Close 8691->9020, Gate Pass/Corrections 8714->9021,
--       NBJCL Reports 8722->9022, NBJCL Query Manager 8889->9023
--   21: HRMS Reports 4368->9024, NBJCL Reports 8829->9025
--   28: HRMS Reports 5032->9026, NBJCL Reports 8831->9027
--   35: HRMS Reports 8469->9028, Gate Pass/Corrections 8511->9029, NBJCL Reports 8519->9030,
--       NBJCL Query Manager 8888->9031
-- Rollback: UPDATE role_menu_map SET role_menu_mapping_id = <old> WHERE role_menu_mapping_id = <new>; per pair.
-- The menu was later renamed by hand to 'Daily Other Hands Entry' (path unchanged).
