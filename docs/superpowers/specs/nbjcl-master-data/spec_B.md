# Spec B: Staff Salary Setup / PTAX Rate Setup / Holiday Master (legacy vs web)

Legacy dir: `docs/superpowers/SmartEye-NBJCL/Smart_Eye/Source/SmartEyeMaster/SmartEyeMaster/`
Line numbers below are from the legacy .cs files unless prefixed with `web:`.
Common legacy framework: grids are built at runtime from `GRDS` (`Connectivity.TBLGRDS` / `AddColumnsInGrid`); `Connectivity.SaveGridData(Grd, TBLDef1, TableMaster, keyCol)` INSERTs every grid row whose key column is non-blank (QueryManager/Connectivity.cs:807). Company / Location come from the login (`Connectivity.CompCode / CompLocation`); for nbjcl that is `NJB` / `FACTORY` (web `LEGACY_SCOPE = {87: ("NJB","FACTORY")}`). On all three forms only a SuperUser can add grid rows (`AllowUserToAddRows` only when `SuperUser = 'Y'`).

---

## 1. FrmPayOSAL_NJB: "Staff Salary Setup" (table PayOSAL, line 1093)

### 1.1 Header controls (screen / tab order)
| # | Label | Control | Binding / lookup | Default |
|---|---|---|---|---|
| 1 | Company | TxtCompanyName (+ hidden/disabled TxtCompanyCode, RO) | Connectivity.CompName / CompCode (2536-2537) | login company |
| 2 | Location | TxtLocationName | Connectivity.CompLocation (2538) | login location (FACTORY) |
| 3 | Grade | txtGrade, ReadOnly textbox, F5 lookup (tab 0) | `Select GrdName Grade From PayEGrade` (2498), all grades incl. worker grades; picking clears grid (2505) | blank |
| 4 | Sub Group | txtSubGroup, ReadOnly, F5 lookup (tab 1) | `Select Distinct SubGroup From PayOEMP Where Grade='<grade>'` (2522), no location / active filter; clears grid | blank |
| 5 | Eff. Date | txtEffDate DateTimePicker, Short format (tab 2) | lblEffDate (hidden) keeps the opened entry's date (1784, 2056) | today |
| 6 | Fill | button (tab 3) | see 1.3 | |
| Revise panel | Basic Amt (+/-) txtBasicAmt (tab 2), Basic Hours txtBasicHr (3), DA Amt (+/-) txtDAAmt (4), DA Hours txtDAHr (5), Revise button (6) (1599-1686) | | blank |
| Bottom | Save, Cancel, Close | | |
| Toolstrip | Find, Add (others: print/export/navigation not wired) | | |

### 1.2 Grid columns (GRDS; visible)
SlNo (RO), ECode, EName (editable, lookup), OldBasic (RO, = GrdColOldBasicAmt, right aligned 2566), BasicAmt "Basic", BasicHR "Basic/HR", OldDA (RO, GrdColOldDAAmt), DAAmt "DA", DAHR "DA/HR", HRA, HRARate "HRA Rate", Gas, GasAmt, Coal, CoalDays, CoalRate, Washing, WashingAmt, Conveyance "Conv.", ConveyanceAmt "Conv.Amt", Mobile, MobileAmt, Fooding, FoodingAmt, Special, SpecialAmt, TA, NightAllow, OTAllow, OTRate, OTHR, LTA, Leave, Bonus, PF, ESI, PTax, TDS, ITAX, HRD, ELEC, LIC, LICAmt, LIP, LIPAmt.
Hidden: AddNew, CompCode, Location, UnitCode, DocEntry, Grade, EGroup, SubGroup, EffDate, CreatedDate, UpdatedDate, PCName, UserID.
No computed columns. Flags are Y/N text.

Grid cell behaviour:
- ECode cell edited: lookup `Select Distinct ECode, EName from PayOEMP Where Active='Y' and ECode='<typed>'` (3052-3072); EName edited: same with `EName Like '<typed>%'` (3081-3101). F5 on ECode/EName: all active PayOEMP (3191-3239). Not restricted to the selected Grade/SubGroup/Location.
- Duplicate: `CheckDuplicatID` -> "Employee Already Selected in Line No. - n", clears and removes the row (2444-2482).
- Any edit marks the row AddNew='Y' and renumbers SlNo (3029-3048).
- Ctrl+F: InputBox "Enter ECode " / "Enter EName " and jumps to the matching row (3240-3305).
- Enter moves to next visible cell; at last cell of last row focuses Save (3116-3190).

### 1.3 Buttons
- **Fill** (2635-2851). Requires Grade ("Please Select Grade.") and SubGroup ("Please Select SubGroup."). Query:
  `PayOEMP T0 LEFT JOIN PayOSAL T1 ON ECODE` `WHERE T0.Active='Y' AND T0.Location=<login location> AND T0.Grade=<grade> AND T0.SubGroup=<subgroup> AND T1.EffDate IN (latest PayOSAL EffDate of that ECode <= txtEffDate)`. The T1 condition in WHERE makes it an inner join: employees with no PayOSAL row on/before the date are NOT filled. BasicAmt / DAAmt = latest PayOSAL value <= date; all other columns from that latest row. OldBasic = BasicAmt, OldDA = DAAmt (same values as the new columns). AddNew='Y'.
  **OTHR rule (2787-2800):** if CompCode = 'NJB' and SubGroup = 'STAFF', OTHR = (days in the month of Eff. Date) x 8 (last day of month x 8); otherwise OTHR from the latest row. (Legacy builds "01/(month+1)/year" so a December date would fail.)
  Disables Fill after a non-empty fill (2848).
- **Revise** (2573-2633): for every row: if OldBasic > 0 then Basic = OldBasic + Val(Basic Amt (+/-)), Basic/HR = Val(Basic Hours); else Basic = OldBasic. If OldDA > 0 then DA = OldDA + Val(DA Amt (+/-)), DA/HR = Val(DA Hours); else DA = OldDA. Values formatted #0.00. (A blank Basic Hours / DA Hours sets HR to 0.00 for rows with Old > 0.)
- **Save** (2853-2964): validations (1.5); `GetLastEffDate()` for (CompCode, login Location, Grade, SubGroup): LastEffDate, NDE = MAX(DocEntry)+1 over the whole table, ODE = DocEntry of the entry at lblEffDate (1893-1913). If LastEffDate > Eff. Date: block. `FillIntoGrid(NDE)` stamps every row (2137-2442): CompCode, Location (login), UnitCode '01', DocEntry, Grade, **EGroup = '01 - PERMANENT' hard-coded (2164)**, SubGroup, EffDate, CreatedDate/UpdatedDate (new rows both = now; old rows UpdatedDate only), PCName, UserID, and **clears dependent values when the flag is not 'Y'**: HRA!=Y -> HRARate=0; Gas -> GasAmt=0; Coal -> CoalDays=0, CoalRate=0; Washing -> WashingAmt=0; Conveyance -> ConveyanceAmt=0; Mobile -> MobileAmt=0; Fooding -> FoodingAmt=0; Special -> SpecialAmt=0; OTAllow -> OTRate=0, OTHR=0; LIC -> LICAmt=0; LIP -> LIPAmt=0; and any non-'Y' flag becomes 'N'. If Eff. Date = LastEffDate: `DELETE PayOSAL WHERE CompCode, Location, UnitCode='01', EffDate=LastEffDate, DocEntry=ODE` then re-stamp with ODE (keeps the old DocEntry). Then INSERT all rows with non-blank ECode. "Data Saved Successfully", grid cleared, AddNew='Y'.
- **Cancel** (2966): clear grid, re-enable Fill/Save. **Add** (2979): same + rebuild grid. **Close**: dispose.
- **Find** (2996-3022): `Select Distinct ... DocEntry|EffDate(dd/mm/yyyy)|Grade|SubGroup [FNE Details], Grade, SubGroup, EffDate FROM PayOSAL WHERE CompCode AND Location=<login> GROUP BY ... ORDER BY EffDate DESC, Grade, SubGroup`. Opening: `GetDocDetails` (1915-2135) loads `PayOSAL WHERE CompCode, Location, DocEntry, EffDate, Grade, SubGroup`; sets Eff. Date, lblEffDate, Grade, SubGroup; **OldBasic/OldDA = the saved BasicAmt/DAAmt of the same row** (not the previous rate). Fill disabled.

### 1.4 Document key
(CompCode, Location = login, Grade, SubGroup, EffDate) + DocEntry (global MAX+1; reused on same-date re-save).

### 1.5 Validations (exact text)
| Where | Rule | Message |
|---|---|---|
| Fill 2640 | Grade blank | "Please Select Grade." |
| Fill 2646 | SubGroup blank | "Please Select SubGroup." |
| Save 2871 | Company blank | "Please Select the Company Details." |
| Save 2877 | Location blank | "Location Can't Be BLank." |
| Save 2883 | Grade blank | "Grade Can't Be BLank." |
| Save 2889 | SubGroup blank | "SubGroup Can't Be BLank." |
| Save 2895 | no rows | "Kindly Enter atleast ONE Employee Wages Rate." |
| Save 2913 | ECode or EName blank | "Please Enter Employee Code/Name in Line No - n" |
| Save 2922 | BasicAmt = 0, or (BasicHR = 0 and Grade <> 'STAFF') | "Please Enter Basic Rate/HR in Line No - n" |
| Save 2936 | group LastEffDate > Eff. Date | "Previous Eff.Date is dd/MM/yyyy\rYou can't make Earlier/Same Day Entry." |
| Grid 2464 | duplicate employee | "Employee Already Selected in Line No. - n" |

### 1.6 DIFFERENCES vs web port (staff_* in nbjclMasterData.py, STAFF_SALARY in screens.ts)
1. **Revise bulk action missing** (header Basic Amt (+/-), Basic Hours, DA Amt (+/-), DA Hours + Revise button; 1599-1686, 2573-2633). Web DocDialog has no bulk revise. Add the 4 inputs + Revise with the exact formula (only rows with Old > 0; HR overwritten from the input).
2. **NJB STAFF OTHR rule missing** (2787-2800): on Fill, OTHR must be days-in-month(Eff. Date) x 8 when CompCode='NJB' and SubGroup='STAFF'. Web `_staff_line` copies OTHR from the previous row. staffSalaryProcess uses OTRate/OTHR*OTHrs, so this changes OT pay.
3. **Flag-off clearing missing** (2173-2395): web save stores amounts even when the flag is N. Zero HRARate, GasAmt, CoalDays+CoalRate, WashingAmt, ConveyanceAmt, MobileAmt, FoodingAmt, SpecialAmt, OTRate+OTHR, LICAmt, LIPAmt when their flag is not Y.
4. **Basic validation missing** (2922-2930): web accepts Basic = 0 and Basic/HR = 0. Add "Please Enter Basic Rate/HR in Line No - n" (BasicHR only required when Grade <> 'STAFF', so required for 'OTHER STAFF').
5. **EGroup**: legacy saves '01 - PERMANENT' always (2164); web saves PayOEMP.EGroup. Decide (legacy-exact would hard-code).
6. **Fill population**: legacy fills only active employees that already have a PayOSAL row on/before the date (inner-join effect, 2663); web fills every active employee of the group with zero defaults. Combined with item 4, either restrict Fill like legacy or keep it and rely on the Basic validation.
7. **Location scope**: legacy Location is the login location (FACTORY) for Fill, Find, Save, last-date check (2662, 3001, 1900). Web group select and list include other PayOEMP locations (HEAD OFFICE groups appear). Restrict to ctx `l` or confirm HEAD OFFICE should be editable from the mill branch.
8. **Header shape**: legacy has separate Grade (F5 from PayEGrade) and Sub Group (F5 from PayOEMP by grade) fields, plus Eff. Date and Fill in that tab order (1804-1833). Web has one combined "Location / Grade / Sub Group" select, restricted to EType='STAFF' grades. Acceptable, but label/order differ.
9. **Earlier-date rule**: legacy blocks when the group's MAX(EffDate) > Eff. Date (group level, 1893-1913, 2936). Web blocks only when a line's employee has a later rate (`_later`, per employee), so an earlier-dated entry for a group can be created if its employees are new. Also staff_doc editability is per employee while staff_list `editable` is per group (inconsistent). Align to the group rule. Message text differs: legacy "Previous Eff.Date is dd/MM/yyyy You can't make Earlier/Same Day Entry."; web "{ECode} already has a later salary rate. You can't make an Earlier/Same Day Entry."
10. **Old Basic / Old DA on an opened entry**: legacy shows the saved value of the same row (2087-2096); web shows the rate before the date. Web is arguably more useful; note it as intended or change.
11. **Empty save**: legacy "Kindly Enter atleast ONE Employee Wages Rate." (2898); web blocks client side with "Kindly enter at least one line" but backend accepts empty lines as a delete. Web also has a Delete Entry button and locked-period check that legacy lacks (extras, keep).
12. **Add Employee scope**: legacy grid lookup offers any active PayOEMP employee (3052-3101) and only for SuperUser; web candidates are the group's employees only and for everyone. Fine, but note the difference.
13. **Missing grid helpers**: Ctrl+F find-by-ECode/EName in grid (3240-3305). Optional.
14. Web extra: HRA Rate <= 100 check (not in legacy). Keep.

---

## 2. FrmPTaxRate: "PTAX Rate Setup" (table PayOMiscRate, All_Type='PTAX', line 825)

### 2.1 Header controls
| # | Label | Control | Binding | Default |
|---|---|---|---|---|
| 1 | Company | TxtCompanyName / TxtCompanyCode (disabled, RO) | login (1562-1563) | |
| 2 | Location | TxtLocationName textbox | login location (1564) | FACTORY |
| 3 | Eff. Date | txtEffDate DateTimePicker short (1184-1188); hidden lblEffDate | | today, focused on load |
| 4 | Fill | button | | |
| Bottom | Save, Cancel, Close; toolstrip Find, Add | | | |

### 2.2 Grid columns (GRDS)
S.No. (RO), FRate "Rate1", SRate "Rate2", FRate_HR "Amt". Hidden: CompCode, Location, UnitCode, EffDate, Type (All_Type). All formatted #0.00 on CellEndEdit (1813-1831). No computed columns. Rows can be added only by SuperUser (1567-1576); others can only edit filled rows.

### 2.3 Buttons
- **Fill** (1591-1656): `SELECT ... FROM PayOMiscRate WHERE CompCode, Location=<login>, All_Type='PTAX', EffDate = MAX(EffDate) for that CompCode/Location ORDER BY EffDate, FRate`; loads the slabs in force; disables Fill.
- **Save** (1658-1754): validations (2.5); `GetLastEffDate()` = MAX(EffDate) for CompCode/Location/PTAX (1440-1457). If Last > Eff. Date: block. `FillIntoGrid` stamps CompCode, Location, UnitCode '01', EffDate, Type 'PTAX' (1522-1558). If Eff. Date = Last: `DELETE ... WHERE CompCode, Location, All_Type='PTAX', EffDate=Last`. INSERT all rows with non-blank CompCode. "Data Saved Successfully"; grid cleared.
- **Cancel** (1756) / **Add** (1796): clear grid, enable Fill/Save. **Close**.
- **Find** (1769-1794): `Select Distinct CompCode, Location, EffDate EffDt, EffDate, Location Sal_Location FROM PayOMiscRate WHERE CompCode, Location=<login>, All_Type='PTAX' ORDER BY EffDate DESC`; opens via `GetDocDetails(date)` (1459-1520), `ORDER` not specified (DB order).

### 2.4 Key
(CompCode, Location = login, All_Type='PTAX', EffDate). No DocEntry.

### 2.5 Validations
| Line | Rule | Message |
|---|---|---|
| 1669 | Company blank | "Please Select the Company Details." |
| 1675 | Location blank | "Location Can't Be BLank." |
| 1681 | no rows | "Kindly Enter atleast ONE Employee DA Amount." (copy-paste text) |
| 1700 | Amt = 0 on any line except line 1 | "Please Enter Amt in Line No - n" |
| 1711 | Rate1 = 0 or Rate2 = 0 on any line | "Please Enter Rate1 and Rate2 in Line No - n" |
| 1725 | Last EffDate > Eff. Date | "Previous Eff.Date is dd/MM/yyyy\rYou can't make Earlier/Same Day Entry." (same date is allowed: replaces) |

Current data (nbjcl): FACTORY and HEAD OFFICE 2026-10-01: 1-20000 = 0, 20000.01-30000 = 100, 30000.01-50000 = 140, 50000.01-100000 = 170, 100000.01-99999999 = 208. First slab Amt 0, Rate1 starts at 1, never 0.

### 2.6 DIFFERENCES vs web port (ptax_* / PTAX_RATE)
1. **Rate1/Rate2 > 0 validation missing** (1711): web allows 0 (num min 0, backend `_value` lo=0). Add "Please Enter Rate1 and Rate2 in Line No - n" for FRate = 0 or SRate = 0.
2. **Amt > 0 for lines 2+ missing** (1700): web allows Amt 0 on any line. Add "Please Enter Amt in Line No - n" for line >= 2 (line 1 may be 0, as the data shows). Apply after sorting by Rate1 so "line 1" is the lowest slab.
3. **Location**: legacy is the login location only (1564, every WHERE). Web lets the user pick any PTAX location (setup unions distinct Locations + ctx l), and the list shows all locations. Decide whether HEAD OFFICE PTAX should be editable from the mill branch; if not, fix location = ctx `l` (read-only).
4. **Key order / labels**: legacy header is Company, Location, Eff. Date, Fill. Web keys Location then Eff. Date (OK). Web list adds SLABS and HIGHEST TAX (extras).
5. **Earlier-date message**: legacy "Previous Eff.Date is dd/MM/yyyy\rYou can't make Earlier/Same Day Entry."; web "...You can't make an Earlier Day Entry." Rule matches (earlier blocked, same date replaces).
6. **Fill**: legacy Fill is a button usable any time on a new date (latest slabs); web auto-offers fill only when the chosen date has no rows. Equivalent. Legacy Fill gets disabled after use; minor.
7. **Empty save**: legacy blocks with "Kindly Enter atleast ONE Employee DA Amount."; web client blocks ("Kindly enter at least one line") and Delete Entry exists (extra).
8. Web extras: Rate1 <= Rate2 and no-overlap checks, Delete Entry. Keep. Legacy restriction "only SuperUser may add rows" not ported.
9. Saved columns: legacy leaves DeptCode/DeptName/OcpCode/OcpName NULL; web writes ''. Harmless.

---

## 3. FrmHoliday: "Holiday Master" (table PayOHoliday, line 807) vs web HRMS Master > Holiday Masters (holiday_master)

### 3.1 Header controls
| # | Label | Control | Binding | Default |
|---|---|---|---|---|
| 1 | Company | TxtCompanyName / Code (RO) | login | |
| 2 | Location | TxtLocationName | login location | |
| 3 | Year | txtWYear, **ReadOnly**, F5 lookup (1340-1341, 1655-1684) | `Select Distinct WYear from PayOHoliday WHERE CompCode, Location UNION Year(GETDATE()) UNION Year(GETDATE())+1 ORDER BY WYear DESC`; picking (and LostFocus) loads that year's rows via GetDocDetails (1682, 1688) | blank |
| Bottom | Save, Cancel, Close; toolstrip Find, Add | | | |

### 3.2 Grid (GRDS)
SlNo (RO), HDate (Holiday Date, text dd/MM/yyyy), HEvent (Event), HRemarks (Remarks). Hidden: CompCode, Location, UnitCode, WYear. SlNo renumbered on CellBeginEdit (1734). CellEndEdit: non-date in HDate -> "Please Enter Valid Date in Line No - n" and clears it (1739-1756). Rows can be added only by SuperUser (1521-1530).

### 3.3 Buttons
- **Save** (1542-1635): validations; stamps CompCode, Location, UnitCode '01', WYear (1455-1488); `DELETE PayOHoliday WHERE CompCode, Location, WYear`; INSERT all rows (key WYear non-blank). "Data Saved Successfully"; grid cleared. No check that the date is inside WYear, no duplicate-date check.
- **Cancel** (1637) / **Add** (1717): clear grid and Year. **Close**.
- **Find** (1691-1715): distinct years for CompCode/Location ORDER BY WYear DESC; opens with GetDocDetails(year) (1396-1453): `SELECT * FROM PayOHoliday WHERE CompCode, Location, WYear` (no ORDER BY).

### 3.4 Key
(CompCode, Location, WYear). Whole year replaced on save.

### 3.5 Validations
| Line | Rule | Message |
|---|---|---|
| 1552 | Company blank | "Please Select the Company Details." |
| 1558 | Location blank | "Location Can't Be BLank." |
| 1564 | Year blank or 0 | "Enter Year in Correct Format." |
| 1570 | no rows | "Kindly Enter atleast ONE Date and Event." |
| 1588 | HDate blank / not a date | "Please Enter valid Date in Line No - n" (and clears the cell) |
| 1604 | HEvent blank | "Please Enter Event in Line No - n" |
| 1751 | cell edit, HDate not a date | "Please Enter Valid Date in Line No - n" |

### 3.6 DIFFERENCES vs web port (holidayMaster.py + hrmsmasters/holdidayMasters/)
1. **Remarks column missing** (GRDS HRemarks, 1444 loads `Remarks`). holiday_master has no remarks column and the web grid has only Date + Event. Add a `remarks` column (migration + ORM + API + grid) if the remarks are still wanted.
2. **Year selection**: legacy Year is read-only and chosen only from existing years plus current and next year (1669-1674); choosing an existing year opens it. Web "Add Year" accepts any 1900-2100 and refuses an existing year with "{y} already exists — edit it from the list". Consider limiting new years to current / next and opening the existing year instead of erroring.
3. **Message wording**: web "Enter year in correct format", "Please enter a valid date" / "Line n: Please enter a valid date", "Please enter the event", "Kindly enter at least one date and event". Legacy: "Enter Year in Correct Format.", "Please Enter valid Date in Line No - n", "Please Enter Event in Line No - n", "Kindly Enter atleast ONE Date and Event." Cosmetic.
4. **Scope**: legacy per CompCode + login Location (PayOHoliday); web per branch_id (holiday_master). PayOHoliday is not in nbjcl, and nothing in the nbjcl code reads it (only the winsome code does), so no sync is needed. Note: if a nbjcl legacy-table process ever needs PayOHoliday, it is missing.
5. **Save semantics**: legacy deletes and re-inserts the whole year (1620-1627); web keeps rows by holiday_id and refuses to delete a holiday used in hrms_holiday_transactions (extra, keep).
6. Web extras not in legacy: date-must-be-in-year, duplicate-date check, 255-char limit. Keep. SuperUser-only row add not ported.
7. Row order: legacy has no ORDER BY (insert order); web orders by date. Fine.
