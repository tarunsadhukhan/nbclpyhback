SET @add_remarks = (SELECT IF(COUNT(*) = 0,
    'ALTER TABLE holiday_master ADD COLUMN remarks VARCHAR(255) NULL AFTER holiday',
    'SELECT 1')
  FROM information_schema.columns
  WHERE table_schema = DATABASE() AND table_name = 'holiday_master' AND column_name = 'remarks');
PREPARE add_remarks_stmt FROM @add_remarks;
EXECUTE add_remarks_stmt;
DEALLOCATE PREPARE add_remarks_stmt;

-- Holiday Master: Remarks column (legacy Smart-Eye FrmHoliday grid column HRemarks / PayOHoliday.Remarks).
-- Read and written by src/hrms/holidayMaster.py, the API works without the column (remarks then not kept).
-- Idempotent: adds the column only when holiday_master lacks it. Run on each tenant DB that has holiday_master.
--
-- Rollback:
--   ALTER TABLE holiday_master DROP COLUMN remarks
-- (Comments are at the end, with no semicolons: the project runner splits on semicolons and skips chunks starting with "--".)
