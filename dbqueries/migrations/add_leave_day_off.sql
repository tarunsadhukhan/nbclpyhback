-- D/Off (weekly day off) chosen on the leave entry. Target tenant DBs: nbjcl, winsome (applied to both 2026-12-29)
-- Nullable, so programs that do not know the column keep working. leaveRequest.py works with and without it.
--
-- ROLLBACK:
--   ALTER TABLE leave_transactions DROP COLUMN day_off;

ALTER TABLE leave_transactions ADD COLUMN day_off char(3) DEFAULT NULL COMMENT 'D/Off of the leave: SUN..SAT, NULL for none';
