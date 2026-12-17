-- clear_approve: a user may have only one ACTIVE row, but inactive rows stay as
-- history, so the UNIQUE(user_id) key from create_clear_approve.sql is replaced by
-- a plain index; the active-duplicate rule is checked in
-- src/common/portal/clear_approve.py.
--
-- Applied to nbjcl and winsome on 2026-12-17 (tables were empty).
--
-- Rollback (only while no user has more than one row):
--   ALTER TABLE clear_approve DROP INDEX idx_clear_approve_user,
--       ADD UNIQUE KEY uq_clear_approve_user (user_id);

ALTER TABLE clear_approve
    DROP INDEX uq_clear_approve_user,
    ADD KEY idx_clear_approve_user (user_id);
