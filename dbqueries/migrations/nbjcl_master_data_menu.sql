-- NBJCL portal menu "NBJCL Master Data" (legacy Smart-Eye Northbrook menu Master_Data, OMNU 20000), in legacy order.
-- Target DB: nbjcl ONLY. Pages: nbclnxtfront src/app/dashboardportal/nbjclMasterData/*, backend
-- src/hrms/nbjclMasterData.py. Holiday Master opens the existing HRMS Master page (hrmsmasters/holdidayMasters).
-- Roles as Worker Rate Muster / Holiday Masters: 13 slssuperadmin parent view(1) pages edit(4), 35 nbclview view(1).
-- Idempotent.
--
-- Rollback:
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst WHERE menu_name = 'NBJCL Master Data'
--     OR menu_parent_id = (SELECT menu_id FROM (SELECT menu_id FROM menu_mst WHERE menu_name = 'NBJCL Master Data') x));
--   DELETE FROM menu_mst WHERE menu_parent_id = (SELECT menu_id FROM (SELECT menu_id FROM menu_mst
--     WHERE menu_name = 'NBJCL Master Data') x);
--   DELETE FROM menu_mst WHERE menu_name = 'NBJCL Master Data';

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'NBJCL Master Data', 'nbjclMasterData', 1, NULL, 1, NULL, 1, NULL
WHERE NOT EXISTS (SELECT 1 FROM menu_mst WHERE menu_name = 'NBJCL Master Data');

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT n.menu_name, n.menu_path, 1, p.menu_id, 1, NULL, 1, n.order_by
FROM menu_mst p
JOIN (SELECT 'DA Rate Update' AS menu_name, 'nbjclMasterData/daRateUpdate' AS menu_path, 10 AS order_by
      UNION ALL SELECT 'Staff Salary Setup', 'nbjclMasterData/staffSalarySetup', 20
      UNION ALL SELECT 'Wages Rate Setup', 'nbjclMasterData/wagesRateSetup', 30
      UNION ALL SELECT 'DA Rate Setup', 'nbjclMasterData/daRateSetup', 40
      UNION ALL SELECT 'PTAX Rate Setup', 'nbjclMasterData/ptaxRateSetup', 50
      UNION ALL SELECT 'Holiday Master', 'hrmsmasters/holdidayMasters', 60
      UNION ALL SELECT 'Work Type Master', 'nbjclMasterData/workTypeMaster', 70
      UNION ALL SELECT 'Work Type Allocation', 'nbjclMasterData/workTypeAllocation', 80
      UNION ALL SELECT 'Dept. Voucher Rate', 'nbjclMasterData/deptVoucherRate', 90
      UNION ALL SELECT 'Emp. Voucher Rate - Dept/Occp/Shift Wise', 'nbjclMasterData/empVoucherRate', 100) n
WHERE p.menu_name = 'NBJCL Master Data'
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_name = n.menu_name)
ORDER BY n.order_by;

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT r.role_id, m.menu_id, CASE WHEN m.menu_parent_id IS NULL THEN 1 ELSE r.page_access END, 4, NOW()
FROM menu_mst m
JOIN (SELECT 13 AS role_id, 4 AS page_access UNION ALL SELECT 35, 1) r
WHERE (m.menu_name = 'NBJCL Master Data'
       OR m.menu_parent_id = (SELECT menu_id FROM (SELECT menu_id FROM menu_mst WHERE menu_name = 'NBJCL Master Data') x))
  AND NOT EXISTS (SELECT 1 FROM role_menu_map rm WHERE rm.role_id = r.role_id AND rm.menu_id = m.menu_id);
