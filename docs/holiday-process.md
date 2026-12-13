# Holiday Process

How the **Holiday Process / Entry** page decides which workers are paid for a holiday.
The rules come from the old Smart Eye procedure `SP_HolidayProcessing`.

## Who gets the holiday

A worker gets **8 holiday hours** when all of these are true:

| # | Rule | Detail |
|---|------|--------|
| 1 | Worked in the wages period | At least one approved duty day between the period's start and end dates |
| 2 | Is a mill workman | Category is not OUTSIDER, CONTRACTOR or STAFF |
| 3 | Worked 8 hours or more on the **Previous Attendance** date | Duty hours + night hours |
| 4 | Worked 8 hours or more on the **Next Attendance** date | Duty hours + night hours |
| 5 | Has no manual entry for this holiday | Manual entries are kept as they are, and the process skips that worker |

Rules 3 and 4 must **both** pass. A worker who fails either one gets no holiday row.

**Duty hours** are working hours less idle hours. **Night hours** add 0.5 hour for every
7.5 hours worked on the C, C2 or G3 shift, so a 7.5-hour night shift counts as 8 hours.

### Rest day

If a chosen date falls on the worker's weekly rest day, a different day is checked for that worker:

| Chosen date is the worker's rest day | Day checked instead |
|---|---|
| Previous Attendance | One day **earlier** |
| Next Attendance | One day **later** |

The rest day is the worker's off day in the employee master. With no off day set, the chosen
date itself is always checked.

## How to run it

1. Select the **Wages Period**. Its holidays are listed.
2. Check the **Previous Attendance** and **Next Attendance** dates.
3. Click **Process**.
4. Click **Employees** to see the list, or to add or edit a worker by hand.

Attendance for the chosen dates must be approved first.

Process can be run again at any time. It replaces the processed rows and keeps the manual ones.

### Choosing the two dates

The page fills both boxes with the **same date**: the last day before the holiday with a normal
turnout. The old system's processed holidays checked in 2026 (28-05, 15-07, 15-08 and 02-10) were
also run with the same date in both boxes.

- **Same date in both:** a worker needs 8 hours on that one day.
- **Two different dates:** a worker needs 8 hours on **each** day, so fewer workers qualify.

Neither date can be the holiday itself.

## Example: 02-10-2026 (Gandhiji Birth Day), branch 87

| Previous | Next | Eligible | Worker 020855 |
|---|---|---|---|
| 01-10-2026 | 01-10-2026 | **1050** | Included: worked 8 hours on 01-10 |
| 01-10-2026 | 03-10-2026 | **897** | Left out: no attendance on 03-10 |

The first row matches the old system exactly: the same 1050 workers. The 113 manual entries are
in addition to these counts.

## If a worker is missing

Check in this order:

1. Are the Previous and Next dates the ones you intended?
2. Does the worker have **approved** duty on both dates?
3. Do the hours reach 8 on each date, after idle hours are taken off?
4. Is the worker's category OUTSIDER, CONTRACTOR or STAFF?
5. Is the worker's off day correct in the employee master?

Correct the data and click Process again. For a one-off exception, add the worker under **Employees**.

## For developers

Code: `src/hrms/holidayProcess.py` (`POST /api/hrms/holiday_process`).
Tests: `src/test/test_hrms_holiday_process.py`.

| Procedure | This system |
|---|---|
| `AttendanceReport`, `Work_Type = 'DUTY'` | `daily_attendance`, `attendance_type = 'R'`, `status_id = 3`, `is_active = 1` |
| `Grade = 'MILL-WORKMEN'` | `category_mst.cata_desc` not OUTSIDER / CONTRACTOR / STAFF |
| `Work_HR + Night_HR` | `working_hours - idle_hours`, plus the night allowance by `spell_mst.spell_code` |
| `@SP_SDate`, `@SP_EDate` | `pay_period.FROM_DATE`, `TO_DATE` |
| `@SP_PDate`, `@SP_NDate` | `attendance_date`, `next_date` in the request; `next_date` defaults to `attendance_date` |
| `RestDay` (`SUN`, `MON`, ...) | `hrms_ed_official_details.off_day` (1 = Sunday ... 7 = Saturday) |
| `PayWHoliday`, `IsManual = 'A'` / `'Y'` | `hrms_holiday_transactions`, `manual = 0` / `1` |

### Differences from the procedure

- **Shift-hours rule not included.** For periods listed in `PayWHolidayEligShift`, the procedure also
  accepts workers whose hours equal their shift's set hours, even below 8. That table is not in the
  `nbjcl` database, so the rule cannot run here.
- **Off days differ from the old data.** Some workers have an off day here but a blank `RestDay` in the
  old system. Results can differ from the old system when a chosen date falls on their off day
  (Sunday for nearly all of them).
