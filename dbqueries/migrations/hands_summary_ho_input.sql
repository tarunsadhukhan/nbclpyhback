-- Figures typed on Hands Summary Report HO (Winsome Reports and NBJCL Reports > Attendance Register;
-- src/hrms/winsomereports/hands_ho.py, src/hrms/nbjclreports/hands_ho.py): loom run, production (M.T.),
-- staff counts and (NBJCL) godown figures that are not in the attendance. One row per branch and date;
-- saved when the report is run with figures typed, filled back into the page and used for later downloads.
-- Target: winsome and nbjcl. gdn5_prod and gdn3/5/6/8_hands are used by NBJCL only.
-- winsome got the table first without the five gdn* columns (2026-12-21); they were added there with:
--   ALTER TABLE hands_summary_ho_input ADD COLUMN gdn5_prod DOUBLE NULL AFTER weaving_prod,
--     ADD COLUMN gdn3_hands DOUBLE NULL, ADD COLUMN gdn5_hands DOUBLE NULL,
--     ADD COLUMN gdn6_hands DOUBLE NULL, ADD COLUMN gdn8_hands DOUBLE NULL;
--
-- Rollback:
--   DROP TABLE hands_summary_ho_input;

CREATE TABLE IF NOT EXISTS hands_summary_ho_input (
    input_id       INT NOT NULL AUTO_INCREMENT,
    branch_id      INT NOT NULL,
    entry_date     DATE NOT NULL,
    loom_run       DOUBLE NULL,
    weaving_prod   DOUBLE NULL,
    gdn5_prod      DOUBLE NULL,
    spg_warp       DOUBLE NULL,
    spg_weft       DOUBLE NULL,
    staff          DOUBLE NULL,
    clerk          DOUBLE NULL,
    watch_ward     DOUBLE NULL,
    others_staff   DOUBLE NULL,
    security_vch   DOUBLE NULL,
    contract_hands DOUBLE NULL,
    gdn3_hands     DOUBLE NULL,
    gdn5_hands     DOUBLE NULL,
    gdn6_hands     DOUBLE NULL,
    gdn8_hands     DOUBLE NULL,
    PRIMARY KEY (input_id),
    UNIQUE KEY uq_hsi_branch_date (branch_id, entry_date)
);
