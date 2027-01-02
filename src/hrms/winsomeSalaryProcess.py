"""
Winsome Salary — port of the legacy Smart-Eye Winsome (WIL / Factory) "Process - F/N Wages" screen with SType
"Staff Salary" (FrmWagesProcess_FYN): EXEC SP_SalaryProcessing 'WIL','Factory','01',PCode,From,To,LWF,SubGroup.

    SP_SalaryProcessing_Factory  PayMAtten (Staff Attendance) x latest PayOSAL (Salary Rate Setup) -> PaySalary
    SP_SalaryProcessing_Cumm     year-to-date PF, PF loan balance

Kept as legacy: one salary month and sub group at a time, its rows are replaced; processing a month locks every
earlier salary month (so its Staff Attendance can't be changed either), and a locked month can't be processed.

The L.W.Fund amount is not asked for: SP_SalaryProcessing takes it but never uses it. "Lock Period" on the legacy
screen does nothing for Staff Salary. Not ported: P.Tax (commented out in the SP), HEAD OFFICE (never processed in
legacy) and the SP_GenInterest_LastEMI insert, which needs a PF loan deduction in the month; the SPs stopped making
those after 31/03/2025 (its DELETE is kept).
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.staffSalaryProcess import _fill_not_null
from src.hrms.wagesSalaryProcess import _json_rows
from src.hrms.winsomePf import _loan_balance, fin_year
from src.hrms.winsomeStaff import LATEST_RATE, _run, _user
from src.hrms.winsomeWagesProcess import MIN_FROM_DATE, _scope

router = APIRouter()

SC = "CompCode = :c AND Location = :l"
# the rows of one run
PS = "s.CompCode = :c AND s.Location = :l AND s.PCode = :p AND s.EDate = :t AND s.SubGroup = :sg AND s.PType = 'SALARY'"
OT_RATE = 25  # 1200 / 48 per hour, fixed in the SP
PF_BASE = "BASICAmt + s.DAAmt + s.HOLAmt + s.PFAdj"
PF_SETTLED = "SELECT ECode FROM PayPFFinalOSettlement WHERE DocStatus = 'OPEN'"


def _period(db: Session, comp: str, loc: str, pcode) -> dict:
    row = db.execute(text(f"""SELECT Code, Name, FromDate, ToDate, Locked FROM PaySalaryPeriod
        WHERE {SC} AND Code = :p AND Code LIKE 'S%'"""), {"c": comp, "l": loc, "p": str(pcode or "")}).first()
    if not row:
        raise HTTPException(status_code=400, detail="Select a salary (S) period")
    return {"code": row.Code, "name": row.Name or "", "from_date": row.FromDate, "to_date": row.ToDate,
            "locked": row.Locked == "Y"}


def run_winsome_salary(db: Session, branch_id, pcode: str, sub_group: str, user: str = "",
                       check_lock: bool = True) -> dict:
    """SP_SalaryProcessing for one salary month and sub group. Caller commits (or rolls back: the parity test passes
    check_lock=False to re-run locked legacy months)."""
    comp, loc = _scope(branch_id)
    p = _period(db, comp, loc, pcode)
    f, t = p["from_date"], p["to_date"]
    if f < MIN_FROM_DATE:
        raise HTTPException(status_code=400, detail="Winsome salary process supports periods from 01/04/2025 onwards")
    if check_lock and p["locked"]:
        raise HTTPException(status_code=409, detail=f"Salary month {p['name']} is locked, it cannot be processed.")
    k = {"c": comp, "l": loc, "p": p["code"], "pn": p["name"], "f": f, "t": t, "sg": sub_group, "days": t.day,
         "fy": fin_year(t)[1], "ot": OT_RATE, "usr": user[:50]}

    # legacy reads the attendance by month end, not by period code
    if not db.execute(text(f"""SELECT 1 FROM PayMAtten WHERE {SC} AND EDate = :t AND SubGroup = :sg
                               AND PayableDay > 0 LIMIT 1"""), k).first():
        raise HTTPException(status_code=400, detail=f"No Staff Attendance with payable days found for {sub_group or 'the sub group'}"
                                                    f" in {p['name']}. Nothing was processed.")

    def ex(sql: str) -> None:
        db.execute(text(sql), k)

    def upd(sets: str, cond: str = "", join: str = "") -> None:
        ex(f"UPDATE PaySalary s {join} SET {sets} WHERE {PS} {cond}")

    ex("""DELETE FROM PayOLoan WHERE FrmName = 'FrmLoanEntry_WIL' AND LoanDate BETWEEN :f AND :t AND LoanType = 'PFINT'
          AND Remarks LIKE 'INTEREST GENERATED VIA WAGES/SALARY PROCESSING%' AND Grade = 'STAFF'""")
    ex("UPDATE PaySalaryPeriod SET Locked = 'Y' WHERE Code LIKE 'S%' AND Location = :l AND FromDate < :f")

    # ---------- SP_SalaryProcessing_Factory ----------
    ex(f"DELETE s FROM PaySalary s WHERE {PS}")
    cols = _fill_not_null(db, "PaySalary", {
        "CompCode": "a.CompCode", "Location": "a.Location", "PCode": "a.PCode", "PName": ":pn", "SDate": ":f",
        "EDate": "a.EDate", "PType": "'SALARY'", "DocLineID": "a.LineID", "OrgECode": "e.OrgECode", "ECode": "a.ECode",
        "EName": "e.EName", "Grade": "a.Grade", "EGroup": "a.EGroup", "SubGroup": "a.SubGroup", "DeptCode": "a.DeptCode",
        "OcpCode": "a.OcpCode", "Shift": "'A'", "MonthDays": "a.TotalDay", "Present": "a.PresentDay", "DO": "a.RestDay",
        "PL": "a.PLDay", "CL": "a.CLDay", "SL": "a.SLDay", "Absent": "a.AbsentDay", "PFAdjDays": "a.AdjDay",
        "PayableDays": "a.PayableDay", "Holiday": "a.Holiday", "OT_Hrs": "a.OT_Hrs", "PFAdj": "a.PFAdj",
        "NPFAdj": "a.NPFAdj", "Chanda": "a.Chanda", "TDSAmt": "a.TDSAmt", "Advance": "a.Advance", "SH_PAY": "a.SH_PAY",
        "EXCESS": "a.EXCESS", "BankName": "e.BankName", "Branch": "e.Branch", "IFSC": "e.IFSC", "AccNo": "e.AccNo",
        "BenificiaryName": "e.EName", "PCName": "'WEB'", "UserName": ":usr",
    })
    ex(f"""INSERT INTO PaySalary ({", ".join(f"`{c}`" for c in cols)}) SELECT {", ".join(cols.values())}
           FROM PayMAtten a JOIN PayOEMP e ON e.ECode = a.ECode
           WHERE a.CompCode = :c AND a.Location = :l AND a.EDate = :t AND a.SubGroup = :sg AND a.PayableDay > 0""")

    # Earnings. The day rate is cut to 13 decimals before it is multiplied, as SQL Server does; otherwise an exact
    # half paisa rounds the other way. Employees without a rate keep zeros.
    ex("DROP TEMPORARY TABLE IF EXISTS _sal_rate")
    ex(f"CREATE TEMPORARY TABLE _sal_rate (KEY (ECode)) AS SELECT r.* FROM {LATEST_RATE} r")
    rate = "JOIN _sal_rate r ON r.ECode = s.ECode"
    upd("""s.ASSIGNBASIC = r.BasicAmt, s.OT_Amt = :ot * s.OT_Hrs,
           s.BASICAmt = TRUNCATE(CAST(r.BasicAmt AS DECIMAL(40, 13)) / :days, 13) * s.PayableDays""", join=rate)
    upd(f"s.PFGROSS = s.{PF_BASE}, s.HRAGROSS = s.{PF_BASE}")
    upd("s.HRA = IF(r.HRAPer > 0, s.HRAGROSS * r.HRAPer / 100, 0)", join=rate)
    upd(f"""s.GROSS_EARN = s.{PF_BASE} + s.HRA + s.NPFAdj + s.OT_Amt, s.GROSS_ESI = s.{PF_BASE},
            s.GROSS_PTAX = s.{PF_BASE}, s.GROSS_PEN = s.{PF_BASE}""")

    # Deductions: PF 10% up to 1500, of which pension 8.33% up to 1250; ESI below 21000
    upd("""s.PF_E = IF(r.PF = 'Y', LEAST(ROUND(s.PFGROSS * 10 / 100, 0), 1500), 0),
           s.FPF_833 = IF(r.PFC = 'Y', ROUND(s.PFGROSS * 8.33 / 100, 0), 0),
           s.PF_12 = IF(r.PF12 = 'Y', ROUND(s.PFGROSS * 10 / 100, 0), 0),
           s.ESI = IF(s.GROSS_ESI < 21000 AND r.ESI = 'Y', CEILING(s.GROSS_ESI * 0.75 / 100), 0),
           s.ESIC = IF(s.GROSS_ESI < 21000 AND r.ESI = 'Y', CEILING(s.GROSS_ESI * 3.25 / 100), 0),
           s.HRD = r.HRD, s.FRent = r.FRent""", join=rate)
    upd("s.FPF_833 = LEAST(s.FPF_833, 1250)", "AND s.PF_E > 0")
    upd("s.FPF_167 = s.PF_E - s.FPF_833", "AND s.PF_E > 0")
    upd("""s.TOTAL_DED = s.PF_E + s.ESI + s.PTAX + s.PF_12 + s.Loan_PF + s.Advance + s.TDSAmt
                       + s.HRD + s.FRent + s.Chanda""")
    upd("s.NETSALARY = s.GROSS_EARN - s.TOTAL_DED + s.SH_PAY + s.EXCESS")
    upd("s.NETPAY = ROUND(s.NETSALARY, 0), s.ROFF = s.NETSALARY - ROUND(s.NETSALARY, 0)")

    # ---------- SP_SalaryProcessing_Cumm ----------
    upd("s.Cumm_PF = q.pf, s.Cumm_FPC = q.pen, s.Cumm_PFC = q.comp, s.Cumm_PF12 = q.vpf", join="""JOIN (
          SELECT ECode, SUM(pf) pf, SUM(pen) pen, SUM(comp) comp, SUM(vpf) vpf FROM (
            SELECT d.ECode, d.OP_PF_EMP pf, d.OP_Pension pen, d.OP_PF_Comp comp, d.OP_VPF_EMP vpf FROM PayPFTranDTL d
              JOIN (SELECT P, PType, ECode, MAX(ToDate) m FROM PayPFTranDTL WHERE P = 1 AND ToDate BETWEEN :fy AND :t
                    GROUP BY P, PType, ECode) x ON x.P = d.P AND x.ECode = d.ECode AND x.m = d.ToDate
            UNION ALL
            SELECT ECode, PF_E, FPF_833, FPF_167, PF_12 FROM PaySalary WHERE EDate BETWEEN :fy AND :t AND PType = 'SALARY'
            UNION ALL
            SELECT ECode, -EmployeeCont, 0, -EmployerCont, 0 FROM PayOLoan
              WHERE LoanDate BETWEEN :fy AND :t AND DocStatus = 'OPEN' AND LoanType = 'NRLOAN') u
          GROUP BY ECode) q ON q.ECode = s.ECode""")
    # PF settled: nothing left
    upd("s.Cumm_PF = 0, s.Cumm_FPC = 0, s.Cumm_PFC = 0, s.Cumm_PF12 = 0", f"AND s.ECode IN ({PF_SETTLED})")

    # PF loan balance after this month; a loan whose EMI starts this month or later shows its full amount
    upd("s.Bal_LoanPF = o.LoanAmt", "AND o.DocStatus = 'OPEN' AND o.LoanType = 'PFLOAN' AND o.EMIDate >= :f",
        "JOIN PayOLoan o ON o.ECode = s.ECode")
    for (ecode,) in db.execute(text(f"""
            SELECT DISTINCT s.ECode FROM PaySalary s JOIN PayOEMP e ON e.ECode = s.ECode AND e.Grade = 'STAFF'
              JOIN PayOLoan o ON o.ECode = s.ECode AND o.DocStatus = 'OPEN' AND o.LoanType IN ('PFLOAN', 'PFINT')
            WHERE {PS} AND s.ECode NOT IN ({PF_SETTLED})"""), k).fetchall():
        bal = _loan_balance(db, ecode, date.fromordinal(t.toordinal() + 1))
        if bal > 0:
            db.execute(text(f"UPDATE PaySalary s SET s.Bal_LoanPF = :b WHERE {PS} AND s.ECode = :e"),
                       {**k, "b": bal, "e": ecode})
    upd("s.ProcessDate = NOW()")

    r = db.execute(text(f"""SELECT COUNT(*) n, IFNULL(SUM(s.GROSS_EARN), 0) gross, IFNULL(SUM(s.TOTAL_DED), 0) ded,
        IFNULL(SUM(s.NETPAY), 0) net, IFNULL(SUM(s.ASSIGNBASIC = 0), 0) no_rate FROM PaySalary s WHERE {PS}"""), k).first()
    return {"period": p["code"], "period_name": p["name"], "sub_group": sub_group, "employees": int(r.n),
            "gross": float(r.gross), "total_deduction": float(r.ded), "net_pay": float(r.net), "no_rate": int(r.no_rate)}


@router.get("/winsome_salary_setup")
def winsome_salary_setup(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Salary (S) periods, newest first, with the employees to pay (`attendance`) and already processed
    (`processed`) per sub group; and the sub groups that have Staff Attendance."""
    comp, loc = _scope(request.query_params.get("branch_id"))
    a = {"c": comp, "l": loc, "min": MIN_FROM_DATE}
    periods = _json_rows(db.execute(text(f"""
        SELECT Code AS code, Name AS name, FromDate AS from_date, ToDate AS to_date, Locked = 'Y' AS locked
        FROM PaySalaryPeriod WHERE {SC} AND Code LIKE 'S%' AND FromDate >= :min ORDER BY FromDate DESC"""), a))

    def counts(table: str, cond: str) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for d, sg, n in db.execute(text(f"""SELECT EDate, SubGroup, COUNT(*) FROM {table}
                WHERE {SC} AND EDate >= :min AND {cond} GROUP BY EDate, SubGroup"""), a):
            out.setdefault(d.isoformat(), {})[sg] = int(n)
        return out

    attendance, processed = counts("PayMAtten", "PayableDay > 0"), counts("PaySalary", "PType = 'SALARY'")
    for p in periods:
        p["locked"] = bool(p["locked"])
        p["attendance"] = attendance.get(p["to_date"], {})
        p["processed"] = processed.get(p["to_date"], {})
    groups = sorted({sg for m in attendance.values() for sg in m})
    return {"data": {"periods": periods, "sub_groups": groups}}


@router.post("/winsome_salary_run")
def winsome_salary_run(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Body: {branch_id, pcode, sub_group}."""
    body = parse_json_body(request)
    sub_group = str(body.get("sub_group") or "").strip()
    if not sub_group:
        raise HTTPException(status_code=400, detail="Please Select SubGroup.")
    data = _run(db, lambda: run_winsome_salary(db, body.get("branch_id"), str(body.get("pcode") or ""), sub_group,
                                               _user(token_data)))
    return {"message": "Staff Salary Processed ..", "data": data}


@router.get("/winsome_salary_result")
def winsome_salary_result(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Processed rows of one salary month and sub group (a few dozen at most, so no paging)."""
    comp, loc = _scope(request.query_params.get("branch_id"))
    p = _period(db, comp, loc, request.query_params.get("pcode"))
    rows = db.execute(text(f"""
        SELECT s.ECode AS ecode, s.EName AS ename, s.DeptCode AS dept_code, s.PayableDays AS payable_days,
               s.OT_Hrs AS ot_hrs, s.ASSIGNBASIC AS basic_rate, s.BASICAmt AS basic, s.PFAdj AS pf_adj, s.HRA AS hra,
               s.NPFAdj AS npf_adj, s.OT_Amt AS ot_amt, s.GROSS_EARN AS gross, s.PF_E AS pf, s.PF_12 AS pf12, s.ESI AS esi,
               s.TDSAmt AS tds, s.Advance AS advance, s.HRD AS hrd, s.FRent AS frent, s.Chanda AS chanda,
               s.TOTAL_DED AS total_deduction, s.SH_PAY AS sh_pay, s.EXCESS AS excess, s.ROFF AS roff, s.NETPAY AS net_pay,
               s.Cumm_PF AS cumm_pf, s.Bal_LoanPF AS loan_balance
        FROM PaySalary s WHERE {PS} ORDER BY s.EGroup, s.DeptCode, s.ECode"""),
        {"c": comp, "l": loc, "p": p["code"], "t": p["to_date"],
         "sg": (request.query_params.get("sub_group") or "").strip()})
    return {"data": _json_rows(rows)}
