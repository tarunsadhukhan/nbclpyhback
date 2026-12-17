"""
Provident Fund > Provident Fund Reports / Non-Refundable Loan — ports of the legacy "Smart Eye Provident Fund" reports
(report master ORPPF, files Reports/SmartEyePF/*.rpt, form FrmSEyePFReport). PF Slip and PF Card of that tree are the
ones in pf.py. Printed layouts could not be read from the .rpt files, so headings and totals are ours.

  settlement registers        the legacy Crystal commands on PayPFFinalOSettlement
  PF Trans Register Details   proc RPT_PayPFTranDTL_SelectivePeriod
  PF PaySlip Monthly / Yearly procs RPT_PF_Slip_Monthly / RPT_PF_Slip_Yearly
  NR Loan Register            proc RPT_NRLoan_Register

Different from legacy, on purpose:
  - Yearly closing balance = opening + contribution + interest + NR loan (the ledger holds NR loans negative) + round
    off, as the ledger's own CLOSING rows. The proc subtracts the negative amount, so it adds the withdrawal.
  - Monthly: the proc puts the NR VPF amount into the VPF interest column; here it is the VPF interest.
ponytail: the procs' '02-NO INTEREST' section is left out; no ledger row carries its mark (OldECode 'No Interest').
"""
import math

from src.hrms.winsomePf import fin_year
from src.hrms.winsomereports._common import _col, _dmy, _layout, _num, rows, scope_args, spec
from src.hrms.winsomereports.pf import ECODE_EXTRA

SC = "CompCode = :c AND Location = :l"
EMP = "(:e = '' OR ECode = :e)"
# settled on or before the To date: no PF slip any more
NOT_SETTLED = """NOT EXISTS (SELECT 1 FROM PayPFFinalOSettlement s WHERE s.ECode = t.ECode AND s.DocDate <= :t
                             AND s.DocStatus = 'OPEN')"""


def _nums(pairs) -> list[dict]:
    return [_num(f, h, w) for f, h, w in pairs]


def _day(d) -> str:
    return _dmy(d) if d and d.year > 1900 else ""


# ─── Settlement registers ──────────────────────────────────────────────────

SETT_NUMS = [("EmpPFGrossTotal", "PF Emp.", 110), ("VPFGrossTotal", "VPF", 90), ("CompPFGrossTotal", "PF Comp.", 110),
             ("PFBalance", "PF Balance", 110), ("EmpPFIntTotal", "Int. Emp.", 100), ("EmpVPFIntTotal", "Int. VPF", 90),
             ("CompPFIntTotal", "Int. Comp.", 100), ("OtherEarn", "Other Earn", 100), ("GrossTotal", "Gross Total", 110),
             ("PFLoanCapBal", "PF Loan", 100), ("PFLoanIntBal", "PF Loan Int.", 100), ("UnRealLoan", "Unreal. Loan", 100),
             ("OtherDed", "Other Ded.", 100), ("TotalDed", "Total Ded.", 100), ("NetPayable", "Net Payable", 110),
             ("Roff", "R.Off", 80), ("NetPay", "Net Pay", 110)]
PAID, UNPAID = "AND IFSCCode <> '' AND AuthCode <> ''", "AND IFSCCode = '' AND AuthCode = ''"


def _settlements(where: str, payment: bool):
    def build(db, b, f, t, extra):
        det = rows(db, f"""SELECT * FROM PayPFFinalOSettlement
            WHERE {SC} AND DocDate BETWEEN :f AND :t AND {EMP} {where}
            ORDER BY DocDate, Series, DocNum""", scope_args(b, f=f, t=t, e=extra))
        for i, d in enumerate(det, 1):
            paid = bool(d["IFSCCode"] and d["AuthCode"])
            d.update(sl=i, no=f"{d['Series']}/{d['DocNum']}", date=_day(d["DocDate"]), doj=_day(d["DoJ"]), dol=_day(d["DoL"]),
                     status="PAID" if paid else "UNPAID", cheque_dt=_day(d["ChequeDate"]) if paid else "")
        cols = [_num("sl", "SLNo", 70), _col("no", "Settlement No", width=130), _col("date", "Date"),
                _col("PFNo", "PF No", width=100), _col("ECode", "ECode", width=90), _col("EName", "EName", width=220),
                _col("doj", "DOJ"), _col("dol", "DOL"), *_nums(SETT_NUMS)]
        if payment:
            cols += [_col("status", "Status", width=90), _col("ChequeNo", "Cheque No"), _col("cheque_dt", "Cheque Date"),
                     _col("IFSCCode", "IFSC", width=130), _col("AuthName", "Authorised By", width=180)]
        cols.append(_col("Remarks2", "Remarks", width=260))
        total = {"EName": "Grand Total", **{x[0]: round(sum(d[x[0]] for d in det), 2) for x in SETT_NUMS}}
        return cols, det + [total] if det else det
    return build


# ─── Ledger reports ────────────────────────────────────────────────────────

def _employee(d: dict) -> str:
    return f"PF No. {d['PFNo'] or ''}   {d['ECode']} {d['EName'] or ''}"


TRAN_SUMS = [("PF_EMP", "PF_EMP", "PF Emp.", 100), ("PF_Comp", "PF_Comp", "PF Comp.", 100), ("Pension", "Pension", "Pension", 100),
             ("VPF_EMP", "VPF_EMP", "VPF", 90), ("NR_PF_EMP", "-NR_PF_EMP", "NR PF Emp.", 100),
             ("NR_PF_Comp", "-NR_PF_Comp", "NR PF Comp.", 100), ("NR_VPF_EMP", "-NR_VPF_EMP", "NR VPF", 90),
             ("NEW_PF_LOAN", "NEW_PF_LOAN", "New PF Loan", 100), ("REPAY_PF_LOAN", "REPAY_PF_LOAN", "Loan Repaid", 100),
             ("REPAYM_PF_LOAN", "REPAYM_PF_LOAN", "Loan Repaid Cash", 110)]
MOVED = ("PF_EMP", "PF_Comp", "Pension", "VPF_EMP", "NR_PF_EMP", "NR_PF_Comp", "NR_VPF_EMP", "OP_PF_LOAN", "NEW_PF_LOAN",
         "REPAY_PF_LOAN", "REPAYM_PF_LOAN")


def trans_register(db, b, f, t, extra):
    """PFTranRegisterDetails_WIL: contribution, NR loan and PF loan per employee and month, for everyone with any
    movement in the period."""
    det = rows(db, f"""
        SELECT Grade, PFNo, ECode, EName, YEAR(ToDate) y, MONTH(ToDate) m, MAX(SubGroup) SubGroup,
               DATE_FORMAT(MAX(ToDate), '%b-%Y') MName, {', '.join(f'SUM({x[1]}) `{x[0]}`' for x in TRAN_SUMS)}
        FROM PayPFTranDTL WHERE ToDate BETWEEN :f AND :t AND ECode IN (
            SELECT ECode FROM PayPFTranDTL WHERE {SC} AND ToDate BETWEEN :f AND :t AND {EMP}
              AND ({' OR '.join(f'{c} <> 0' for c in MOVED)}))
        GROUP BY Grade, EGroup, EmpType, PFNo, ECode, EName, YEAR(ToDate), MONTH(ToDate)
        ORDER BY Grade, PFNo, ECode, y, m""", scope_args(b, f=f, t=t, e=extra))
    cols = [_col("grp", "Employee", width=280), _col("Grade", "Grade", width=130), _col("SubGroup", "Sub Group", width=120),
            _col("MName", "Month", width=100), *_nums((x[0], x[2], x[3]) for x in TRAN_SUMS)]
    return cols, _layout(det, [_employee], [x[0] for x in TRAN_SUMS], "grp", "MName")


MONTHLY = [("OP_PF_EMP", "Op. PF Emp.", 110), ("OP_PF_Comp", "Op. PF Comp.", 110), ("OP_VPF_EMP", "Op. VPF", 90),
           ("PF_EMP", "PF Emp.", 100), ("PF_Comp", "PF Comp.", 100), ("VPF_EMP", "VPF", 90),
           ("NR_PF_EMP", "NR PF Emp.", 100), ("NR_PF_Comp", "NR PF Comp.", 100), ("NR_VPF_EMP", "NR VPF", 90),
           ("INT_PF_EMP", "Int. PF Emp.", 100), ("INT_PF_Comp", "Int. PF Comp.", 100), ("INT_VPF_EMP", "Int. VPF", 90),
           ("loan", "PF Loan", 100), ("loan_int", "PF Loan Int.", 100), ("OP_Pension", "Op. Pension", 100),
           ("Pension", "Pension", 100)]


def slip_monthly(db, b, f, t, extra):
    """PF_PaySlip_Monthly_WIL: the ledger per employee and month, opening balance on the first line."""
    sums = {x[0]: f"SUM(t.{x[0]})" for x in MONTHLY if not x[0].startswith("loan")}
    sums["loan"] = "SUM(OP_PF_LOAN + NEW_PF_LOAN - REPAY_PF_LOAN - ADJ_PF_LOAN)"
    sums["loan_int"] = "SUM(OP_PF_INT + NEW_PF_INT - REPAY_PF_INT - ADJ_PF_INT)"
    k = scope_args(b, f=f, t=t, e=extra)
    det = rows(db, f"""
        SELECT t.ECode, e.EName, e.UAN, e.PFNo, e.DeptName, t.ToDate, DATE_FORMAT(t.ToDate, '%b-%Y') MName,
               {', '.join(f'{v} `{c}`' for c, v in sums.items())}
        FROM PayPFTranDTL t JOIN PayOEMP e ON e.ECode = t.ECode
        WHERE t.CompCode = :c AND t.Location = :l AND t.FromDate >= :f AND t.ToDate <= :t
          AND (:e = '' OR t.ECode = :e) AND {NOT_SETTLED}
        GROUP BY t.ECode, e.EName, e.UAN, e.PFNo, e.DeptName, t.ToDate
        ORDER BY t.ECode, t.ToDate""", k)
    opening = {r["ECode"]: r for r in rows(db, f"""
        SELECT ECode, SUM(OP_PF_EMP) OP_PF_EMP, SUM(OP_PF_Comp) OP_PF_Comp, SUM(OP_VPF_EMP) OP_VPF_EMP FROM PayPFTranDTL
        WHERE {SC} AND P = 1 AND PType = 'PF OPENING' AND ToDate BETWEEN :f AND :t AND {EMP} GROUP BY ECode""", k)}
    seen = set()
    for d in det:
        op = {} if d["ECode"] in seen else opening.get(d["ECode"], {})
        seen.add(d["ECode"])
        d.update({c: op.get(c, 0.0) for c in ("OP_PF_EMP", "OP_PF_Comp", "OP_VPF_EMP")})
    cols = [_col("grp", "Employee", width=420), _col("MName", "Month", width=100), *_nums(MONTHLY)]
    return cols, _layout(det, [_slip_head], [x[0] for x in MONTHLY], "grp", "MName", grand=False)


def _slip_head(d: dict) -> str:
    return f"{_employee(d)}   UAN {d['UAN'] or ''}   {d['DeptName'] or ''}"


YEAR_LINES = [  # label, ledger rows, (employees, employers, optional, pension) columns
    ("OPENING BALANCE", "P = 1 AND PType = 'PF OPENING'", ("OP_PF_EMP", "OP_PF_Comp", "OP_VPF_EMP", "OP_Pension")),
    ("CONTRIBUTION DURING THE YEAR", "(P = 2 AND PType = 'WAGES') OR (P = 3 AND PType = 'SALARY')",
     ("PF_EMP", "PF_Comp", "VPF_EMP", "Pension")),
    ("INTEREST", "P = 5 AND PType = 'INTEREST'", ("INT_PF_EMP", "INT_PF_Comp", "INT_VPF_EMP", "0")),
    ("TRANSFER", "P = 5 AND PType = 'TRANSFER'", ("0", "0", "0", "0")),
    ("NR.LOAN TAKEN DURING THE YR.", "P = 13 AND PType = 'NRLOAN'", ("NR_PF_EMP", "NR_PF_Comp", "NR_VPF_EMP", "0")),
]


def _round_off(v: float) -> float:
    """What takes `v` to whole rupees (halves away from zero, as SQL Server ROUND)."""
    v = round(v, 2)
    return round(math.copysign(math.floor(abs(v) + 0.5), v) - v, 2)


def slip_yearly(db, b, f, t, extra):
    """PF_PaySlip_Yearly_WIL: opening, contribution, interest, NR loan, round off and closing per employee."""
    sums = ", ".join(f"SUM(IF({w}, {c}, 0)) v{i}{j}" for i, (_, w, cs) in enumerate(YEAR_LINES) for j, c in enumerate(cs))
    used = " OR ".join(f"({w})" for _, w, _ in YEAR_LINES)
    k = scope_args(b, f=f, t=t, e=extra)
    emps = rows(db, f"""
        SELECT t.*, e.EName, e.UAN, e.PFNo, e.DeptName FROM (
            SELECT ECode, {sums} FROM PayPFTranDTL
            WHERE {SC} AND ToDate BETWEEN :f AND :t AND {EMP} AND ({used}) GROUP BY ECode) t
        JOIN PayOEMP e ON e.ECode = t.ECode
        WHERE {NOT_SETTLED} ORDER BY t.ECode""", k)
    loans = {r["ECode"]: r for r in rows(db, f"""
        SELECT ECode, FLOOR(MAX(CL_PF_LOAN)) loan, FLOOR(MAX(CL_PF_INT)) loan_int FROM PayPFTranDTL
        WHERE {SC} AND PType = 'PFLOAN-CL' AND ToDate = :t AND {EMP} GROUP BY ECode""", k)}
    fields = ("emp", "comp", "opt", "pension")
    out = []
    for e in emps:
        lines = [{"lbl": label, **{c: e[f"v{i}{j}"] for j, c in enumerate(fields)}}
                 for i, (label, _, _) in enumerate(YEAR_LINES)]
        for ln in lines:
            ln["total"] = ln["emp"] + ln["comp"] + ln["opt"]
        lines.append({"lbl": "ROUND OFF", "opt": 0.0, **{c: _round_off(sum(ln[c] for ln in lines))
                                                         for c in ("emp", "comp", "total", "pension")}})
        ln = loans.get(e["ECode"], {})
        out.append({"grp": _slip_head(e)})
        out += lines
        out.append({"grp": "Total", "lbl": "CLOSING BALANCE", "loan": ln.get("loan") or 0.0, "loan_int": ln.get("loan_int") or 0.0,
                    **{c: round(sum(x[c] for x in lines), 2) for c in (*fields, "total")}})
    cols = [_col("grp", "Employee", width=420), _col("lbl", "Particulars", width=260),
            *_nums([("emp", "Employees", 110), ("comp", "Employers", 110), ("opt", "Optional", 100), ("total", "Total", 110),
                    ("loan", "Loan Bal.", 100), ("loan_int", "Loan Int.", 100), ("pension", "Pen. Amt.", 100)])]
    return cols, out


# ─── NR loan register ──────────────────────────────────────────────────────

def nr_loan_register(db, b, f, t, extra):
    """NRLoan_Register (proc RPT_NRLoan_Register): NR loans of the period with the PF balance as on the From date
    (opening of the To date's financial year + contributions - NR loans up to the From date)."""
    _, fs, fe = fin_year(t)
    k = scope_args(b, f=f, t=t, fs=fs, fe=fe)
    loans = f"{SC} AND DocStatus = 'OPEN' AND LoanType = 'NRLOAN'"
    det = rows(db, f"""SELECT *, IF(Grade = 'STAFF', SubGroup, EGroup) cat FROM PayOLoan
        WHERE {loans} AND LoanDate BETWEEN :f AND :t AND ECode <> '' ORDER BY LoanDate, DocEntry""", k)
    bal = {r["ECode"]: r for r in rows(db, f"""
        SELECT ECode, SUM(emp) pf_emp, SUM(comp) pf_comp, SUM(pen) pen, SUM(vpf) vpf FROM (
          SELECT ECode, OP_PF_EMP emp, OP_PF_Comp comp, OP_Pension pen, OP_VPF_EMP vpf FROM PayPFTranDTL
            WHERE {SC} AND P = 1 AND PType = 'PF OPENING' AND ToDate BETWEEN :fs AND :fe
          UNION ALL SELECT ECode, PFEmployee, CoC, Pension, 0 FROM PayWages WHERE {SC} AND EDate BETWEEN :fs AND :f
          UNION ALL SELECT ECode, PF_E, FPF_167, FPF_833, 0 FROM PaySalary WHERE {SC} AND EDate BETWEEN :fs AND :f
          UNION ALL SELECT ECode, -EmployeeCont, -EmployerCont, 0, 0 FROM PayOLoan WHERE {loans} AND LoanDate BETWEEN :fs AND :f
        ) x WHERE ECode IN (SELECT ECode FROM PayOLoan WHERE {loans} AND LoanDate BETWEEN :f AND :t)
        GROUP BY ECode""", k)}
    for i, d in enumerate(det, 1):
        p = bal.get(d["ECode"], {})
        d.update(sl=i, date=_day(d["LoanDate"]), cheque_dt=_day(d["ChequeDt"]),
                 **{c: p.get(c) or 0.0 for c in ("pf_emp", "pf_comp", "pen", "vpf")})
    loan_nums = [("EmployeeCont", "NR Loan Emp.", 110), ("EmployerCont", "NR Loan Comp.", 110), ("LoanSanction", "Loan Sanction", 110)]
    cols = [_num("sl", "SLNo", 70), _col("date", "Loan Date"), _col("ECode", "ECode", width=90), _col("EName", "EName", width=220),
            _col("DeptName", "Department", width=150), _col("cat", "Category", width=140),
            *_nums([("pf_emp", "PF Emp. on From Date", 130), ("pf_comp", "PF Comp. on From Date", 130),
                    ("pen", "Pension on From Date", 130), ("vpf", "VPF", 90), *loan_nums]),
            _col("BankName", "Bank", width=150), _col("IFSCCode", "IFSC", width=130), _col("BankAccNo", "A/c No", width=150),
            _col("ChequeNo", "Cheque No"), _col("cheque_dt", "Cheque Date"), _col("Remarks", "Remarks", width=300)]
    total = {"EName": "Grand Total", **{x[0]: sum(d[x[0]] for d in det) for x in loan_nums}}
    return cols, det + [total] if det else det


def _register(title, where="", payment=True):
    return spec(title, _settlements(where, payment), span="thisYear", extra=ECODE_EXTRA, max_days=7400)


# group/key = the menu path after hrms/winsomereports/ (dbqueries/migrations/winsome_pf_reports_menu.sql)
REPORTS: dict[str, dict[str, dict]] = {
    "providentFundReports": {
        "pfSettlementRegister": _register("PF Settlement Register"),
        "pfFinalPaidRegister": _register("PF Final Paid Register", PAID),
        "pfFinalUnpaidRegister": _register("PF Final Unpaid Register", UNPAID, payment=False),
        "pfTransRegisterDetails": spec("PF Trans Register Details", trans_register, span="thisYear", extra=ECODE_EXTRA),
        "pfPaySlipMonthly": spec("PF PaySlip Monthly", slip_monthly, span="thisYear", extra=ECODE_EXTRA),
        "pfPaySlipYearly": spec("PF PaySlip Yearly", slip_yearly, span="lastYear", extra=ECODE_EXTRA),
    },
    "nonRefundableLoan": {
        "nrLoanRegister": spec("NR Loan Register", nr_loan_register, span="lastYear"),
    },
}
