import time

from src.mobileapp.db import DB_CONFIG, current_db_name

# Two kinds of employee are marked as Voucher ('C') only. Expects aliases
# p = hrms_ed_personal_details, o = hrms_ed_official_details.
#
# 1) Inactive. The active flag decides, not the HR status. Blacklisted (46) is
#    deliberately not here: they are refused altogether.
INACTIVE_SQL = "(p.active = 0 AND COALESCE(p.status_id, 0) <> 46)"

# 2) Current staff whose category has category_mst.vouchers = 1 (outsiders). Not
#    every tenant has that column, so queries carry this stand-in, false until
#    for_tenant() swaps in the real test.
_NO_CATEGORY_FLAG = "(0 = 1 /* category vouchers */)"
_CATEGORY_FLAG = ("COALESCE(o.catagory_id IN "
                  "(SELECT cata_id FROM category_mst WHERE vouchers = 1), 0)")

VOUCHER_ONLY_SQL = f"({INACTIVE_SQL} OR {_NO_CATEGORY_FLAG})"

# Who attendance accepts: active and Joined (35) -- or Resigned (39), Terminated
# (41), Retired (42) but still flagged active, who are marked like anyone else --
# plus the inactive. Open, Draft, Blacklisted etc. are refused.
ATTENDANCE_ELIGIBLE_SQL = ("((p.active = 1 AND p.status_id IN (35, 39, 41, 42)) "
                           f"OR {INACTIVE_SQL})")

# db name -> (category_mst.vouchers exists, checked at). Rechecked now and then
# so a tenant that adds the column does not need a server restart.
_category_flag = {}
_CATEGORY_FLAG_TTL = 600


def for_tenant(cursor, sql):
    """sql with the category test filled in, when this tenant has the column."""
    db_name = current_db_name(DB_CONFIG["database"])
    known = _category_flag.get(db_name)
    if known is None or time.monotonic() - known[1] > _CATEGORY_FLAG_TTL:
        cursor.execute(
            """SELECT COUNT(*) AS n FROM INFORMATION_SCHEMA.COLUMNS
               WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'category_mst'
                 AND COLUMN_NAME = 'vouchers'""")
        row = cursor.fetchone()
        known = (bool(row["n"] if isinstance(row, dict) else row[0]), time.monotonic())
        _category_flag[db_name] = known
    return sql.replace(_NO_CATEGORY_FLAG, _CATEGORY_FLAG) if known[0] else sql


def voucher_note(emp):
    """Why this employee is Voucher only, for the operator; None when they are not."""
    if not emp.get("voucher_only"):
        return None
    why = "Inactive employee" if emp.get("inactive") else f"{emp.get('category') or 'Voucher'} category"
    return f"{why} — only Voucher attendance is allowed"


GET_EMPLOYEE_BY_CODE = f"""
    SELECT p.eb_id,
           o.emp_code,
           CONCAT(p.first_name, ' ', COALESCE(p.middle_name, ''), ' ', COALESCE(p.last_name, '')) AS name,
           o.sub_dept_id,
           o.designation_id,
           o.branch_id,
           s.sub_dept_desc AS department_name,
           d.desig         AS designation_name,
           (SELECT f.photo_html
              FROM employee_face_mst f
             WHERE f.eb_id = p.eb_id AND f.active = 1
             ORDER BY f.updated_date_time DESC, f.emp_face_id DESC
             LIMIT 1)      AS photo_html,
           {VOUCHER_ONLY_SQL} AS voucher_only,
           {INACTIVE_SQL} AS inactive,
           cm.cata_desc    AS category
    FROM hrms_ed_official_details o
    INNER JOIN hrms_ed_personal_details p ON o.eb_id = p.eb_id
    LEFT JOIN sub_dept_mst    s ON o.sub_dept_id    = s.sub_dept_id
    LEFT JOIN designation_mst d ON o.designation_id = d.designation_id
    LEFT JOIN category_mst   cm ON cm.cata_id       = o.catagory_id
    WHERE o.emp_code = %s AND o.branch_id = %s AND {ATTENDANCE_ELIGIBLE_SQL}
    -- A code reused after someone left belongs to whoever is JOINED now.
    ORDER BY inactive, (p.status_id = 35) DESC
    LIMIT 1
"""


GET_EMPLOYEE_WITH_DETAILS = GET_EMPLOYEE_BY_CODE


# Most recent attendance row for an employee — used to pre-fill the attendance
# entry screen with the last-worked department/designation and machines.
GET_LAST_WORKED_BY_EB = """
    SELECT worked_department_id,
           worked_designation_id,
           daily_atten_id
    FROM daily_attendance
    WHERE eb_id = %s AND branch_id = %s AND (is_active IS NULL OR is_active = 1)
    ORDER BY attendance_date DESC, daily_atten_id DESC
    LIMIT 1
"""
print(f"{GET_LAST_WORKED_BY_EB} GET_LAST_WORKED_BY_EB query loaded")

GET_LAST_WORKED_MACHINES = """
    SELECT mc_id
    FROM daily_ebmc_attendance
    WHERE daily_atten_id = %s AND is_active = 1
"""

# Bulk form of the two queries above: the latest attendance row per employee
# for a whole branch, machines GROUP_CONCATed. Two-level groupwise-max (latest
# date first, then highest id on that date) so a backdated entry with a higher
# id does not beat a newer date — same order as GET_LAST_WORKED_BY_EB.
GET_LAST_ENTRIES_BY_BRANCH = """
    SELECT o.emp_code,
           da.worked_department_id,
           da.worked_designation_id,
           GROUP_CONCAT(em.mc_id) AS machine_ids
    FROM (
        SELECT t.eb_id, MAX(t.daily_atten_id) AS daily_atten_id
        FROM daily_attendance t
        JOIN (
            SELECT eb_id, MAX(attendance_date) AS last_date
            FROM daily_attendance
            WHERE branch_id = %s AND (is_active IS NULL OR is_active = 1)
            GROUP BY eb_id
        ) ld ON ld.eb_id = t.eb_id AND ld.last_date = t.attendance_date
        WHERE t.branch_id = %s AND (t.is_active IS NULL OR t.is_active = 1)
        GROUP BY t.eb_id
    ) latest
    JOIN daily_attendance da ON da.daily_atten_id = latest.daily_atten_id
    JOIN hrms_ed_official_details o
         ON o.eb_id = latest.eb_id AND o.branch_id = da.branch_id
    LEFT JOIN daily_ebmc_attendance em
           ON em.daily_atten_id = da.daily_atten_id AND em.is_active = 1
    GROUP BY o.emp_code, da.daily_atten_id,
             da.worked_department_id, da.worked_designation_id
"""

GET_ALL_EMPLOYEES = f"""
    SELECT p.eb_id,
           o.emp_code,
           CONCAT(p.first_name, ' ', COALESCE(p.middle_name, ''), ' ', COALESCE(p.last_name, '')) AS name,
           o.sub_dept_id,
           o.designation_id,
           o.branch_id,
           s.sub_dept_desc AS department_name,
           d.desig         AS designation_name,
           COUNT(f.emp_face_id) AS face_count,
           MAX(f.photo_html)    AS photo_html,
           MAX({VOUCHER_ONLY_SQL}) AS voucher_only
    FROM hrms_ed_official_details o
    INNER JOIN hrms_ed_personal_details p ON o.eb_id = p.eb_id
    LEFT JOIN sub_dept_mst    s ON o.sub_dept_id    = s.sub_dept_id
    LEFT JOIN designation_mst d ON o.designation_id = d.designation_id
    LEFT JOIN employee_face_mst f ON p.eb_id = f.eb_id AND f.active = 1
    WHERE p.active = 1
    GROUP BY p.eb_id, o.emp_code, p.first_name, p.middle_name, p.last_name,
             o.sub_dept_id, o.designation_id, o.branch_id, s.sub_dept_desc, d.desig
    ORDER BY name
"""

GET_ALL_EMPLOYEES_WITH_FACE = """
    SELECT p.eb_id,
           o.emp_code,
           CONCAT(p.first_name, ' ', COALESCE(p.middle_name, ''), ' ', COALESCE(p.last_name, '')) AS name,
           o.sub_dept_id,
           o.designation_id,
           o.branch_id,
           f.face_embedding,
           s.sub_dept_desc AS department_name,
           d.desig         AS designation_name,
           f.photo_html
    FROM employee_face_mst f
    INNER JOIN hrms_ed_official_details o ON f.eb_id = o.eb_id
    INNER JOIN hrms_ed_personal_details p ON f.eb_id = p.eb_id
    LEFT JOIN sub_dept_mst    s ON o.sub_dept_id    = s.sub_dept_id
    LEFT JOIN designation_mst d ON o.designation_id = d.designation_id
    WHERE p.active = 1 AND f.active = 1 and p.status_id=35
"""

# lookup helpers used during registration
GET_DEPT_ID_BY_NAME  = "SELECT sub_dept_id AS id FROM sub_dept_mst WHERE sub_dept_name = %s"
GET_DESIG_ID_BY_NAME = "SELECT id FROM occupations WHERE name = %s"
GET_SHIFT_ID_BY_NAME = "SELECT id FROM shifts WHERE name = %s"

INSERT_EMPLOYEE = """
    INSERT INTO employees
      (emp_code, name, department_id, designation_id, shift_id, face_embedding, photo_html)
    VALUES (%s, %s, %s, %s, %s, %s, %s)
"""

UPDATE_EMPLOYEE_FACE = "UPDATE employees SET face_embedding = %s WHERE emp_code = %s"

SOFT_DELETE_EMPLOYEE = "UPDATE employees SET is_active = 0 WHERE id = %s"
