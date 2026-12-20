# Legacy vs web spec: DA Rate Setup, DA Rate Update, Wages Rate Setup

Legacy dir: `/var/www/nbclpyhback/docs/superpowers/SmartEye-NBJCL/Smart_Eye/Source/SmartEyeMaster/SmartEyeMaster/`
Web: `/var/www/nbclpyhback/src/hrms/nbjclMasterData.py` (da_* 283-406, wages_* 411-512),
`/var/www/nbclnxtfront/src/app/dashboardportal/nbjclMasterData/_components/screens.ts` (DA_SETUP 8-24, DA_UPDATE 26-36, WAGES_RATE 38-56), `DocDialog.tsx`, `docForms.ts`.

Tenant facts checked (nbjcl, read-only): PayODARate columns = CompCode, Location, DocEntry, eb_id, branch_id, EffDate, SubGroup, Category, EName, DA_Amt, DA_HR, CreateDate, PCName, UserID (no UnitCode, Grade, EGroup, OrgECode, DA_Inc_Eligible). All 96,362 migrated rows have Category '' and SubGroup ''; 2,400 have DA_Amt = 0. PayOWagesRate has no UnitCode/OrgECode/UserName; RateType values '', 'T', plus 6 odd ones. PaySalaryPeriod has locked 'P...' and 'S...' periods.

FrmFind convention (FrmFind.cs 722-736): picked row cols 0..4 -> SelectedCode, SelectedName, SelectedParentCode, SelectedParentName, SelectedDocEntry.

---

## 1. FrmDARate - "DA Rate Setup" (table PayODARate, TableMaster 1325)

### 1.1 Header controls (screen order)
Left panel (Panel2, 1600-1715):
| Label | Control | Bound to | Pick / default |
|---|---|---|---|
| Company | TxtCompanyName (+ hidden-ish TxtCompanyCode, disabled/readonly 1638-1643) | Connectivity.CompName / CompCode | set on Load (2573-2574) |
| Location | TxtLocationName | Connectivity.CompLocation | Load (2575) |
| DA Amt (+/-) | txtDAAmt (1686-1705) | Revise delta, may be negative | blank; cleared by Fill/Save/Cancel/Add/Find |
| DA Hours | txtDAHr (1637, 1657) | Revise filter: hours value | blank |
| [Revise] button (1626) | | | |

Right panel (Panel1, 1716-1842):
| Label | Control | Bound to | Pick / default |
|---|---|---|---|
| FNE Date (Label69, 1814) | txtEffDate DateTimePicker short (1815) | EffDate of the document | today; hidden lblEffDate = date at load (2576), never updated afterwards |
| Grade (1842) | txtGrade | Grade | F5 / LostFocus: TBLF5 query FieldName='EGrade' (+ `and T0.GrdName like 'x%'`) (3850-3906) |
| E. Group (1785) | txtEGroup (+ hidden txtEGroupCode 1755) | EGroup | F5 / LostFocus: TBLF5 'EGroup' (+ `GrpName like`) (3908-3966) |
| Subgroup (1804) | txtSubGroup | SubGroup | F5 / LostFocus: TBLF5 'ESubGroup' with #GRPCODE = group code (+ `SubGrpName like`) (3968-4031) |
| [Fill] button (1744) | | | |

Tabs (tbcDA 2112-2152): "General" (Grd) and "Exception" (GrdEx). Bottom: [&Save], [&Cancel] (Panel3 2061-2091), [Close] (2110). Toolstrip: Find, Add (others not wired).

### 1.2 Grids
Both grids are built at runtime from GRDS (Load 2595-2609; Add 2960-2967).
- Grd (General): S.No.(ro), OrgE.Code (ro), E.Code, E.Name, Old DA (ro), New DA (=DA_Amt), HR (=DA_HR). Hidden: CompCode, Location, UnitCode, DocEntry, EffDate, Grade, EGroup, SubGroup, Category, OldDAHR, CreateDate, PCName, UserID.
- GrdEx (Exception): same visible columns (GrdExColECode/EName/OrgECode/DAAmt/DAHR).
- No computed column; S.No. renumbered on every CellEndEdit (3019).
- Adding rows by hand (empty new-row) is allowed **only for SuperUser='Y'** (2583-2592); others can only Fill and edit. Row delete is off (2023, 2153).
- E.Code cell edit: lookup `Select Distinct ECode, EName, OrgECode from PayOEMP Where Active='Y' and (ECode='x' OR OrgECode='x')` (3027-3030); E.Name cell edit: `... and EName Like 'x%'` (3055-3058). F5 on either opens the full active list (3169-3220). Ctrl+F: InputBox "Enter ECode " / "Enter EName " and jump to the row (3222-3285).
- GrdEx lookups add old DA_Amt / DA_HR (latest EffDate <= FNE date) and fill New DA / HR from them (3407-3475, 3718-3780).

### 1.3 Buttons
- **Fill** (2658-2734): `Select ECode, EName, OrgECode, (TOP 1 DA_Amt where ECode and EffDate <= FNE date order EffDate desc) DA_Amt, (same) DA_HR from PayOEMP Where Active='Y' and Grade='<grade>' [and EGroup=..] [and SubGroup=..]`. Clears both grids + DA Amt/Hours; each row: Old DA = New DA = DA_Amt, OldHR = HR = DA_HR (0 when none). Then disables FNE Date and Fill (2730-2731).
- **Revise** (2613-2656): requires DA Amt <> 0 ("Please Enter DA Amount.") and DA Hours <> 0 ("Please Enter DA Hours."). For every General row whose HR = DA Hours: `New DA = Format(Old DA + DA Amt, "#0.00")`. Rows with a different HR are untouched. Exception grid untouched.
- **Save** (2757-2930): see 1.4/1.5. After success: "Data Saved Successfully", grids cleared, FNE date + Fill + Save re-enabled, DA Amt/Hours cleared.
- **Cancel** (2932-2942) / **Add** (2949-2968): clear grids, AddNew='Y', re-enable FNE Date/Fill/Save, clear DA Amt/Hours (Add also rebuilds grid columns).
- **Find** (2970-3000): list `CompCode, Location, DocEntry, EffDate, Grade, EGroup, SubGroup` grouped by Comp/Loc/EffDate/Grade/EGroup/SubGroup, ordered EffDate desc; first 3 cols hidden. Note: the DocEntry/EffDate shown are sub-selects of the **latest** doc of that Grade/EGroup/SubGroup (2974-2975), so every row of a group opens the latest doc (legacy bug). Opens via GetDocDetails(DocEntry).
- **Close**: dispose.

### 1.4 SQL / document key
- Document = (CompCode, Location, Grade, EGroup, SubGroup, EffDate), one DocEntry per document.
- **GetDocDetails** (2246-2430): `Select * from PayODARate where CompCode, Location, DocEntry = DE order by EffDate, Grade, EGroup, SubGroup, Category, ECode`; sets header Eff date/Grade/EGroup/SubGroup from first row; Old DA = New DA = saved DA_Amt. Then **appends new joiners**: PayOEMP rows with Grade NOT IN (OUTSIDER, CONTRACTOR), `DOJ > MAX(EffDate) of PayODARate` and `DOJ <= doc EffDate`, ECode not already having DA_Amt>0 before the max EffDate, same Grade/EGroup/SubGroup, with DA_Amt '0' and DA_HR = doc's DA_HR (2283-2289, 2357-2428).
- **GetLastEffDate** (2224-2244): for the group (Comp, Loc, Grade, EGroup, SubGroup): LastEffDate = MAX(EffDate); NDE = MAX(DocEntry of whole table)+1; ODE = DocEntry of latest doc of the group with EffDate <= lblEffDate (load date) else 1.
- **Save** (2857-2919): if LastEffDate > FNE date -> refuse. FillIntoGrid(NDE) stamps CompCode, Location, UnitCode '01', DocEntry, EffDate, Grade, EGroup, SubGroup, CreateDate now, PCName, UserID (2432-2486). If FNE date = LastEffDate: `Delete from PayODARate where Comp, Loc, Grade, EGroup, SubGroup and DocEntry = ODE` and re-stamp with ODE (2866-2877). SaveGridData inserts every Grd row with non-blank ECode (Connectivity.cs 1598). Then for each GrdEx row: `Update PayODARate Set DA_Amt=x, DA_HR=y Where ECode=.. and EffDate=.. and DocEntry=<doc>` (2884-2912) -> exception rows only override employees that are in the General grid; errors swallowed.

### 1.5 Validations (exact text)
| Where | Rule | Message |
|---|---|---|
| Revise 2618 | DA Amt = 0 | "Please Enter DA Amount." |
| Revise 2624 | DA Hours = 0 | "Please Enter DA Hours." |
| Save 2769 | no company | "Please Select the Company Details." |
| Save 2775 | no location | "Location Can't Be BLank." |
| Save 2781 | date inside a PaySalaryPeriod (CompCode only, any Code) with Locked='Y' | "Period <Name> is Locked,\rModification NOT Allowed" |
| Save 2786 | General grid empty | "Kindly Enter atleast ONE Employee DA Amount." |
| Save 2804 | General row with blank E.Code or E.Name | "Please Enter Employee Code/Name in Line No - n" |
| Save 2829 | Exception row blank code/name | "Please Enter Employee Code/Name in Line No - n" |
| Save 2842 | Exception row DA Amt = 0 or HR = 0 | "Please Enter DA Amt/HR in Line No - n" |
| Save 2860 | group LastEffDate > FNE date | "Previous Eff.Date is dd/MM/yyyy\rYou can't make Earlier/Same Day Entry." |
| Grid 2508/2549 | employee already in another line | "Employee Already Selected in Line No. - n" (row cleared/removed) |
Note: General-grid DA_Amt/HR are NOT validated (0 is allowed; new joiners come in with 0).

### 1.6 DIFFERENCES vs web port (DA_SETUP)
1. **Revise missing.** Web has no "DA Amt (+/-)" / "DA Hours" fields nor Revise button (screens.ts 8-24, DocDialog 319-341). Legacy 2613-2656: for each line with HR = DA Hours, New DA = round(Old DA + DA Amt, 2); messages "Please Enter DA Amount." / "Please Enter DA Hours.". Add as a header bulk action.
2. **Zero DA rejected in web, allowed in legacy.** Web da_save 392-393 refuses any line with DA_Amt <= 0 or DA_HR <= 0 ("please enter DA Amt/HR"). Legacy only checks this on Exception rows (2842); General lines may carry 0 (2,400 migrated rows have DA_Amt 0). Relax to General-grid behaviour (at least allow DA_Amt = 0).
3. **New joiners not appended on open.** Legacy GetDocDetails 2283-2289/2357-2428 appends employees who joined after the last DA date up to this date with DA 0. Web da_doc 326-350 returns only saved lines (Fill must be pressed manually, and Fill replaces the grid).
4. **Old DA basis differs.** Legacy Fill uses latest DA with EffDate <= FNE date (2663-2664) and on open Old DA = saved DA (2334-2336), so Revise on a re-opened doc adds to the saved value. Web `_da_old` uses EffDate < date (289-296). Decide which Old DA Revise should use; legacy = in-force on/at the date.
5. **Default HR for an employee with no DA history**: legacy 0 (2664 IsNULL(..,0)), web 208 (299-301). Minor.
6. **Earlier/same-day rule granularity.** Legacy: per document group - date must be >= the group's MAX(EffDate) (2224-2234, 2859-2863), message "Previous Eff.Date is dd/MM/yyyy\rYou can't make Earlier/Same Day Entry.". Web: per employee "has a later DA rate" (382-386). Web message lacks the "Previous Eff.Date is ..." date. Consider including the last date in the message.
7. **Period lock scope.** Legacy PeriodLocked checks any locked PaySalaryPeriod of the company (CompCode only, any Code, 2740-2741, includes 'S' periods). Web `_locked(...,"P")` checks only Code LIKE 'P%' and also filters Location (161-167). Decide; legacy is wider.
8. **Key fields.** Legacy header = FNE Date + Grade + E. Group + Subgroup (1785-1842, Fill 2668-2676, key 2233). Web = Eff. Date + optional Category (screens.ts 11-14; Category column, 283-286). Grade/EGroup aren't tenant columns so a category mapping is reasonable, but SubGroup *is* a tenant column and web never sets it. Confirm Category is the agreed stand-in.
9. **Label**: legacy date label is "FNE Date" (1814); web "Eff. Date".
10. **Grid columns**: legacy S.No., OrgE.Code (ro), E.Code, E.Name, Old DA, New DA, HR. Web lacks OrgE.Code (no tenant column; could show old code if hrms has one) and labels "SlNo"/"E. Code"/"E. Name" (DocDialog 353-355). Cosmetic.
11. **Exception tab missing** (2139-2190, save 2819-2855, 2884-2912). Functionally covered by editing New DA per line in web; only needed if users expect a separate override list. Low priority; if kept, its validation is "Please Enter DA Amt/HR in Line No - n".
12. **Row add restricted to SuperUser** in legacy (2583-2592); web lets every user Add Employee. Decide whether to gate Add Employee by role.
13. **Messages**: legacy "Kindly Enter atleast ONE Employee DA Amount." (2789) vs web "Kindly enter at least one line" (DocDialog 240); legacy "Please Enter Employee Code/Name in Line No - n" vs web "Line n: please select the employee". Cosmetic.
14. **Fill locks the key**: legacy disables FNE Date + Fill after Fill (2730-2731) until Save/Cancel/Add. Web keeps them editable but clears lines on key change (DocDialog 199-204) - equivalent, OK.
15. Web extras not in legacy: Delete Entry, per-line remove, view-only when later rates exist. Fine, just noted.

---

## 2. FrmDAUpdate - "DA Rate Update" (table PayODaRate, 820; title 1553)

### 2.1 Header controls (tab order 0..11)
| Label | Control | Bound to | Pick / default |
|---|---|---|---|
| Company (1435) | TxtCompanyName (+ TxtCompanyCode) | CompName/CompCode | Load, read-only (1596-1600) |
| Location (1421) | TxtLocationName | CompLocation | Load, read-only (1598-1601) |
| W.E.F.Date (1393) | TxtEDate DateTimePicker short (1237) | EffDate | today; focused on load (1602) |
| Unit (1407) | TxtUnit | UnitCode | F5: `Select UCode from OUNIT group by UCode` (1618) |
| Employee (1379) | TxtECode + TxtEName (+ TxtOrgEcode 1527-1539) | ECode / EName / OrgECode | F5: `Select Ecode,Ename,Grade,Egroup from payOEMP Where Grade='MILL-WORKMEN'` (1657); LostFocus: same with `ECode Like '%x%'` (1673-1674) then EMPDtl fills OrgECode, Name, Grade, Group (1628-1642) and FetchPrevDADtls |
| Grade (1365) | TxtGrade | Grade | from employee; F5 `Select GrdName from PayEGRADE Where GrdName NOT IN('CONTRACTOR','OUTSIDER')` (1720) |
| Group (1351) | TxtGroup | EGroup (and Category) | from employee |
| DA Amt (1337) | TxtDAAmt | DA_Amt | blank |
| DA Hour (1222) | TxtDAHour | DA_HR | defaulted to previous DA_Hr (1578) |
| Prev Eff Date (1089) | TxtPrefEffDate, read-only/disabled | | FetchPrevDADtls |
| Prev DA Amt (1159) | TxtPrevDaAmt, read-only | | FetchPrevDADtls |
| Prev DA Hour (1131) | TxtPrevDaHr, read-only | | FetchPrevDADtls |
FetchPrevDADtls (1568-1580): `Select Top 1 DA_Amt, DA_Hr, EffDate From PayODARate Where ECode=x And EffDate < WEF Order By EffDate Desc`.

### 2.2 Grid
None - single-employee form.

### 2.3 Buttons
- **Save** (1730-1790): DocEntry = GetNextDocEntry = MAX(DocEntry) where CompCode +1 (Connectivity.cs 1133). `Delete From PayODARate Where ECode=x And CompCode=c And EffDate=wef` then `Insert (CompCode, Location, UnitCode, DocEntry, EffDate, Grade, EGroup, SubGroup='', Category=<Group text>, OrgECode, ECode, EName, DA_Amt, DA_HR, DA_Inc_Eligible='Y', CreateDate=GetDate(), PCName, UserID)`. Success "Data Saved Successfully."; error "Data Not Updated.\r<msg>". Then clear fields, Save visible, Update hidden.
- **Find** (toolstrip, 1792-1859): list `Select EffDate, ECode, EName from PayODaRate Where CompCode, Location order by EffDate Desc, ECode` (all DA rows, whatever screen made them). Loads `Select * ... where EffDate=.. and ECode=..` into the fields; hides Save, shows Update.
- **Update** (1861-1919): same delete + insert as Save with a new DocEntry, but column list omits OrgECode and DA_Inc_Eligible. "Data Updated Successfully." / "Data Not Updated.\r<msg>".
- **Add** (toolstrip, 1965-1968): clearcontrols (Unit, ECode, EName, Grade, Group, DA Amt, DA Hour).
- **Close** (1563).

### 2.4 Document key
(CompCode, ECode, EffDate) - one employee, one row, new DocEntry on every save; saving replaces any DA row of that employee and date regardless of which screen created it.

### 2.5 Validations
None in code (no blank/zero/date/lock checks). Only SQL errors -> "Data Not Updated.\r<msg>".

### 2.6 DIFFERENCES vs web port (DA_UPDATE)
1. **Document shape.** Legacy is a single-employee form keyed (ECode, EffDate) (1765, 1816). Web groups all updates of a date into one multi-line entry keyed (EffDate, Category='DA UPDATE') (screens.ts 26-36, nbjclMasterData.py 283-286, 313-323). Acceptable if agreed, but Find must also be able to open any employee/date.
2. **Override vs block.** Legacy Save deletes any PayODARate row of that employee+date (from DA Setup too) and inserts (1765). Web refuses: "<ecode> already has a DA rate of this date under '<category>'" (375-380). To match legacy, DA Update should replace the employee's row of that date whatever its Category.
3. **Back-dating allowed in legacy.** Legacy has no later-rate and no lock check. Web blocks if the employee has a later DA (382-386) and if the period is locked (365). Confirm the stricter rule is intended (if so, keep, but it is a behaviour change).
4. **Find scope.** Legacy Find lists every PayODARate row (EffDate, ECode, EName) (1797-1799). Web list shows only Category='DA UPDATE' groups (314); migrated single-employee updates (Category '') are not reachable from DA Update.
5. **Previous-rate display missing.** Legacy shows Prev Eff Date, Prev DA Amt, Prev DA Hour (1089-1159, 1568-1580). Web shows only "Old DA"; no previous date or previous HR column.
6. **Defaults.** Legacy: DA Hour = previous DA_Hr, DA Amt blank (1578). Web: New DA = old amount, HR = old HR or 208 (299-301). Minor.
7. **Employee filter.** Legacy pick list only Grade='MILL-WORKMEN' (1657, 1673). Web candidates = all joined workers of the branch (350). Decide.
8. **Unit / Grade / Group fields** (1407, 1365, 1351) absent in web; tenant table has no UnitCode/Grade/EGroup, so OK. Legacy wrote Category = Group text (1752); web writes 'DA UPDATE' - new convention, migrated data has ''.
9. **Labels**: "W.E.F.Date" (1393) vs web "W.E.F. Date"; "DA Amt"/"DA Hour" vs web "New DA"/"HR". Cosmetic.
10. **Zero DA**: legacy saves any value (no check); web requires DA_Amt > 0 and HR > 0 (392-393).
11. Messages: legacy "Data Saved Successfully." / "Data Updated Successfully." / "Data Not Updated.\r..." vs web "DA rates saved for n employees". Cosmetic.

---

## 3. FrmWagesRate - "Wages Rate Setup" (table PayOWagesRate, 845)

### 3.1 Header controls
| Label | Control | Bound to | Default |
|---|---|---|---|
| Company (1343) | TxtCompanyName (+ TxtCompanyCode disabled 1296-1301) | CompName/CompCode | Load (2110-2111) |
| Location (1324) | TxtLocationName | CompLocation | Load (2112); Enter jumps to Eff. Date (2170-2172) |
| Eff. Date (1376) | txtEffDate DateTimePicker short (1377) | EffDate | today; hidden lblEffDate (1365-1366) = load date, set to doc date on Find (1668) |
No Grade/Group, no Fill. UnitCode defaults to "01" if blank (2139-2142).

### 3.2 Grid (GRDS, 2131-2138)
S.No.(ro), E.Code, E.Name, Basic (FBasic), B/HR (FBasic_HR), VB (VBasic, Y/N), VB/HR (VBasic_HR), DA (DA_All Y/N), NS (NS_All Y/N), OT (OT_All Y/N), B/C (BeamChange_All Y/N), Inc. (Incentive Y/N), Ext (Extra_All Y/N), Oil (Oil_All Y/N), HRA (Y/N), HRA Rate (num), PF, ESI, PTax, LWF, Quarter (Y/N), HRD.
Hidden but carried: AddNew, CompCode, Location, UnitCode, DocEntry, Grade, EGroup, SubGroup, OrgECode, EffDate, RateType, Basic, Basic_HR, FBasicInc(_HR), INCR_BAS, EXPAY1-4, ADHOC, ATDBNS, OT_Rate, OT_HR, LTA, Leave, Bonus, Spl_All, Gas, Clean, Convence, Mobile, Tiffin, CreateDate, UpdatedDate, PCName, UserID, UserName.
- No computed column. Flag cells are upper-cased on edit and anything not "Y" becomes "N" (2429-2777).
- Rows can be added by hand only for SuperUser='Y' (2120-2128); no row delete.
- E.Code edit: `Select Distinct ECode, EName, OrgECode from PayOEMP Where Active='Y' and (ECode='x' OR OrgECode='x')`; E.Name edit: `EName Like 'x%'`; F5 full list (2372-2425, 2869-2921). On pick -> CheckDuplicatID, then **GetPrevWagesDetails(OrgECode)** (1465-1644): `Select TOP 1 * from PayOWagesRate where (OrgECode=x OR ECode=x) and EffDate <= <Eff. Date> order by EffDate desc` -> copies every rate column into the line (hidden ones too), AddNew='Y'.
- Ctrl+F InputBox find (2924-2988).

### 3.3 Buttons
- **Find** (2321-2345): `Select CompCode, Location, UnitCode, CONVERT(.. EffDate,103) EffDate from PayOWagesRate where Comp, Loc group by Comp, Loc, UnitCode, EffDate order by EffDate desc`; GetDocDetails(UnitCode, EffDate) (1646-1866): all rows of that Comp/Loc/UnitCode/EffDate whose ECode is in PayOEMP, EName from PayOEMP; AddNew='N'.
- **Save** (2186-2292): validations below; GetLastEffDate (1445-1463): LastEffDate = MAX(EffDate) of whole Comp/Loc (all employees), NDE = MAX(DocEntry)+1, ODE = DocEntry of the doc dated lblEffDate. Refuse if LastEffDate > Eff. Date. FillIntoGrid(NDE) (1868-2064): stamps Comp, Loc, UnitCode '01', DocEntry, EffDate; RateType <> 'P' -> 'T'; every flag not 'Y' -> 'N'; CreateDate now for new rows, UpdatedDate now; PCName, UserID, UserName. If Eff. Date = LastEffDate: `Delete from PayOWagesRate where Comp, Loc, UnitCode, EffDate = last and DocEntry = ODE`, restamp with ODE (2269-2283). SaveGridData inserts all rows. "Data Saved Successfully", grid cleared.
- **Cancel** (2294) / **Add** (2306): clear grid, AddNew='Y', enable Save.
- **Close** (2301).

### 3.4 Document key
(CompCode, Location, UnitCode, EffDate) with one DocEntry. Each document holds only the employees revised on that date; an employee's rate = latest row on/before a date.

### 3.5 Validations
| Where | Rule | Message |
|---|---|---|
| 2197 | no company | "Please Select the Company Details." |
| 2203 | no location | "Location Can't Be BLank." |
| 2209 | grid empty | "Kindly Enter atleast ONE Employee Wages Rate." |
| 2227 | blank code/name | "Please Enter Employee Code/Name in Line No - n" |
| 2236 | (Basic + FBasic) = 0 OR (Basic_HR + FBasic_HR) = 0 | "Please Enter Basic Rate/HR in Line No - n" |
| 2263 | company-wide last wages date > Eff. Date | "Previous Eff.Date is dd/MM/yyyy\rYou can't make Earlier/Same Day Entry." |
| 2086 | duplicate employee | "Employee Already Selected in Line No. - n" |
No period-lock check in legacy wages save.

### 3.6 DIFFERENCES vs web port (WAGES_RATE)
1. **Earlier-date rule is company-wide in legacy.** Legacy refuses any date earlier than the latest wages date of the whole Comp/Location (1449-1453, 2262-2266). Web only refuses when one of the entry's employees has a later rate (487-491), so a new back-dated document can be created for other employees. Message also lacks "Previous Eff.Date is dd/MM/yyyy".
2. **Basic validation.** Legacy: (Basic + FBasic) = 0 or (Basic_HR + FBasic_HR) = 0 (2236-2246). Web: FBasic <= 0 or FBasic_HR <= 0 (496-497). Same in practice today (no row has FBasic 0 with Basic > 0), but strictly the legacy sum rule should be used since Basic/Basic_HR are carried from the previous rate.
3. **Period lock added.** Web refuses locked 'P' periods (476); legacy wages has no lock check. Intentional tightening? Confirm.
4. **RateType normalisation.** Legacy forces RateType <> 'P' to 'T' on save (1895-1899). Web copies the previous row's RateType unchanged (500-501); 11,169 rows have '' and 6 have odd values, which legacy would rewrite to 'T'.
5. **Extra "Old Basic" column** in web (screens.ts 44, nbjclMasterData.py 423, 451) - not in legacy grid. Keep or drop by preference.
6. **Prev rate on pick is <= date** in legacy (1471) and in web wages_lines (468, before_only=False) - OK. But wages_save takes hidden columns from `prev` with EffDate < date (492, 500) when the line is new to that date - same result unless a same-date row exists; OK.
7. **Row add restricted to SuperUser** in legacy (2120-2128); web lets everyone Add Employee.
8. **Delete**: legacy cannot remove rows or delete a document; web has per-line remove + Delete Entry with worker_rate_mst revert. Extra (fine).
9. **Labels**: grid labels match the GRDS list (Basic, B/HR, VB, VB/HR, DA, NS, OT, B/C, Inc., Ext, Oil, HRA, HRA Rate, PF, ESI, PTax, LWF, Quarter, HRD) - order matches. Only "SlNo" vs "S.No." and "E. Code" vs "E.Code" differ. Cosmetic.
10. **HRA Rate <= 100** check is web-only (498-499, screens.ts 47). Fine.
11. **Find/open**: legacy loads only rows whose ECode is still in PayOEMP (1655); web loads all rows of the date. Fine.
12. Messages: "Kindly Enter atleast ONE Employee Wages Rate." (2212) vs web "Kindly enter at least one line". Cosmetic.
