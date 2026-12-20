# Spec C: Work Type Master, Work Type Allocation, Dept. Voucher Rate, Emp. Voucher Rate

Legacy dir: /var/www/nbclpyhback/docs/superpowers/SmartEye-NBJCL/Smart_Eye/Source/SmartEyeMaster/SmartEyeMaster/
Web: /var/www/nbclpyhback/src/hrms/nbjclMasterData.py, /var/www/nbclnxtfront/src/app/dashboardportal/nbjclMasterData/_components/screens.ts
Line numbers below are legacy-file line numbers unless prefixed "py:" (nbjclMasterData.py).

Live nbjcl data checked: WType = {1 DUTY, 2 OT, 4 VOUCHER}; WType1 = 4 rows, grades MILL-WORKMEN / OUTSIDER;
PayDptVchRate WShift = '' 911, A 1396, B 1233, C 1579; PayVchRate 62,258 rows and Rate = 0 on ALL of them
(confirms the hidden/read-only Rate column); Shift has A/B/C active.

---------------------------------------------------------------------------------------------------
## 1. FrmWorkTypeMst.cs - window text "Work Type" (350), table WTYPE (190)

### Header
None. Form = one grid + GroupBox with Save / Close.

### Grid `Grd` (310-333)
| # | Column | Header | Width | Edit |
|---|--------|--------|-------|------|
| 1 | GrdColSLNO | SLNO | 60 | editable on NEW rows only; loaded rows set ReadOnly (384-386) |
| 2 | GrdColWTYPE | WTYPE | 250 | editable on NEW rows only; loaded rows ReadOnly (381-383) |
| 3 | GrdColUpdated | Updated | hidden, read-only | dirty flag "Y" |

AllowUserToDeleteRows = false after load (389). No lookups.

### Events
- Load (393): GetParentCon; GetDocDetails = `Select * From WTYPE` (358) -> rows (SLNO, WTYPE), both cells locked.
- CellEndEdit (466): sets Updated = "Y" on current row, SendKeys {Up}.
- KeyDown Enter (473): TAB + UP. Leave (484): SendKeys Enter.
- Save (399-459): for each grid row (excl. new-row) with Updated = "Y":
  `Delete From WTYPE Where SLNO='x'  INSERT INTO WTYPE (SLNO,WTYPE) VALUES('x','name')`, batched, one ExecuteNonQuery.
  Rows NOT marked updated are untouched (no full replace). Success: "Data Saved." (456) then reload.
  Error: MsgBox "Problem In Saving" (452).
- Close (461): Dispose.

### Validations
None (no blank, duplicate, range or uppercase checks). Existing rows can't be edited or deleted at all
(locked cells + delete disabled) - effectively append-only master.

### DIFFERENCES vs web
1. Web allows editing/renaming existing SlNo + WType and removing rows (work_type_save py:729 full DELETE + reinsert).
   Legacy: existing rows read-only (381-386) and row delete disabled (389) - append-only. Lock existing lines
   (SlNo + name read-only, no remove icon) or at least block renaming/removing.
2. Web save is full replace (py:750-751); legacy only upserts changed rows (419-433). Equivalent outcome only if
   existing rows are locked (item 1).
3. Web uppercases WType and limits to 20 chars (py:744); legacy stores as typed. Minor - keep but note.
4. Web adds checks legacy doesn't have (SlNo 1..999, duplicate SlNo/name, "used in Work Type Allocation"). Fine
   (improvements); duplicate SlNo in legacy would silently overwrite via delete+insert.
5. Labels: legacy headers "SLNO" / "WTYPE"; web "SlNo" / "Work Type". Cosmetic.
6. Success message matches ("Data Saved.").

---------------------------------------------------------------------------------------------------
## 2. FrmWorkTypeAllocation.cs - window text "FrmWorkTypeAllocation" (389), table WType1

### Header
None.

### Grid `Grd` (350-379)
| # | Column | Header | Width | Edit |
|---|--------|--------|-------|------|
| 1 | GrdColWTypeID | ID | 50 | read-only (518), PeachPuff; F5 lookup |
| 2 | GrdColWType | WType | default | read-only (519), filled by lookup |
| 3 | GrdColGrade | Grade | 120 | read-only (520), PeachPuff; F5 lookup |
| 4 | GrdColRestDay | Rest Day | 50 | editable Y/N |
| 5 | GrdColLeave | Leave | 50 | editable Y/N |

### Lookups (F5, Grd_KeyDown 589-626)
- ID cell: `Select SLNo, WType from WType order by SLNo` -> ID = code, WType = name.
- Grade cell: `Select Grade from WType1` (614) - i.e. grades already present in WType1 itself (no grade master).

### Events
- Load (508): BLANK, GetDocDetails = `select ISNULL((Select top 1 WType from WType where SLNO=T0.WTypeId),'') WType,* from WType1 T0` (404);
  Save button DISABLED (522) until a cell is edited.
- CellEndEdit (558-587): RestDay / Leave normalised: anything other than Y/y -> "N", "y" -> "Y"; enables Save.
- Save (524-556): "Grid Can't Empty." (MsgBox 48) if row count < 1 (check sits inside the row loop, so in practice
  it never fires for an empty grid); disables Save; SaveData (437-506):
  `Delete from WType1` then `Insert INTO WType1(WTypeID,Grade,RestDay,Leave) Values(...)` for every row (full replace).
  Success "Data Saved Successfully" (MsgBox 64), then BLANK() - grid is CLEARED, not reloaded (bug), Save disabled.
  Error: ex.Message (16), Save re-enabled.
- Close (628): Dispose.

### Validations
Only "Grid Can't Empty." No blank-ID/Grade check, no duplicate check.

### DIFFERENCES vs web
1. Grade option source: legacy F5 lists `Select Grade from WType1` (614); web lists `PayEGrade WHERE Active='Y'`
   (py:756). Web is the sensible master, but confirm the grade names match (WType1 holds MILL-WORKMEN / OUTSIDER;
   PayEGrade has 5 rows) - if a saved WType1 grade is not in active PayEGrade, work_alloc_save rejects it
   (py:770 uses all PayEGrade, OK) but the select can't display it (setup filters Active='Y'). Include inactive /
   saved grades in the options.
2. Legacy shows separate ID + WType columns (366-370); web one "Work Type" select showing name only. Consider label
   "SlNo - WType" in options for parity.
3. Legacy disables Save until an edit (522, 586); web always enabled. Cosmetic.
4. Legacy clears the grid after save (548) - bug; web should reload (fine, do not copy).
5. Web adds blank/duplicate checks (py:771-777) - improvement. Message "Grid Can't Empty." and
   "Data Saved Successfully" match.
6. Legacy flag entry is free text Y/N normalised (558-587); web checkbox. Equivalent.

---------------------------------------------------------------------------------------------------
## 3. FrmDptVchRate_NBJCL.cs - window text "Daily Voucher Rate" (2048), table PayDptVchRate

### Header controls (screen order)
Left panel (Panel2):
- "Company" (Label1) TxtCompanyName (F5: `Select CompCode,CompName from ADM1 Group by CompCode,CompName`, 2397) +
  TxtCompanyCode (read-only, disabled). Default = Connectivity.CompCode/CompName (2281-2282).
- "Location" (Label2) TxtLocationName (F5: `Select Location From ADM1 group by Location`, 2421). Default CompLocation.
Right panel (Panel1), 3 rows x 2:
- "Eff. Date" txtEffDate DateTimePicker short (1563), TabIndex 0, focused on load.  | "Rate" txtRate (bulk, default 0)
- "Department" TxtDeptName read-only (1709) + hidden TxtDeptCode; set only from Grd double-click / Find. | "R/D Rate" txtRDRate (bulk)
- "W. Shift" txtWShift read-only (1638); set only from Grd double-click / Find.                            | "S-Rate" txtSRate (bulk)

### Grid 1 `Grd` (left, 1487; browse list, all read-only)
CompCode (hidden), Location (hidden), "Eff. Date" (80), "Dept. Code" (75), "Dept. Name" (175), "Shift" (40).
Fill (GetGrdData 2158): every ACTIVE ODPT department x every ACTIVE SHIFT.DES (cross join), with the latest
EffDate of PayDptVchRate for that CompCode/Location/DeptCode/WShift (or '' -> shows 01/01/1900).
Double-click (2536) -> GetGrdEntryData(comp, loc, dept, effdate, shift).

### Grid 2 `GrdEntry` (right, 1509; entry lines; AllowUserToDeleteRows=false)
| # | Column | Header | Edit |
|---|--------|--------|------|
| 1 | GrdEntryColOcpCode | OccpCode | hidden, read-only |
| 2 | GrdEntryColOcpName | Occupation | read-only; F5 on it: `Select OcpCode, OcpName from ODPT Where DeptCode='<dept>' Order By OcpCode, OcpName` (2643) sets code, name and WShift = txtWShift |
| 3 | GrdEntryColRate | Rate | editable, formatted #0.00 on end-edit |
| 4 | GrdEntryColRRate | R/D Rate | editable, #0.00 |
| 5 | GrdEntryColWShift | WShift | read-only (= header shift) |
| 6 | GrdEntryColSRate | S-Rate | editable |

GetGrdEntryData (2215-2276):
```
Select ... from PayDptVchRate Where CompCode=C and Location=L and DeptCode=D and EffDate=E and WShift=S
UNION
Select C,L,E, DeptCode, DeptName, OcpCode, OcpName Designation, 0,0,S,0 from ODPT T0
 Where DeptCode=D and DeptCode+'/'+OcpCode NOT IN (Select DeptCode+'/'+OcpCode from PayDptVchRate Where DeptCode=T0.DeptCode ...)
```
i.e. saved lines of that dept+shift+date, plus ODPT occupations of the dept that have NEVER had any rate (any
date/shift/active state). Header EffDate/Dept/Shift are set from row 0.
New-date workflow: double-click the latest entry, change Eff. Date, adjust, Save (copies forward).

### Bulk actions (header textboxes)
- txtRate LostFocus (2442): format #0.00; if value changed since GotFocus -> set Rate of EVERY GrdEntry line = txtRate.
- txtRDRate LostFocus (2475): same for R/D Rate.
- txtSRate LostFocus (2508): same for S-Rate.

### Buttons / toolbar
- Save (2290): validations below, SaveData, "Data Saved Successfully." then clears both grids/header and reloads Grd.
- Cancel (2372) / toolbar Add (2684): clear grids + header (Rate/R/D/S-Rate = "0"), reload Grd.
- Close (2385).
- Toolbar Find (2665): `Select CompCode, Location, DeptCode, MAX(EffDate) EffDate, DeptName from PayDptVchRate Group by CompCode, Location, DeptCode, DeptName`
  (first 2 cols hidden) -> GetGrdEntryData(comp, loc, dept, maxdate, "A")  - shift hard-coded "A".
- Print Preview / Print / EMail / Export Excel / First/Prev/Next/Last / PLD / Form Setting: no handlers (no-ops).

### Save SQL (SaveData 2063)
`Delete from PayDptVchRate Where CompCode, Location, EffDate, DeptCode AND WShift = txtWShift`
then `Insert INTO PayDptVchRate Select ... UNION ...` one per line: CompCode, Location, EffDate, DeptCode,
DeptName, OcpCode, Designation(=OcpName), Val(Rate), Val(RRate), WShift(line), Val(SRate), GETDATE(), PCName[1..20], UserName.
Document key = (CompCode, Location, EffDate, DeptCode, WShift).

### Validations (btnSave_Click 2290-2370), in order
1. Company blank -> "Please Select the Company Details."
2. Location blank -> "Location Can't Be BLank."
3. DeptCode or DeptName blank -> "Department Can't Be BLank."
4. GrdEntry rows < 2 -> "Kindly Enter atleast ONE Occupation Rate."
5. GetLastEffDate (2142): MAX(EffDate) for CompCode/Location/DeptCode AND WShift; if > Eff. Date ->
   "Previous Eff.Date is dd/MM/yyyy\rYou can't make Earlier Entry."  (same date allowed = overwrite). No superuser bypass.
6. Any line with Val(Rate) = 0 -> "Kindly, Enter Rate in Line No. - n" and focus that cell.
Error on execute -> "Unable to Save Data.\r" + message.

### DIFFERENCES vs web
1. DOCUMENT KEY: legacy is per Dept + Shift (2070, 2147-2148, 2225, Grd shift column 2027). Web key is Dept only with
   WShift as a line column (screens.ts DEPT_VOUCHER, py:824 `_dept_key`, py:822 DEPT_WHERE). Effects: (a) saving one
   shift in web replaces all shifts of that dept/date; (b) the "later date" check (py:861) and editable flag
   (py:836, 852) are per dept instead of per dept+shift - a later A-shift rate blocks editing B-shift. Add `shift`
   as a key field (select from active SHIFT incl. '' for old rows), filter delete/last-date/doc/list by it, and set
   every line's WShift = header shift (column read-only, 1554).
2. BULK RATE FIELDS missing: legacy header Rate / R/D Rate / S-Rate textboxes apply the value to all lines on change
   (2442-2534). Web has no equivalent - add three header inputs or an "Apply to all lines" action.
3. MISSING VALIDATION: Rate = 0 on any line -> "Kindly, Enter Rate in Line No. - n" (2333-2344). Web accepts 0 (py:878).
4. Message text: legacy "Previous Eff.Date is dd/MM/yyyy\rYou can't make Earlier Entry." (2328); web says
   "... You can't make an Earlier Day Entry." (py:863). Align.
5. Browse list: legacy Grd lists every active dept x active shift with its latest date, including combos never
   rated (2160-2164) - the way to start a dept/shift's first entry. Web list (py:828) shows only saved
   dept/date groups. Starting a new dept works via the Create dialog, so acceptable, but list should show Shift and
   ideally only the latest date per dept+shift as legacy does.
6. Fill source: legacy adds ODPT occupations that have never had a rate in ANY row of PayDptVchRate, regardless of
   ODPT.Active (2222). Web adds active ODPT occupations missing from the previous entry (py:854-855). Web is
   arguably better; note inactive-occupation difference.
7. Column order: legacy Occupation, Rate, R/D Rate, WShift, S-Rate (1509-1517); web Occupation, W. Shift, Rate,
   R/D Rate, S-Rate. Minor.
8. Occupation is read-only in legacy, chosen only by F5 restricted to the dept (2643); web select filtered by dept - equivalent.
9. Legacy has no delete; web has Delete Entry (dept_delete py:893) - extra, OK, but must also be per shift (item 1).
10. Success message: legacy "Data Saved Successfully."; web "Voucher rates saved for n occupations". Cosmetic.
11. Window title legacy "Daily Voucher Rate" vs menu "Dept. Voucher Rate". Cosmetic.

---------------------------------------------------------------------------------------------------
## 4. FrmEmpVchRate_Dept_Ocp.cs - window text "Daily Voucher Payment" (1680), table PayVchRate

### Header controls
- "Company" TxtCompanyName (F5 ADM1, 2017) + TxtCompanyCode read-only; default Connectivity.CompCode/Name.
- "Location" TxtLocationName (F5 ADM1 Location, 2041); default CompLocation.
- "Eff. Date" (Label69, 1305) txtEffDate DateTimePicker short (1306), focused on load.
- lblGetDate "Post Date" - HIDDEN label (1294-1295) holding today's date (1939); only used for the future-date check.

### Grid `Grd` (1327; AllowUserToDeleteRows=false)
| # | Column | Header | Edit | Lookup (F5 = full list; typing + end-edit = filtered list) |
|---|--------|--------|------|------|
| 1 | GrdColECode | E. Code | editable, max 10 | `Select Distinct ECode, EName from PayOEMP Where Active='Y'` (+ `and ECode='x'`) |
| 2 | GrdColEName | E. Name | editable (PeachPuff) | same, `and EName Like 'x%'` |
| 3 | GrdColDeptCode | Dept. Code | editable | `Select DeptCode, DeptName from ODPT [Where DeptCode='x'] Group By ...` - resets Occp |
| 4 | GrdColDeptName | Dept. Name | editable | same, `DeptName Like 'x%'` - resets Occp |
| 5 | GrdColOccpCode | Occp. Code | editable | `Select OcpCode, OcpName from ODPT Where DeptCode='<line dept>' [And OcpCode='x']` |
| 6 | GrdColOccpName | Occp. Name | editable | same, `OcpName Like 'x%'` |
| 7 | GrdColShift | Shift | READ-ONLY (1633), F5 only: `Select DES Shift from SHIFT Group By DES` (2469, no Active filter); no default |
| 8 | GrdColRate | Rate | READ-ONLY + HIDDEN (1641-1642) - never entered; 0 on new lines |
| 9 | GrdColSpRate | Sp.Rate | editable (PaleGreen), max 7, #0.00 |
| 10 | GrdColRestDayRate | RestDay Rate | editable (PaleGreen), max 7 (no formatting) |
| 11 | GrdColFRate | Final Rate | read-only; = Val(Rate) + Val(SpRate), recomputed on Sp.Rate end-edit (2225) |

Duplicate check CheckDuplicatID (1879): key ECode/DeptCode/OccpCode/Shift on employee pick; message
"Employee Already Selected in Line No. - n"; clears ECode/EName and removes the row (unless it is the new-row).
(Only checked when picking the employee, not when changing dept/occp/shift.)

### Buttons / toolbar
- Save (1943): validations, SaveData, "Data Saved Successfully." then grid cleared, focus Eff. Date.
- Cancel (1994) / toolbar Add (2516): clear grid.
- Close (1999).
- Toolbar Find (2485): CompCode "NJB": `Select DeptCode, OcpCode, EffDate, DeptName, Designation from PayVchRate Where Comp/Loc Group By EffDate, DeptCode, OcpCode, DeptName, Designation Order By EffDate Desc, DeptCode, OcpCode`;
  else MAX(EffDate) grouped by DeptCode/OcpCode. First 2 columns hidden. Selection's EffDate (col 2) ->
  GetDocDetails: `Select * from PayVchRate Where CompCode, Location, EffDate Order by SlNo` (1698-1701) -
  loads the WHOLE date (all depts/occupations), sets Eff. Date.
- Print/Export/navigation toolbar items: no handlers.

### Save SQL (SaveData 1766)
`Delete from PayVchRate Where CompCode, Location, EFFDate` then Insert ... Select ... UNION per line, skipping
lines whose ECode is blank (1788): CompCode, Location, EffDate, SlNo = grid row index + 1, DeptCode, DeptName,
OcpCode, Designation, WShift, ECode, EName, Val(Rate), Val(SpRate), Val(RestDayRate), Val(FRate), GETDATE(),
PCName[1..20], UserName. Document key = (CompCode, Location, EffDate).

### Validations (btnSave_Click 1943-1992), in order
1. "Please Select the Company Details."
2. "Location Can't Be BLank."
3. Grid rows < 2 -> "Kindly Enter atleast ONE Occupation Rate." (sic - same text as dept form)
4. Eff. Date > today -> "Post Date Entry Not Allowed." (MsgBox 16)
5. If Connectivity.SuperUser <> "Y": MAX(EffDate) of PayVchRate for Comp/Location (whole table, 1868) > Eff. Date ->
   "Previous Eff.Date is dd/MM/yyyy\rYou can't make Earlier/Same Day Entry." (same date actually allowed: compare > 0).
   SuperUser bypasses.
6. On save error: "Unable to Save Data.\r" + message.
No rate checks, no dept/occp required.

### DIFFERENCES vs web
1. RATE COLUMN: legacy Rate is hidden + read-only (1641-1642), never entered; all 62,258 legacy rows have Rate = 0,
   so Final Rate = Sp.Rate. Web shows Rate as an editable number (screens.ts EMP_VOUCHER) and saves it (py:944).
   Make Rate read-only/hidden (keep loading it), or confirm with user that Rate entry is a wanted change.
2. MISSING VALIDATION: earlier-date lock - non-superusers cannot save a date earlier than MAX(EffDate) of
   PayVchRate for the company/location (1977-1985), message "Previous Eff.Date is dd/MM/yyyy\rYou can't make
   Earlier/Same Day Entry.", superuser bypass. Web emp_save (py:919) has only the future-date check; emp_list marks
   every date editable (py:910) and emp_delete (py:964) has no checks. Add the check (with a superuser/admin
   bypass) to save and delete, and mark older dates view-only for non-superusers.
3. LABEL: the visible header label is "Eff. Date" (1305); "Post Date" is a hidden label (1294-1295). Web key label
   "Post Date" and list header "POST DATE" (screens.ts) - rename to "Eff. Date".
4. Shift default: legacy new lines have blank shift, chosen only via F5 from SHIFT (1633, 2465-2481); web newRow
   defaults WShift "A" (screens.ts). Decide: default blank to match legacy, or keep "A" deliberately.
5. Blank employee lines: legacy skips lines with blank E. Code at save (1788); web rejects them
   ("Line n: please select a working employee", py:931). Web stricter - acceptable, or drop blank lines client-side.
6. Message text: legacy empty-grid message is "Kindly Enter atleast ONE Occupation Rate." (1967); web
   "Kindly Enter atleast ONE Employee Rate." (py:952). Align if exact parity wanted.
7. Employee source: legacy PayOEMP Active='Y' (2064, 2328); web HRMS workers with status 35 (py:181, joined_only).
   Fine given HRMS is master, but ensure codes match PayOEMP ECode.
8. Duplicate rule: same key (ECode/Dept/Occp/Shift) and same message "Employee Already Selected in Line No. - n"
   (1905 vs py:940) - matches. Legacy removes the duplicate row; web just refuses save. OK.
9. SlNo: legacy = grid row index + 1 including skipped blanks (1797); web = line number (py:943). Equivalent.
10. Final Rate formula Rate + SpRate matches (2225 vs py:945, screens calc). Sp.Rate negative allowed both.
11. Find for company NJB lists (EffDate, Dept, Occp) groups but opens the whole date (1700); web list groups by
    date - equivalent. Web list search covers ECode/EName/date - fine.
12. Legacy shows code and name columns separately (E. Code/E. Name, Dept. Code/Dept. Name, Occp. Code/Occp. Name);
    web uses combined "code - name" selects. Cosmetic.
13. Legacy has no delete button; web Delete Entry exists - must respect item 2 lock.
14. Window title legacy "Daily Voucher Payment". Cosmetic.
