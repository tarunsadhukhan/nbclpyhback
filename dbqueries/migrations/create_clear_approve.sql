-- clear_approve: users allowed to modify an APPROVED daily attendance record,
-- each with its own "clear approve" password (separate from the login password).
--
-- Used by PUT /api/hrms/daily_attendance_modify/{id} and
-- POST /api/hrms/daily_attendance_modify_verify (src/hrms/attendance.py).
-- The logged-in portal user (user_mst.user_id from the JWT) must have an active row
-- here, and the password typed in the Modify popup must match `password`.
--
-- `password` holds a bcrypt hash (same scheme as user_mst.password). Set or
-- change one in Tenant Admin > User Management Portal > Clear Approve, or with
--   python scripts/set_clear_approve_password.py <db> <user_id>
--
-- A user may hold only one ACTIVE row (checked in code, so inactive rows can stay
-- as history): see src/common/portal/clear_approve.py.
--
-- Tenant DB (nbjcl / winsome), not vowconsole3.
--
-- Rollback:
--   DROP TABLE IF EXISTS clear_approve;

CREATE TABLE IF NOT EXISTS clear_approve (
    clear_approve_id  INT          NOT NULL AUTO_INCREMENT,
    user_id           INT          NOT NULL,
    password          VARCHAR(255) NOT NULL,
    active            INT          NOT NULL DEFAULT 1,
    updated_date_time DATETIME     NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (clear_approve_id),
    KEY idx_clear_approve_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
