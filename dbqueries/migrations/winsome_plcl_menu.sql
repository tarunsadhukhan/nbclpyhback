-- Winsome portal menu: "PL / CL" under "Winsome Entries" (page winsomeEntries/plCl).
-- Target DB: winsome ONLY. Run after winsome_entries_menu_phase1.sql. Role 13: edit(4). Idempotent.
--
-- Rollback:
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst WHERE menu_path = 'winsomeEntries/plCl');
--   DELETE FROM menu_mst WHERE menu_path = 'winsomeEntries/plCl';

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'PL / CL', 'winsomeEntries/plCl', 1, p.menu_id, 2, NULL, 1, 100
FROM menu_mst p WHERE p.menu_name = 'Winsome Entries'
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = 'winsomeEntries/plCl');

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT 13, m.menu_id, 4, 4, NOW()
FROM menu_mst m
WHERE m.menu_path = 'winsomeEntries/plCl'
  AND NOT EXISTS (SELECT 1 FROM role_menu_map r WHERE r.role_id = 13 AND r.menu_id = m.menu_id);
