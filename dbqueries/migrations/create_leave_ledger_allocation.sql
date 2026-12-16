-- Paid leave (STL) balance per leave year. Target tenant DB: nbjcl
-- leave_ledger_tran holds the opening days, one row per employee, leave type and year (legacy PayJLeaveOP).
-- leave_ledger_allocation holds the days each leave takes from each year (legacy PayJLeave1).
-- Data: migrate_leave_balance.py, which also applies this file.
--
-- ROLLBACK:
--   DROP TABLE IF EXISTS leave_ledger_allocation;
--   ALTER TABLE leave_ledger_tran DROP INDEX uq_leave_ledger_year;
--   DELETE FROM leave_ledger_tran;   -- the table was empty before this migration

CREATE TABLE IF NOT EXISTS leave_ledger_allocation (
  leave_allocation_id int NOT NULL AUTO_INCREMENT,
  leave_ledger_id int NOT NULL,
  leave_transaction_id bigint DEFAULT NULL COMMENT 'NULL when the legacy document is not loaded in leave_transactions',
  days_balance int NOT NULL COMMENT 'balance of the year before this leave',
  days_taken int NOT NULL,
  legacy_doc_entry int DEFAULT NULL COMMENT 'PayJOLeave.DocEntry, NULL when entered in this system',
  PRIMARY KEY (leave_allocation_id),
  KEY ix_leave_allocation_ledger (leave_ledger_id),
  KEY ix_leave_allocation_transaction (leave_transaction_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

ALTER TABLE leave_ledger_allocation ADD COLUMN pay_period_id int DEFAULT NULL COMMENT 'pay_period.ID, the fortnight the leave is entered in';

ALTER TABLE leave_ledger_tran ADD UNIQUE KEY uq_leave_ledger_year (leave_type_id, eb_id, entitled_from_date);
