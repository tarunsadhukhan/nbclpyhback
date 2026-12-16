-- Press production as on the legacy "Prod - Press" screen: divisible hours can be keyed.
-- div_hrs holds the keyed figure, NULL = hours * 4, so code deployed before this change keeps
-- working. Run BEFORE deploying the new Press Production page.
-- Target DB: nbjcl. winsome has the same (empty) table: run it there too if its users get this page.
-- Then run load_press_history_nbjcl.sql on nbjcl.
-- Rollback:
--   ALTER TABLE press_production MODIFY COLUMN divisible_hrs DOUBLE GENERATED ALWAYS AS (wk_hrs * 4) STORED
--   ALTER TABLE press_production DROP COLUMN div_hrs

ALTER TABLE press_production
    ADD COLUMN div_hrs DOUBLE NULL COMMENT 'Divisible hours as keyed, NULL = wk_hrs * 4' AFTER lost_hrs;

ALTER TABLE press_production
    MODIFY COLUMN divisible_hrs DOUBLE GENERATED ALWAYS AS (IFNULL(div_hrs, wk_hrs * 4)) STORED;
