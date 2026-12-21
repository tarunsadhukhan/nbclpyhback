-- NBJCL "Query Manager" (legacy Smart-Eye Northbrook QueryManager: OQCN categories, OUQR queries, OUQP params).
-- Target DB: nbjcl ONLY. Backend src/hrms/nbjclQueryManager.py + src/hrms/nbjclqm/, frontend
-- nbclnxtfront src/app/dashboardportal/hrms/hrmsreports/queryManager/*. Idempotent.
--
-- 1. ATTEN (legacy attendance copy, 2019-11-17 .. 2026-10-09) gets an index on WDate: every attendance query
--    filters on it, and the table has ~2M rows.
-- 2. vw_qm_atten: legacy ATTEN rows before the web cut-over (2026-07-01, the first daily_attendance day of
--    branch 87) plus the web's approved daily_attendance rows from then on, in the ATTEN shape:
--      WShift = spell_code, dept_code = dept_mst.dept_code, ocp_code = designation_mst.occu_code,
--      work_type R/C/O = DUTY/VOUCHER/OT, Work_HR = working - idle hours, GatePass_HR = idle hours,
--      Night_HR = C-shift Work_HR x 0.0625 (depts 16, 17) or 0.066667 (the web wages rule),
--      HeadCount = (Work_HR + Night_HR) / 8, mch1/mch2 = the first two machines of daily_ebmc_attendance.
--    Wage amounts (FBasic_Amt ...) were legacy attendance-process outputs and are 0 on web rows.
-- 3. vw_qm_attendance_report: the legacy AttendanceReport view over vw_qm_atten (same joins and columns).
-- 4. Portal menu, laid out like NBJCL Reports: HRMS > HRMS Reports > NBJCL Query Manager (landing) > eight
--    category groups > one page per saved query (59); roles 13 (edit) and 35 (view), as NBJCL Master Data.
--    HRMS Reports itself is already mapped to those roles.
--
-- Rollback:
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst
--     WHERE menu_path LIKE 'hrms/hrmsreports/queryManager%' OR menu_name LIKE '% (Query Manager)');
--   DELETE FROM menu_mst WHERE menu_path LIKE 'hrms/hrmsreports/queryManager/%';
--   DELETE FROM menu_mst WHERE menu_name LIKE '% (Query Manager)' AND menu_path IS NULL;
--   DELETE FROM menu_mst WHERE menu_path = 'hrms/hrmsreports/queryManager';
--   DROP VIEW IF EXISTS vw_qm_attendance_report; DROP VIEW IF EXISTS vw_qm_atten;
--   DROP INDEX ix_atten_wdate ON ATTEN;

-- ---------- 1. index (CREATE INDEX has no IF NOT EXISTS in MySQL 8.0: the runner skips error 1061) ----------
CREATE INDEX ix_atten_wdate ON ATTEN (WDate);

-- ---------- 2. attendance, legacy + web ----------
CREATE OR REPLACE VIEW vw_qm_atten AS
SELECT a.ID, a.entry_id, a.emp_code, a.dept_code, a.ocp_code, a.mch1_code, a.mch2_code, a.Job1_code, a.Job2_code,
       a.work_type, a.userid, a.WUnit, a.WDate, a.WTime, a.WShift, a.IsManual, a.Shift_HR, a.GatePass_HR, a.Work_HR,
       a.Night_HR, a.FBasic_Amt, a.VBasic_Amt, a.DA_Amt, a.NS_Amt, a.OT_Amt, a.BeamChange_Amt, a.Incentive_Amt,
       a.MiscEarn, a.Oil_Amt, a.HRA_Amt, a.HeadCount, a.Reason, a.AuthorisedBy, a.Remarks,
       CAST(NULL AS SIGNED) AS eb_id, 'LEGACY' AS Source
FROM ATTEN a
WHERE a.WDate < '2026-07-01'
UNION ALL
SELECT w.ID, w.entry_id, w.emp_code, w.dept_code, w.ocp_code, IFNULL(SUBSTRING_INDEX(w.mchs, ',', 1), '-1'),
       IF(w.mchs LIKE '%,%', SUBSTRING_INDEX(SUBSTRING_INDEX(w.mchs, ',', 2), ',', -1), '-1'), '-1', '-1',
       w.work_type, w.userid, '01', w.WDate, w.WTime, w.WShift, w.IsManual, w.Shift_HR, w.GatePass_HR, w.Work_HR,
       w.Night_HR, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
       ROUND((w.Work_HR + w.Night_HR) / 8, 3), '', '', w.Remarks, w.eb_id, 'WEB'
FROM (
    SELECT da.daily_atten_id AS ID, CAST(da.daily_atten_id AS CHAR) AS entry_id, o.emp_code,
           IFNULL(d.dept_code, '') AS dept_code, IFNULL(g.occu_code, '') AS ocp_code,
           (SELECT GROUP_CONCAT(m.mech_code ORDER BY m.mech_code)
            FROM daily_ebmc_attendance e
            JOIN machine_mst m ON m.machine_id = e.mc_id
            WHERE e.attendace_date = da.attendance_date AND e.branch_id = 87  -- leading columns of daily_ebmc_unique
              AND e.daily_atten_id = da.daily_atten_id AND e.is_active = 1) AS mchs,
           CASE da.attendance_type WHEN 'R' THEN 'DUTY' WHEN 'C' THEN 'VOUCHER' WHEN 'O' THEN 'OT'
                ELSE IFNULL(da.attendance_type, '') END AS work_type,
           CAST(da.created_by AS CHAR) AS userid, da.attendance_date AS WDate,
           IFNULL(DATE_FORMAT(da.entry_time, '%H:%i:%s'), '') AS WTime, IFNULL(sp.spell_code, '') AS WShift,
           CASE WHEN da.attendance_source = 'M' THEN 'Y' ELSE 'N' END AS IsManual,
           IFNULL(da.spell_hours, 0) AS Shift_HR, IFNULL(da.idle_hours, 0) AS GatePass_HR,
           IFNULL(da.working_hours, 0) - IFNULL(da.idle_hours, 0) AS Work_HR,
           CASE WHEN sh.shift_name = 'C'
                THEN ROUND((IFNULL(da.working_hours, 0) - IFNULL(da.idle_hours, 0))
                           * CASE WHEN d.dept_code IN ('16', '17') THEN 0.0625 ELSE 0.066667 END, 2)
                ELSE 0 END AS Night_HR,
           IFNULL(da.remarks, '') AS Remarks, da.eb_id
    FROM daily_attendance da
    JOIN hrms_ed_official_details o ON o.eb_id = da.eb_id AND o.active = 1
    LEFT JOIN sub_dept_mst sd ON sd.sub_dept_id = da.worked_department_id
    LEFT JOIN dept_mst d ON d.dept_id = sd.dept_id
    LEFT JOIN designation_mst g ON g.designation_id = da.worked_designation_id
    LEFT JOIN spell_mst sp ON sp.spell_id = da.spell_id
    LEFT JOIN shift_mst sh ON sh.shift_id = sp.shift_id
    WHERE da.branch_id = 87 AND da.is_active = 1 AND CAST(da.status_id AS UNSIGNED) = 3
      AND da.attendance_date >= '2026-07-01'
) w;

CREATE OR REPLACE VIEW vw_qm_attendance_report AS
SELECT T1.Grade, T1.EGroup, T1.SubGroup, T1.MGroup1, T1.MGroup2, T1.MGroup3, T1.OrgECode, T1.ECode, T1.EName,
       T0.WUnit AS Wunit, T4.UName, T0.WDate, T3.DES AS MainShift, T0.WShift, T0.WTime, T0.dept_code,
       T2.DeptName, T0.ocp_code, T2.OCPName AS OcpName, T0.mch1_code, T0.mch2_code, T0.Job1_code, T0.Job2_code,
       T0.work_type, T0.Shift_HR, T0.GatePass_HR, T0.Work_HR, T0.Night_HR, T0.FBasic_Amt, T0.VBasic_Amt, T0.DA_Amt,
       T0.NS_Amt, T0.OT_Amt, T0.BeamChange_Amt, T0.Incentive_Amt, T0.MiscEarn, T0.Oil_Amt, T0.HRA_Amt,
       T0.HeadCount, T0.userid AS UserID, T0.entry_id AS Entry_ID, T0.ID, T1.RestDay, T0.Source
FROM vw_qm_atten T0
JOIN PayOEMP T1 ON T0.emp_code = T1.ECode
JOIN ODPT T2 ON T0.dept_code = T2.DeptCode AND T0.ocp_code = T2.OCPCode
JOIN Shift T3 ON T0.WShift = T3.SHIFTMSTID
JOIN OUNIT T4 ON T0.WUnit = T4.UCode;

-- ---------- 3. menu: HRMS > HRMS Reports > NBJCL Query Manager > <category> > <query> ----------
-- Laid out like NBJCL Reports: the group has a path (a landing page), the categories are path-less groups, every
-- saved query is its own page hrms/hrmsreports/queryManager/<category>/<query id>. menu_mst.menu_name is UNIQUE, so
-- categories are "<Category> (Query Manager)" and the two query names already used by other menus carry the same
-- suffix. Generated from src/hrms/nbjclqm/registry.py: regenerate this section when a query is added.
-- Earlier versions (same day) had eight category pages hrms/hrmsreports/queryManager/<category>; the UPDATE turns
-- those rows into the category groups (keeping their role maps).
INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'NBJCL Query Manager', 'hrms/hrmsreports/queryManager', 1, r.menu_id, NULL, NULL, NULL, 220
FROM menu_mst r
WHERE r.menu_path = 'hrms/hrmsreports'
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = 'hrms/hrmsreports/queryManager');

UPDATE menu_mst m
JOIN (SELECT menu_id FROM menu_mst WHERE menu_path = 'hrms/hrmsreports/queryManager') g
JOIN (SELECT 'Attendance (Query Manager)' AS menu_name, 'hrms/hrmsreports/queryManager/attendance' AS old_path, 10 AS order_by UNION ALL
      SELECT 'Exception (Query Manager)', 'hrms/hrmsreports/queryManager/exception', 20 UNION ALL
      SELECT 'Gratuity (Query Manager)', 'hrms/hrmsreports/queryManager/gratuity', 30 UNION ALL
      SELECT 'Loan (Query Manager)', 'hrms/hrmsreports/queryManager/loan', 40 UNION ALL
      SELECT 'Master Data (Query Manager)', 'hrms/hrmsreports/queryManager/masterData', 50 UNION ALL
      SELECT 'Registration (Query Manager)', 'hrms/hrmsreports/queryManager/registration', 60 UNION ALL
      SELECT 'Salary (Query Manager)', 'hrms/hrmsreports/queryManager/salary', 70 UNION ALL
      SELECT 'Wages (Query Manager)', 'hrms/hrmsreports/queryManager/wages', 80) n ON n.old_path = m.menu_path
SET m.menu_name = n.menu_name, m.menu_path = NULL, m.menu_parent_id = g.menu_id, m.order_by = n.order_by;

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT n.menu_name, NULL, 1, g.menu_id, NULL, NULL, NULL, n.order_by
FROM (SELECT menu_id FROM menu_mst WHERE menu_path = 'hrms/hrmsreports/queryManager') g
JOIN (SELECT 'Attendance (Query Manager)' AS menu_name, 'hrms/hrmsreports/queryManager/attendance' AS old_path, 10 AS order_by UNION ALL
      SELECT 'Exception (Query Manager)', 'hrms/hrmsreports/queryManager/exception', 20 UNION ALL
      SELECT 'Gratuity (Query Manager)', 'hrms/hrmsreports/queryManager/gratuity', 30 UNION ALL
      SELECT 'Loan (Query Manager)', 'hrms/hrmsreports/queryManager/loan', 40 UNION ALL
      SELECT 'Master Data (Query Manager)', 'hrms/hrmsreports/queryManager/masterData', 50 UNION ALL
      SELECT 'Registration (Query Manager)', 'hrms/hrmsreports/queryManager/registration', 60 UNION ALL
      SELECT 'Salary (Query Manager)', 'hrms/hrmsreports/queryManager/salary', 70 UNION ALL
      SELECT 'Wages (Query Manager)', 'hrms/hrmsreports/queryManager/wages', 80) n
WHERE NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_name = n.menu_name)
ORDER BY n.order_by;

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT n.menu_name, n.menu_path, 1, c.menu_id, NULL, NULL, NULL, n.order_by
FROM (SELECT 'Attendance (Query Manager)' AS category, '001. Cat. / Dept. / Ocp. Wise / Work Type Hands' AS menu_name, 'hrms/hrmsreports/queryManager/attendance/52' AS menu_path, 10 AS order_by UNION ALL
      SELECT 'Attendance (Query Manager)', '002. Cat. / Work Type / Dept. / Ocp. Wise Hands', 'hrms/hrmsreports/queryManager/attendance/53', 20 UNION ALL
      SELECT 'Attendance (Query Manager)', '003. Cat. / Work Type / Dept. Wise Hands', 'hrms/hrmsreports/queryManager/attendance/55', 30 UNION ALL
      SELECT 'Attendance (Query Manager)', 'Active Master Roll Working Head', 'hrms/hrmsreports/queryManager/attendance/60', 40 UNION ALL
      SELECT 'Attendance (Query Manager)', 'Attendance Report Detailed', 'hrms/hrmsreports/queryManager/attendance/2', 50 UNION ALL
      SELECT 'Attendance (Query Manager)', 'F/N Attendance Report', 'hrms/hrmsreports/queryManager/attendance/8', 60 UNION ALL
      SELECT 'Attendance (Query Manager)', 'F/N Attendance Report-2', 'hrms/hrmsreports/queryManager/attendance/54', 70 UNION ALL
      SELECT 'Attendance (Query Manager)', 'Last Working Date', 'hrms/hrmsreports/queryManager/attendance/40', 80 UNION ALL
      SELECT 'Attendance (Query Manager)', 'Last Working Details', 'hrms/hrmsreports/queryManager/attendance/41', 90 UNION ALL
      SELECT 'Attendance (Query Manager)', 'Monthly Working Days As Per Attendance', 'hrms/hrmsreports/queryManager/attendance/30', 100 UNION ALL
      SELECT 'Attendance (Query Manager)', 'Monthly Working Days As Per Wages', 'hrms/hrmsreports/queryManager/attendance/31', 110 UNION ALL
      SELECT 'Exception (Query Manager)', 'Emp. Wise Basic/DA', 'hrms/hrmsreports/queryManager/exception/10', 10 UNION ALL
      SELECT 'Exception (Query Manager)', 'Gate Pass Without Reason', 'hrms/hrmsreports/queryManager/exception/20', 20 UNION ALL
      SELECT 'Exception (Query Manager)', 'Working Extra Hours', 'hrms/hrmsreports/queryManager/exception/43', 30 UNION ALL
      SELECT 'Exception (Query Manager)', 'Working Extra Hours Detailed', 'hrms/hrmsreports/queryManager/exception/44', 40 UNION ALL
      SELECT 'Gratuity (Query Manager)', 'Eligible Retired Amt', 'hrms/hrmsreports/queryManager/gratuity/47', 10 UNION ALL
      SELECT 'Gratuity (Query Manager)', 'GRATUITY PAID LIST', 'hrms/hrmsreports/queryManager/gratuity/59', 20 UNION ALL
      SELECT 'Gratuity (Query Manager)', 'NON RETIRED LIST', 'hrms/hrmsreports/queryManager/gratuity/48', 30 UNION ALL
      SELECT 'Gratuity (Query Manager)', 'RETIRED', 'hrms/hrmsreports/queryManager/gratuity/49', 40 UNION ALL
      SELECT 'Loan (Query Manager)', 'Advance Balance - Details', 'hrms/hrmsreports/queryManager/loan/34', 10 UNION ALL
      SELECT 'Loan (Query Manager)', 'Advance Balance - Summary', 'hrms/hrmsreports/queryManager/loan/33', 20 UNION ALL
      SELECT 'Loan (Query Manager)', 'Auto Interest Calculation', 'hrms/hrmsreports/queryManager/loan/25', 30 UNION ALL
      SELECT 'Loan (Query Manager)', 'Loan Balance', 'hrms/hrmsreports/queryManager/loan/22', 40 UNION ALL
      SELECT 'Loan (Query Manager)', 'Loan Details', 'hrms/hrmsreports/queryManager/loan/23', 50 UNION ALL
      SELECT 'Master Data (Query Manager)', 'Mill Workmen', 'hrms/hrmsreports/queryManager/masterData/9', 10 UNION ALL
      SELECT 'Master Data (Query Manager)', 'Staff Rate Master', 'hrms/hrmsreports/queryManager/masterData/57', 20 UNION ALL
      SELECT 'Master Data (Query Manager)', 'Worker DA Rate Changed', 'hrms/hrmsreports/queryManager/masterData/42', 30 UNION ALL
      SELECT 'Master Data (Query Manager)', 'Worker Master - Rate [Per Day]', 'hrms/hrmsreports/queryManager/masterData/51', 40 UNION ALL
      SELECT 'Master Data (Query Manager)', 'Worker Rate Master', 'hrms/hrmsreports/queryManager/masterData/39', 50 UNION ALL
      SELECT 'Registration (Query Manager)', 'Worker List With Photo (Query Manager)', 'hrms/hrmsreports/queryManager/registration/1', 10 UNION ALL
      SELECT 'Salary (Query Manager)', 'Advance/Deduction Transaction', 'hrms/hrmsreports/queryManager/salary/37', 10 UNION ALL
      SELECT 'Salary (Query Manager)', 'Bank Sheet - Staff', 'hrms/hrmsreports/queryManager/salary/15', 20 UNION ALL
      SELECT 'Salary (Query Manager)', 'Pay Register (Query Manager)', 'hrms/hrmsreports/queryManager/salary/16', 30 UNION ALL
      SELECT 'Salary (Query Manager)', 'Salary Checklist', 'hrms/hrmsreports/queryManager/salary/12', 40 UNION ALL
      SELECT 'Salary (Query Manager)', 'Staff Bonus Earning Statement [ FINAL ]', 'hrms/hrmsreports/queryManager/salary/56', 50 UNION ALL
      SELECT 'Wages (Query Manager)', '01 - Worker Basic Rate = 0', 'hrms/hrmsreports/queryManager/wages/19', 10 UNION ALL
      SELECT 'Wages (Query Manager)', '02 - Elec. Meter Bal.', 'hrms/hrmsreports/queryManager/wages/46', 20 UNION ALL
      SELECT 'Wages (Query Manager)', 'Bank Sheet', 'hrms/hrmsreports/queryManager/wages/13', 30 UNION ALL
      SELECT 'Wages (Query Manager)', 'Daily Provisional Wages - Summary', 'hrms/hrmsreports/queryManager/wages/21', 40 UNION ALL
      SELECT 'Wages (Query Manager)', 'Dept. Wise Payment [VOUCHER]', 'hrms/hrmsreports/queryManager/wages/3', 50 UNION ALL
      SELECT 'Wages (Query Manager)', 'Dept/Ocp/Cat/Emp/Work HR', 'hrms/hrmsreports/queryManager/wages/11', 60 UNION ALL
      SELECT 'Wages (Query Manager)', 'ESIC Statement', 'hrms/hrmsreports/queryManager/wages/18', 70 UNION ALL
      SELECT 'Wages (Query Manager)', 'ESIC Statement - All Worker', 'hrms/hrmsreports/queryManager/wages/26', 80 UNION ALL
      SELECT 'Wages (Query Manager)', 'ESIC Statement - All Worker-2', 'hrms/hrmsreports/queryManager/wages/28', 90 UNION ALL
      SELECT 'Wages (Query Manager)', 'ESIC Statement [Leave Status]', 'hrms/hrmsreports/queryManager/wages/50', 100 UNION ALL
      SELECT 'Wages (Query Manager)', 'F/N OT Wages Check List - Detail', 'hrms/hrmsreports/queryManager/wages/14', 110 UNION ALL
      SELECT 'Wages (Query Manager)', 'F/N Wages Check List - Detail', 'hrms/hrmsreports/queryManager/wages/4', 120 UNION ALL
      SELECT 'Wages (Query Manager)', 'F/N Wages Check List - Detail [With OT]', 'hrms/hrmsreports/queryManager/wages/45', 130 UNION ALL
      SELECT 'Wages (Query Manager)', 'F/N Wages Check List - Summary', 'hrms/hrmsreports/queryManager/wages/5', 140 UNION ALL
      SELECT 'Wages (Query Manager)', 'F/N Wages Dept/Shift Wise Hands - Detail', 'hrms/hrmsreports/queryManager/wages/6', 150 UNION ALL
      SELECT 'Wages (Query Manager)', 'F/N Wages Dept/Shift Wise Hands - Summary', 'hrms/hrmsreports/queryManager/wages/7', 160 UNION ALL
      SELECT 'Wages (Query Manager)', 'Pension Statement', 'hrms/hrmsreports/queryManager/wages/17', 170 UNION ALL
      SELECT 'Wages (Query Manager)', 'Pension Statement - 2', 'hrms/hrmsreports/queryManager/wages/27', 180 UNION ALL
      SELECT 'Wages (Query Manager)', 'STL Balance', 'hrms/hrmsreports/queryManager/wages/58', 190 UNION ALL
      SELECT 'Wages (Query Manager)', 'STL Eligiblety', 'hrms/hrmsreports/queryManager/wages/36', 200 UNION ALL
      SELECT 'Wages (Query Manager)', 'STL Working Details', 'hrms/hrmsreports/queryManager/wages/29', 210 UNION ALL
      SELECT 'Wages (Query Manager)', 'Wages List of Worker', 'hrms/hrmsreports/queryManager/wages/24', 220 UNION ALL
      SELECT 'Wages (Query Manager)', 'Worker Bonus Earning Statement', 'hrms/hrmsreports/queryManager/wages/32', 230 UNION ALL
      SELECT 'Wages (Query Manager)', 'YTD - Days', 'hrms/hrmsreports/queryManager/wages/38', 240) n
JOIN menu_mst c ON c.menu_name = n.category AND c.menu_path IS NULL
WHERE NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = n.menu_path)
ORDER BY n.category, n.order_by;

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT x.role_id, m.menu_id, x.page_access, 4, NOW()
FROM menu_mst m
JOIN (SELECT 13 AS role_id, 4 AS page_access UNION ALL SELECT 35, 1) x
WHERE (m.menu_path = 'hrms/hrmsreports/queryManager' OR m.menu_path LIKE 'hrms/hrmsreports/queryManager/%'
       OR (m.menu_path IS NULL AND m.menu_name IN ('Attendance (Query Manager)', 'Exception (Query Manager)', 'Gratuity (Query Manager)', 'Loan (Query Manager)', 'Master Data (Query Manager)', 'Registration (Query Manager)', 'Salary (Query Manager)', 'Wages (Query Manager)')))
  AND NOT EXISTS (SELECT 1 FROM role_menu_map rm WHERE rm.role_id = x.role_id AND rm.menu_id = m.menu_id);
