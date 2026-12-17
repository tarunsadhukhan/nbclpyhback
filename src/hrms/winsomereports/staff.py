"""
STAFF > Check List / Abstract Report / Bonus — ports of the legacy "Smart Eye Salary" reports (report master
ORPSalary, files Reports/SmartEyeSalaryReport/*_WIL.rpt, form FrmSEyeSalaryReport).

Salary Sheet, Monthly Abstract and Staff PF & ESI Payable are the legacy Crystal commands, the bonus reports the
procs RPT_BonusRegister_Staff / RPT_BonusSlip_Staff, New Loan Checklist the proc RPT_NewLoanCheckList for Grade
STAFF. Attendance Checklist reads what the legacy Staff Attendance form reads, Salary Slip the Salary Sheet rows
plus the employee master: their two Crystal commands could not be recovered, nor the printed layouts of any of
the eight, so headings and totals are ours.

The month reports take any date of the month (every PayMAtten / PaySalary row is dated its month end).
"""
import calendar

from src.hrms.cashHands import amount_in_words
from src.hrms.winsomereports._common import _col, _dmy, _layout, _num, rows, scope_args, spec
from src.hrms.winsomereports.loans import new_loan_checklist

SC = "CompCode = :c AND Location = :l"
SUB = "(:sg = '' OR SubGroup = :sg)"
SUB_GROUPS = {"label": "Sub Group", "options": [{"value": s, "label": s} for s in ("STAFF", "SUB-STAFF")]}


def _month_args(b, t, sub_group: str) -> dict:
    return scope_args(b, sg=sub_group, d=t.replace(day=calendar.monthrange(t.year, t.month)[1]))


def _nums(pairs) -> list[dict]:
    return [_num(f, h, w) for f, h, w in pairs]


def _by_group(det, sums):
    """Details under "EGroup / SubGroup" headers with totals and a serial number per group."""
    n: dict[str, int] = {}
    for d in det:
        d["k"] = " / ".join(x for x in (d["EGroup"], d["SubGroup"]) if x)
        n[d["k"]] = d["sl"] = n.get(d["k"], 0) + 1
    return _layout(det, [lambda d: d["k"]], sums, "grp", "ECode")


EMP_COLS = [_col("grp", "Group", width=190), _num("sl", "SLNo", 70), _col("ECode", "ECode", width=90),
            _col("EName", "EName", width=220), _col("DeptName", "Department", width=170)]

ATTEN_NUMS = [("BasicAmt", "Basic", 100), ("DAAmt", "DA", 90), ("TotalDay", "Month Days", 90),
              ("PresentDay", "Present", 90), ("RestDay", "Rest Day", 90), ("PLDay", "PL", 70), ("CLDay", "CL", 70),
              ("SLDay", "SL", 70), ("AdjDay", "Adj. Day", 90), ("AbsentDay", "Absent", 90),
              ("PayableDay", "Payable Day", 100), ("OT_Hrs", "OT Hrs", 90), ("PFAdj", "PF Adj.", 100),
              ("NPFAdj", "NPF Adj.", 100), ("Chanda", "Chanda", 90), ("TDSAmt", "TDS", 90),
              ("Advance", "Advance", 90), ("SH_PAY", "SH Pay", 90), ("EXCESS", "Excess", 90)]


def attendance_checklist(db, b, f, t, extra):
    """StaffAttenCheckList_WIL: the month's staff attendance with the salary rate in force."""
    det = rows(db, f"""
        SELECT a.*, e.EName, (SELECT DeptName FROM ODPTMAST d WHERE d.DeptCode = a.DeptCode LIMIT 1) DeptName,
               IFNULL((SELECT BasicAmt FROM PayOSAL s WHERE s.ECode = a.ECode AND s.EDate <= a.EDate
                       ORDER BY s.EDate DESC LIMIT 1), 0) BasicAmt,
               IFNULL((SELECT DAAmt FROM PayOSAL s WHERE s.ECode = a.ECode AND s.EDate <= a.EDate
                       ORDER BY s.EDate DESC LIMIT 1), 0) DAAmt
        FROM (SELECT * FROM PayMAtten WHERE {SC} AND Grade = 'STAFF' AND EDate = :d AND {SUB}) a
        LEFT JOIN PayOEMP e ON e.ECode = a.ECode
        ORDER BY a.EGroup, a.SubGroup, a.ECode""", _month_args(b, t, extra))
    return [*EMP_COLS, *_nums(ATTEN_NUMS)], _by_group(det, [x[0] for x in ATTEN_NUMS if x[0] != "TotalDay"])


DAY_NUMS = [("MonthDays", "Month Days", 90), ("Present", "Present", 80), ("DO", "Rest Day", 80), ("PL", "PL", 70),
            ("CL", "CL", 70), ("SL", "SL", 70), ("Absent", "Absent", 80), ("PayableDays", "Payable Days", 100),
            ("OT_Hrs", "OT Hrs", 80)]
EARN_NUMS = [("BASICAmt", "Basic", 100), ("DAAmt", "DA", 90), ("HOLAmt", "Holiday Amt", 90), ("PFAdj", "PF Adj.", 90),
             ("PFGROSS", "PF Gross", 100), ("HRA", "HRA", 90), ("NPFAdj", "NPF Adj.", 90), ("OT_Amt", "OT Amt", 90),
             ("GROSS_EARN", "Gross Earn", 110)]
DED_NUMS = [("PF_E", "PF", 90), ("PF_12", "PF 12", 80), ("ESI", "ESI", 80), ("PTAX", "P.Tax", 80), ("TDSAmt", "TDS", 80),
            ("Loan_PF", "PF Loan", 90), ("Advance", "Advance", 90), ("HRD", "HRD", 80), ("FRent", "F.Rent", 80),
            ("Chanda", "Chanda", 80), ("Fooding", "Fooding", 80), ("TOTAL_DED", "Total Ded.", 100)]
NET_NUMS = [("SH_PAY", "SH Pay", 90), ("EXCESS", "Excess", 90), ("ROFF", "R.Off", 80), ("NETPAY", "Net Pay", 110)]
EMPR_NUMS = [("FPF_833", "Pension 8.33%", 110), ("FPF_167", "PF Comp. 1.67%", 110), ("ESIC", "ESI Comp.", 100)]


def _salary(db, b, t, sub_group: str) -> list[dict]:
    return rows(db, f"""
        SELECT s.*, (SELECT DeptName FROM ODPTMAST d WHERE d.DeptCode = s.DeptCode LIMIT 1) DeptName,
               (SELECT OCPName FROM ODPT o WHERE o.OCPCode = s.OcpCode LIMIT 1) OCPName
        FROM (SELECT * FROM PaySalary WHERE {SC} AND PType = 'SALARY' AND EDate = :d AND {SUB}) s
        ORDER BY s.PCode, s.Grade, s.EGroup, s.SubGroup, s.ECode""", _month_args(b, t, sub_group))


def salary_sheet(db, b, f, t, extra):
    """StaffSalarySheet_WIL: the month's processed staff salary."""
    nums = [*DAY_NUMS, *EARN_NUMS, *DED_NUMS, *NET_NUMS, *EMPR_NUMS]
    cols = [*EMP_COLS, _col("OCPName", "Occupation", width=160), _num("ASSIGNBASIC", "Basic Rate", 100), *_nums(nums)]
    return cols, _by_group(_salary(db, b, t, extra), [x[0] for x in nums if x[0] != "MonthDays"])


def salary_slip(db, b, f, t, extra):
    """StaffSalarySlip_WIL: one line per slip; the page's "Export to PDF" prints the slips."""
    det = _salary(db, b, t, extra)
    emp = {r["ECode"]: r for r in rows(db, "SELECT ECode, Designation, DoJ, PFNo, UAN, ESINo FROM PayOEMP WHERE Grade = 'STAFF'")}
    for i, d in enumerate(det, 1):
        e = emp.get(d["ECode"], {})
        d.update(sl=i, month=d["EDate"].strftime("%B - %Y"), DoJ=_dmy(e.get("DoJ")), words=amount_in_words(d["NETPAY"]),
                 **{k: e.get(k) or "" for k in ("Designation", "PFNo", "UAN", "ESINo")})
    cols = [_num("sl", "SLNo", 70), _col("month", "Month", width=140), *EMP_COLS[2:],
            _col("SubGroup", "Sub Group", width=100), _col("Designation", "Designation", width=160),
            _col("DoJ", "DOJ"), _col("PFNo", "PF No"), _col("UAN", "UAN", width=120), _col("ESINo", "ESI No", width=120),
            _num("ASSIGNBASIC", "Basic Rate", 100),
            *_nums([*DAY_NUMS, *EARN_NUMS, *DED_NUMS, *NET_NUMS, ("Cumm_PF", "Cum. PF", 110)]),
            _col("words", "Amount in words", width=320), _col("BankName", "Bank", width=150),
            _col("AccNo", "A/c No", width=140), _col("IFSC", "IFSC", width=120)]
    return cols, det


ABS_NUMS = [(f, h, w) for f, h, w in [*DAY_NUMS, *EARN_NUMS, *DED_NUMS, ("ROFF", "R.Off", 80),
                                      ("NETPAY", "Net Pay", 110)] if f not in ("MonthDays", "Fooding")]
#   field, legacy expression per PaySalary row, heading, width
ABS_STAT = [("PFMember", "PF_E > 0", "PF Members", 95), ("PF_Gross", "IF(PF_E > 0, PFGROSS, 0)", "PF Gross (Members)", 110),
            ("PFCont", "IF(PF_E > 0, PF_E, 0)", "PF Cont.", 100), ("PNMember", "FPF_833 > 0", "Pension Members", 95),
            ("PNGross", "IF(FPF_833 > 0, GROSS_PEN, 0)", "Pension Gross", 110),
            ("PNCont", "IF(FPF_833 > 0, FPF_833, 0)", "Pension 8.33%", 100),
            ("COCCont", "IF(PF_E > 0, FPF_167, 0)", "PF Comp. 1.67%", 100), ("ESIMember", "ESI > 0", "ESI Members", 95),
            ("ESIGross", "IF(ESI > 0, GROSS_ESI, 0)", "ESI Gross", 110), ("ESICont", "ESI", "ESI Emp.", 90),
            ("ESICCont", "ESIC", "ESI Comp.", 90)]


def monthly_abstract(db, b, f, t, extra):
    """Salary_ABS_SubGroup_WIL: the month's salary totals per pay type and sub group, with PF / pension / ESI
    members, gross and contributions."""
    sums = ", ".join([f"SUM(`{x[0]}`) `{x[0]}`" for x in ABS_NUMS] + [f"SUM({x[1]}) `{x[0]}`" for x in ABS_STAT])
    det = rows(db, f"""
        SELECT PName, PType, SubGroup, COUNT(*) emps, {sums}
        FROM PaySalary WHERE {SC} AND EDate = :d AND {SUB}
        GROUP BY PCode, PName, PType, SubGroup
        ORDER BY PCode, PName, PType <> 'SALARY', SubGroup <> 'STAFF', SubGroup""", _month_args(b, t, extra))
    nums = [("emps", "Employees", 90), *ABS_NUMS, *[(x[0], x[2], x[3]) for x in ABS_STAT]]
    cols = [_col("grp", "Pay Type", width=170), _col("SubGroup", "Sub Group", width=120), *_nums(nums)]
    return cols, _layout(det, [lambda d: f"{d['PType']} {d['PName']}"], [x[0] for x in nums], "grp", "SubGroup")


def pf_esi_payable(db, b, f, t, extra):
    """StaffPF_ESI_Payable_MonthWise_WIL: PF and ESI of the staff salary per sub group and month."""
    nums = [("PFEmployee", "PF Employee Cont. [ 10.00% ]", 150), ("Pension", "PF Employer Cont. [ 8.33% ]", 150),
            ("COC", "PF Employer Cont. [ 1.67% ]", 150), ("ESI_Amt", "ESI Employee Cont. [ 0.75% ]", 150),
            ("ESIC_Amt", "ESI Employer Cont. [ 3.25% ]", 150)]
    det = rows(db, f"""
        SELECT SubGroup, DATE_FORMAT(EDate, '%M - %Y') MN, SUM(PF_E) PFEmployee, SUM(FPF_833) Pension,
               SUM(FPF_167) COC, SUM(ESI) ESI_Amt, SUM(ESIC) ESIC_Amt
        FROM PaySalary WHERE {SC} AND PType = 'SALARY' AND EDate BETWEEN :f AND :t AND {SUB}
        GROUP BY SubGroup, YEAR(EDate), MONTH(EDate), DATE_FORMAT(EDate, '%M - %Y')
        ORDER BY SubGroup, YEAR(EDate), MONTH(EDate)""", scope_args(b, f=f, t=t, sg=extra))
    cols = [_col("grp", "Sub Group", width=140), _col("MN", "Month/Year", width=160), *_nums(nums)]
    return cols, _layout(det, [lambda d: d["SubGroup"]], [x[0] for x in nums], "grp", "MN")


def staff_new_loan_checklist(db, b, f, t, extra):
    """StaffNewLoanChecklist_WIL (proc RPT_NewLoanCheckList, grade 'STAFF')."""
    return new_loan_checklist(db, b, f, t, extra, grade="STAFF")


def _bonus(db, b, f, t, where: str = "") -> list[dict]:
    """Processed staff bonus of the years ending From..To (the table carries no company)."""
    scope_args(b)  # refuses a branch that is not Winsome's
    return rows(db, f"""
        SELECT Bonus_Year, DeptCode, DeptName, ECode, EName, TotalDays, TotalPFG, TotalBnsG, PayableBNSAmt
        FROM PayBonusProcessed_STAFF WHERE Grade = 'STAFF' AND EDate BETWEEN :f AND :t {where}
        ORDER BY DeptCode, ECode, EDate""", {"f": f, "t": t})


def bonus_register(db, b, f, t, extra):
    """StaffBonusRegister_WIL (proc RPT_BonusRegister_Staff)."""
    det = _bonus(db, b, f, t)
    n: dict[str, int] = {}
    for d in det:
        n[d["DeptCode"]] = d["sl"] = n.get(d["DeptCode"], 0) + 1
    nums = [("TotalDays", "Total Days Worked", 120), ("TotalPFG", "Total PF Gross", 130),
            ("TotalBnsG", "Amount On Bonus Paid", 140), ("PayableBNSAmt", "Amt Bonus Payable", 130)]
    cols = [_col("grp", "DEPT", width=220), _col("Bonus_Year", "Year", width=90), _num("sl", "SLNo", 70),
            _col("ECode", "ECode", width=100), _col("EName", "Employee Name", width=240), *_nums(nums),
            _col("sign", "Signature", width=160)]
    return cols, _layout(det, [lambda d: f"{d['DeptCode']} {d['DeptName']}"], [x[0] for x in nums], "grp", "ECode")


def bonus_slip(db, b, f, t, extra):
    """StaffBonusSlip_WIL (proc RPT_BonusSlip_Staff): one line per slip (legacy prints two side by side)."""
    det = _bonus(db, b, f, t, "AND PayableBNSAmt > 0")
    for i, d in enumerate(det, 1):
        d["sl"] = i
    cols = [_num("sl", "SLNo", 70), _col("Bonus_Year", "Year", width=90), _col("DeptName", "Dept", width=200),
            _col("ECode", "ECode", width=100), _col("EName", "Name", width=240), _num("TotalDays", "Total Days", 100),
            _num("TotalBnsG", "Bonus Gross", 120), _num("PayableBNSAmt", "Total Amount", 120)]
    return cols, det


# group/key = the menu path after hrms/winsomereports/ (dbqueries/migrations/winsome_staff_reports_menu.sql)
REPORTS: dict[str, dict[str, dict]] = {
    "staffCheckList": {
        "attendanceChecklist": spec("Staff Attendance Checklist", attendance_checklist, "single", "month", SUB_GROUPS),
        "salarySheet": spec("Staff Salary Sheet", salary_sheet, "single", "month", SUB_GROUPS),
        "salarySlip": spec("Staff Salary Slip", salary_slip, "single", "month", SUB_GROUPS),
        "newLoanChecklist": spec("Staff New Loan Checklist", staff_new_loan_checklist, "range", "month", SUB_GROUPS),
    },
    "staffAbstractReport": {
        "monthlyAbstract": spec("Staff Monthly Abstract", monthly_abstract, "single", "month", SUB_GROUPS),
        "pfEsiPayableMonthWise": spec("Staff PF & ESI Payable [ Month Wise ]", pf_esi_payable, "range", "thisYear",
                                      SUB_GROUPS),
    },
    "staffBonus": {
        "bonusRegister": spec("Staff Bonus Register", bonus_register, "range", "lastYear"),
        "bonusSlip": spec("Staff Bonus Slip", bonus_slip, "range", "lastYear"),
    },
}
