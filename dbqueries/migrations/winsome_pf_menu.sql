-- Winsome portal menu "Provident Fund" (legacy Smart-Eye Winsome): PF Settlement, PF Settlement - Payment, PF Data Posting.
-- Target DB: winsome ONLY. No existing menu matches these three, so nothing is moved (1111 "Provident Fund Reports" and
-- 1227 "PF & ESI Reports" are report menus and stay where they are).
-- Role 13: parent view(1), pages edit(4), as Winsome Entries. Idempotent.
--
-- Rollback:
--   DELETE FROM role_menu_map WHERE menu_id IN (SELECT menu_id FROM menu_mst WHERE menu_path LIKE 'winsomePf/%' OR (menu_name = 'Provident Fund' AND menu_path IS NULL AND menu_parent_id IS NULL));
--   DELETE FROM menu_mst WHERE menu_path LIKE 'winsomePf/%' OR (menu_name = 'Provident Fund' AND menu_path IS NULL AND menu_parent_id IS NULL);

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT 'Provident Fund', NULL, 1, NULL, 1, NULL, 1, NULL
WHERE NOT EXISTS (SELECT 1 FROM menu_mst WHERE menu_name = 'Provident Fund' AND menu_path IS NULL AND menu_parent_id IS NULL);

INSERT INTO menu_mst (menu_name, menu_path, active, menu_parent_id, menu_type_id, menu_icon, module_mst_id, order_by)
SELECT n.menu_name, n.menu_path, 1, p.menu_id, 2, NULL, 1, n.order_by
FROM menu_mst p
JOIN (SELECT 'PF Settlement' AS menu_name, 'winsomePf/pfSettlement' AS menu_path, 10 AS order_by
      UNION ALL SELECT 'PF Settlement - Payment', 'winsomePf/pfSettlementPayment', 20
      UNION ALL SELECT 'PF Data Posting', 'winsomePf/pfDataPosting', 30) n
WHERE p.menu_name = 'Provident Fund' AND p.menu_path IS NULL AND p.menu_parent_id IS NULL
  AND NOT EXISTS (SELECT 1 FROM menu_mst m WHERE m.menu_path = n.menu_path)
ORDER BY n.order_by;

INSERT INTO role_menu_map (role_id, menu_id, access_type_id, updated_by, updated_date_time)
SELECT 13, m.menu_id, CASE WHEN m.menu_path IS NULL THEN 1 ELSE 4 END, 4, NOW()
FROM menu_mst m
WHERE (m.menu_path LIKE 'winsomePf/%' OR (m.menu_name = 'Provident Fund' AND m.menu_path IS NULL AND m.menu_parent_id IS NULL))
  AND NOT EXISTS (SELECT 1 FROM role_menu_map r WHERE r.role_id = 13 AND r.menu_id = m.menu_id);
