-- Add an active flag to sub_dept_mst (1 = active, 0 = inactive); existing rows become active.
-- Same definition as designation_mst.active, which already exists in both databases.
-- Targets: nbjcl, winsome (run once in each).
--
-- Rollback:
--   ALTER TABLE sub_dept_mst DROP COLUMN active;

ALTER TABLE sub_dept_mst
  ADD COLUMN active INT NOT NULL DEFAULT 1;
