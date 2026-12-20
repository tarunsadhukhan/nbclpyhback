# Design — NBJCL "Master Data" menu, matched to the legacy Smart-Eye forms

**Date:** 2026-12-20
**Repos:** `nbclpyhback` (backend) + `nbclnxtfront` (frontend)
**Tenant:** `nbjcl` (branch 87 = legacy NJB / FACTORY)
**Status:** Decisions taken by the implementer under the user's rule "pages as per legacy code"; deviations listed in §4.

Per-form legacy specs (controls, grids, SQL, exact messages, legacy line numbers):
`specs/nbjcl-master-data/spec_A.md` (DA Rate Setup, DA Rate Update, Wages Rate Setup),
`spec_B.md` (Staff Salary Setup, PTAX Rate Setup, Holiday Master),
`spec_C.md` (Work Type Master, Work Type Allocation, Dept. Voucher Rate, Emp. Voucher Rate).
Legacy source: `docs/superpowers/SmartEye-NBJCL/Smart_Eye/Source/SmartEyeMaster/SmartEyeMaster/<Form>.cs` (git-ignored).

## 1. Architecture (already built, first version)

- Backend router `src/hrms/nbjclMasterData.py` (`/api/nbjclMasterData/{screen}/setup|list|doc|lines|save|delete`);
  screen code in `src/hrms/nbjclmd/` — `common.py` (helpers, worker_rate_mst sync), `da.py`, `wages.py`,
  `staff.py`, `ptax.py`, `worktype.py`, `voucher.py`.
- Frontend `src/app/dashboardportal/nbjclMasterData/`: generic `DocPage` (list) + `DocDialog` (entry), config in
  `_components/screensRates.ts`, `screensStaff.ts`, `screensVoucher.ts`. Generic features: key fields, pick/free
  lines, Fill, Add Employee, `tools` (header inputs + button changing all lines), `info` (read-only facts from the
  doc), `oneLine`, `lockSaved`.
- DA and wages saves keep worker_rate_mst in step (the web wages process reads it). Stays.

## 2. Changes per screen (follow legacy)

### DA Rate Setup (FrmDARate)
- Key labels "FNE Date" + "E. Group" (E. Group = worker category = legacy EGroup; stored in PayODARate.Category).
- Columns: OrgE.Code (ro, hrms_ed_official_details.legacy_code), E.Code, E.Name, Old DA (ro), New DA, HR.
- Tool **Revise**: inputs "DA Amt (+/-)", "DA Hours"; for every line whose HR = DA Hours: New DA = Old DA + DA Amt
  (2 decimals). Messages "Please Enter DA Amount." / "Please Enter DA Hours.".
- DA 0 is allowed (legacy general lines). HR > 0 still required only when DA > 0.
- Old DA = DA in force on or before the date; on an opened entry Old DA = the saved DA.
- Opening an entry also appends new joiners (joined after the last DA date, never had a DA) with DA 0.
- Earlier-date rule per E. Group: date earlier than the group's latest date refused:
  "Previous Eff.Date is dd/MM/yyyy\rYou can't make Earlier/Same Day Entry." (same date = the open entry).
- Period lock: any locked PaySalaryPeriod of the company containing the date (P or S).

### DA Rate Update (FrmDAUpdate)
- Single-employee form (`oneLine`): keys "W.E.F. Date" + "Employee" (joined workers); info Prev Eff Date,
  Prev DA Amt, Prev DA Hour (latest DA before the date); line DA Hour (default prev), DA Amt (blank).
- Save replaces any DA row of that employee and date, whatever screen made it; Category = the employee's category.
- List (Find) = every PayODARate row: EffDate, E.Code, E.Name, DA — paged, newest first.
- Back-dating allowed (legacy). Locked-period guard kept (deviation §4).

### Wages Rate Setup (FrmWagesRate)
- Earlier-date rule company-wide (latest EffDate of PayOWagesRate for the location), legacy message.
- Basic check: (Basic + FBasic) = 0 or (Basic_HR + FBasic_HR) = 0 → "Please Enter Basic Rate/HR in Line No - n".
- RateType saved as 'T' unless 'P'. Drop the web-only Old Basic column. Headers "S.No.", "E.Code".

### Staff Salary Setup (FrmPayOSAL_NJB)
- Keys: Eff. Date, Grade, Sub Group (separate selects) + Location (kept, deviation §4).
- Tool **Revise**: inputs Basic Amt (+/-), Basic Hours, DA Amt (+/-), DA Hours; for rows with Old Basic > 0:
  Basic = Old Basic + input, Basic/HR = Basic Hours; same for DA.
- Fill = active employees of the group that already have a salary row on or before the date (legacy inner join).
- NJB + Sub Group STAFF: on Fill, OTHR = days in the month of Eff. Date × 8.
- On save, amounts whose flag is not Y are zeroed (HRARate, GasAmt, CoalDays+CoalRate, WashingAmt, ConveyanceAmt,
  MobileAmt, FoodingAmt, SpecialAmt, OTRate+OTHR, LICAmt, LIPAmt).
- Basic = 0 refused; Basic/HR = 0 refused when Grade <> 'STAFF'.
- EGroup saved as '01 - PERMANENT'. Old Basic / Old DA of an opened entry = the saved values.
- Earlier-date rule per group, legacy message.

### PTAX Rate Setup (FrmPTaxRate)
- Rate1 and Rate2 > 0 ("Please Enter Rate1 and Rate2 in Line No - n"); Amt > 0 from line 2 ("Please Enter Amt in
  Line No - n"). Legacy messages. Overlap / Rate1 ≤ Rate2 checks stay (web extras).

### Holiday Master (FrmHoliday → existing hrmsmasters/holdidayMasters)
- Add **Remarks** (holiday_master.remarks VARCHAR(255) NULL; migration applied to every tenant DB that has
  holiday_master) to API and grid.
- Year picked from existing years + current + next; picking an existing year opens it.
- Legacy messages. Keep the web's extra protections.

### Work Type Master (FrmWorkTypeMst)
- `lockSaved`: saved rows can't be edited or removed; only new rows are added. Save inserts new rows only.

### Work Type Allocation (FrmWorkTypeAllocation)
- Columns ID (ro) and WType shown; Grade options = PayEGrade grades plus any grade already saved.

### Dept. Voucher Rate (FrmDptVchRate_NBJCL)
- Key = Eff. Date + Department + **Shift** (header). Shift on lines read-only (= key).
- Tool: Rate, R/D Rate, S-Rate copied to every line.
- Zero Rate refused: "Kindly, Enter Rate in Line No. - n". Earlier-date message "Previous Eff.Date is dd/MM/yyyy\r
  You can't make Earlier Entry." per department + shift.
- List: every active department × active shift with its latest date (blank when never rated).
- Fill: previous entry of the same dept + shift, plus occupations of the department never rated.
- Columns: Occupation, Rate, R/D Rate, WShift, S-Rate. No Delete Entry (legacy has none).

### Emp. Voucher Rate (FrmEmpVchRate_Dept_Ocp)
- Rate column removed (legacy hidden, always 0); Final Rate = Sp.Rate.
- Key label "Eff. Date". Earlier date than the company's latest date refused (same day allowed):
  "Previous Eff.Date is dd/MM/yyyy\rYou can't make Earlier/Same Day Entry.". Future date: "Post Date Entry Not Allowed.".
- New line shift blank. Lines without employee are skipped silently. Empty: "Kindly Enter atleast ONE Occupation Rate.".
- No Delete Entry.

## 3. Out of scope
Print / Export / record navigation toolbars (inert in legacy). Ctrl+F in-grid find.

## 4. Deliberate deviations from legacy
1. SuperUser-only "add row by hand" is not ported (the portal has no SuperUser flag): every user with edit access may add.
2. Locked-period guard kept on DA Rate Update and Wages Rate Setup (legacy has none): processed wages must not change.
3. Staff Salary and PTAX keep a Location select (legacy = login location); default FACTORY.
4. DA Rate Setup E. Group = worker category (tenant has no Grade / EGroup on PayODARate).
5. Workers come from hrms_ed_* (status 35 JOINED), not PayOEMP; staff stay on PayOEMP.
6. worker_rate_mst sync (user decision 2026-12-20).

## 5. Review outcome (2026-12-20)
Fixed after the per-group legacy review:
- worker_rate_mst: a DA / wages save is carried into the worker's later rows that still hold the old value, up to the
  next date of that rate table (`_wr_carry`); the wages process reads the latest row.
- DA Rate Update: blank DA Amt refused (legacy failed the SQL); DA Hour pre-filled from the previous DA (`DocData.newRow`);
  list leaves out the 551 2021 rows without an employee link.
- DA Rate Setup: a new entry waits for the E. Group before opening (an old-program entry no longer locks the keys).
- Staff: Sub Group options filter by the chosen Grade (multi-grade sub groups listed under each); Location defaults to FACTORY.
- Holiday: remarks column hidden on tenants without it (`has_remarks`); migration file reordered for the project runner.
- Emp. Voucher: Fill copies the latest entry's lines to a new date (legacy Find → change date → Save).
- Dept. Voucher list newest date first; blank date opens as today.
Left as is (accepted): Dept. Voucher does not append never-rated occupations to a saved date (they would block the
save at Rate 0); front-end empty-grid / blank-key messages differ in wording from legacy; no unique key on the voucher
tables (same as legacy).
