"""
PROVIDENT FUND menu of Winsome — ports of three legacy Smart-Eye Winsome forms onto the mirrored tables:
  PF Settlement            FrmPFSettlement_WIL          PayPFFinalOSettlement + PayPFFinalSettlement1 (one document each)
  PF Settlement - Payment  FrmPFSettlement_WIL_Payment  cheque, bank and authoriser on a settlement, DRAFT -> APPROVED
  PF Data Posting          FrmPFTranInsert_WIL          wages, salary, loans and settlements into the ledger PayPFTranDTL

PF balance = opening of the financial year + contributions of that year (wages and salary) - NR loans; interest is
typed in. Every total is worked out here. One open settlement per PF No.

Different from legacy, on purpose:
  - a paid (APPROVED) settlement is view only; legacy let Settlement overwrite it and blank its cheque details.
  - the opening balance is read from the settlement's own financial year, not from any later one.
  - Settlement posting always replaces the whole financial year, because that is how the ledger holds it (rows dated
    1 April - 31 March since 30/11/2026). Posting one month next to those rows would count settlements twice.
  - a year can't be posted once the opening of the next one exists, nor wages / salary of a month without pay slips.
    Legacy had fixed end dates in its procedures instead; those for loans still stopped at 31/03/2026.
Left out: Opening (the legacy button calls a procedure that doesn't exist) and the two interest options (they do
nothing on the legacy form), and the Crystal print.
"""

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy.sql import text

from src.authorization.utils import get_current_user_with_refresh
from src.common.utils import parse_json_body
from src.config.db import get_tenant_db
from src.hrms.winsomeAttendanceProcess import _date
from src.hrms.winsomeStaff import _paging, _plain, _run, _user
from src.hrms.winsomeWagesProcess import _scope

router = APIRouter()

FORM = "FrmPFSettlement_WIL"
# legacy keeps these two pick lists in TBLF5
BANKS = {"IDIB000R643": "INDIAN BANK (RJM)", "CNRB0000989": "CANARA BANK (MUKTAPUR)"}
AUTHORISERS = ("742102", "096033", "095907")
MAX_AMT = Decimal("99999999.99")
NO_DATE = "1900-01-01"
DOC = "CompCode = :c AND Location = :l AND FrmName = 'FrmPFSettlement_WIL' AND DocStatus = 'OPEN'"
# the master row that counts for each PF No (legacy GetEmpDetails)
PF_EMP = """(SELECT e.* FROM PayOEMP e JOIN (SELECT PFNo, MAX(UDate) u FROM PayOEMP
      WHERE Grade IN ('MILL-WORKMEN', 'STAFF') AND PFNo NOT IN ('', 'N/A') GROUP BY PFNo) m
    ON m.PFNo = e.PFNo AND m.u = e.UDate)"""


def _keys(src) -> dict:
    scope = _scope(src.get("branch_id"))
    return {"c": scope[0], "l": scope[1]}


def _amt(body: dict, field: str, label: str) -> Decimal:
    try:
        v = Decimal(str(body.get(field) or 0)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    except InvalidOperation:
        raise HTTPException(status_code=400, detail=f"{label} must be a number")
    if not v.is_finite() or not 0 <= v <= MAX_AMT:
        raise HTTPException(status_code=400, detail=f"{label} must be between 0 and {MAX_AMT}")
    return v


def _txt(body: dict, field: str, label: str, size: int) -> str:
    v = str(body.get(field) or "").strip()
    if len(v) > size:
        raise HTTPException(status_code=400, detail=f"{label} can't be longer than {size} characters")
    return v


def _int(v, name: str) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{name} is required")


def fin_year(d: date) -> tuple[str, date, date]:
    """('2026-27', 1 April, 31 March) of the financial year a date falls in."""
    y = d.year - (d.month < 4)
    return f"{y}-{(y + 1) % 100:02d}", date(y, 4, 1), date(y + 1, 3, 31)


# ---------- PF Settlement ----------

# GetLoanEMI(:d, :e).BalLoan, PF loan part only. With a loan taken this financial year only that loan and what was
# deducted since it count, otherwise all loans, interest, repayments and deductions do.
LOAN_BALANCE = """
SELECT IFNULL(SUM(amt), 0) FROM (
  SELECT LoanAmt amt FROM PayOLoan WHERE :new = 0 AND ECode = :e AND DocStatus = 'OPEN' AND EMIDate <= :d
    AND LoanType = 'PFLOAN'
  UNION ALL SELECT InterestAmt FROM PayOLoan WHERE :new = 0 AND ECode = :e AND DocStatus = 'OPEN' AND EMIDate <= :d
    AND LoanType = 'PFINT'
  UNION ALL SELECT -(RepayCapital + RepayInterest) FROM PayLoanAdjust WHERE :new = 0 AND ECode = :e AND ToDate <= :d
    AND LoanType IN ('PFLOAN', 'PFINT')
  UNION ALL SELECT LoanAmt FROM PayOLoan WHERE :new = 1 AND ECode = :e AND DocStatus = 'OPEN' AND EMIDate <= :d
    AND LoanType = 'PFLOAN' AND LoanDate = :last
  UNION ALL SELECT -PFLoanCap FROM PayWages WHERE ECode = :e AND EDate > '2022-03-31' AND EDate < :d
    AND (:new = 0 OR EDate >= :last)
  UNION ALL SELECT -Loan_PF FROM PaySalary WHERE ECode = :e AND EDate > '2022-03-31' AND EDate < :d
    AND (:new = 0 OR EDate >= :last)
) x"""


def _loan_balance(db: Session, ecode: str, d: date) -> Decimal:
    last = db.execute(text("""SELECT MAX(LoanDate) last,
            IFNULL(MAX(LoanDate >= :fy AND LoanDate <= :d), 0) is_new
        FROM PayOLoan WHERE ECode = :e AND DocStatus = 'OPEN' AND LoanType = 'PFLOAN'"""),
        {"e": ecode, "d": d, "fy": fin_year(d)[1]}).first()
    return Decimal(str(db.execute(text(LOAN_BALANCE), {
        "e": ecode, "d": d, "new": int(last.is_new), "last": last.last}).scalar()))


def _calc(db: Session, emp, d: date) -> dict:
    """PF lines and loan balance of an employee for a settlement on `d`, and the standard remarks."""
    fy, f, t = fin_year(d)
    k = {"e": emp.ECode, "f": f, "t": t}
    if not db.execute(text("SELECT 1 FROM PayPFTranDTL WHERE P = 1 AND PType = 'PF OPENING' AND ToDate BETWEEN :f AND :t "
                           "LIMIT 1"), k).first():
        raise HTTPException(status_code=400, detail=f"PF opening balances of {fy} are not posted, settlement is not possible")
    rows = db.execute(text("""
        SELECT P, SUM(emp) emp, SUM(comp) comp, SUM(vpf) vpf FROM (
          SELECT 1 P, OP_PF_EMP emp, OP_PF_Comp comp, OP_VPF_EMP vpf FROM PayPFTranDTL o
            JOIN (SELECT MAX(ToDate) d FROM PayPFTranDTL WHERE ECode = :e AND P = 1 AND PType = 'PF OPENING'
                  AND ToDate BETWEEN :f AND :t) m ON m.d = o.ToDate
            WHERE o.ECode = :e AND o.P = 1 AND o.PType = 'PF OPENING'
          UNION ALL SELECT 2, PFEmployee, CoC, 0 FROM PayWages WHERE ECode = :e AND EDate BETWEEN :f AND :t
          UNION ALL SELECT 2, PF_E, FPF_167, PF_12 FROM PaySalary
            WHERE ECode = :e AND PType = 'SALARY' AND EDate BETWEEN :f AND :t
          UNION ALL SELECT 3, -EmployeeCont, -EmployerCont, 0 FROM PayOLoan
            WHERE ECode = :e AND LoanType = 'NRLOAN' AND LoanDate BETWEEN :f AND :t
        ) x GROUP BY P"""), k).fetchall()
    got = {r.P: (Decimal(str(r.emp)), Decimal(str(r.comp)), Decimal(str(r.vpf))) for r in rows}
    zero = (Decimal(0),) * 3
    lines = [("OPENING", *got.get(1, zero)), ("CONTRIBUTION", *got.get(2, zero))]
    if 3 in got:
        lines.append(("NRLOAN", *got[3]))
    loan = _loan_balance(db, emp.ECode, d).quantize(Decimal("0.01"), ROUND_HALF_UP)
    bal, day = sum(sum(x[1:]) for x in lines), f"{d:%d/%m/%Y}"
    remarks = (f"PAID TO {emp.EName} [ {emp.ECode} ]  PFNO - {emp.PFNo}\nTOWARDS FULL AND FINAL SETTLEMENT AS ON {day}\n"
               f"AGAINST ACTIVE DATED {day}\nAFTER ADJUSTING THE OUTSTANDING REFUNDABLE LOAN\n"
               f"AGAINST PF BALANCE OF RS {bal:.2f}\n\nPRINCIPAL OUTSTANDING ADJUSTED RS. {loan:.2f}\n"
               "INTEREST ADJUSTED RS. 0.00")
    return {"lines": lines, "loan": loan, "remarks": remarks}


def _totals(lines, loan, unreal, a: dict) -> dict:
    """Totals of the document, as legacy CalNetAmt."""
    t = {"EmpPFGrossTotal": sum(x[1] for x in lines), "CompPFGrossTotal": sum(x[2] for x in lines),
         "VPFGrossTotal": sum(x[3] for x in lines), "EmpPFIntTotal": a["emp_int"], "EmpVPFIntTotal": a["vpf_int"],
         "CompPFIntTotal": a["comp_int"], "OtherEarn": a["other_earn"], "PFLoanCapBal": loan,
         "PFLoanIntBal": a["loan_int"], "UnRealLoan": unreal, "OtherDed": a["other_ded"]}
    t["PFBalance"] = t["EmpPFGrossTotal"] + t["VPFGrossTotal"] + t["CompPFGrossTotal"]
    t["GrossTotal"] = t["PFBalance"] + t["EmpPFIntTotal"] + t["EmpVPFIntTotal"] + t["CompPFIntTotal"] + t["OtherEarn"]
    t["TotalDed"] = loan + t["PFLoanIntBal"] + unreal + t["OtherDed"]
    t["NetPayable"] = t["GrossTotal"] - t["TotalDed"]
    t["NetPay"] = t["NetPayable"].quantize(Decimal(1), ROUND_HALF_UP)
    t["Roff"] = t["NetPay"] - t["NetPayable"]
    return t


def _employee(db: Session, ecode: str):
    emp = db.execute(text(f"SELECT * FROM {PF_EMP} p WHERE ECode = :e"), {"e": ecode}).first()
    if not emp:
        raise HTTPException(status_code=400, detail=f"{ecode or 'Employee'} has no PF number in the employee master")
    return emp


def _check_not_settled(db: Session, k: dict, pfno: str, doc: int):
    r = db.execute(text(f"SELECT Series, DocNum, EName FROM PayPFFinalOSettlement WHERE {DOC} AND PFNo = :pf "
                        "AND DocEntry <> :doc LIMIT 1"), {**k, "pf": pfno, "doc": doc}).first()
    if r:
        raise HTTPException(status_code=409, detail=f"PF No {pfno} - {r.EName} is already settled ({r.Series}/{r.DocNum})")


def _doc(db: Session, k: dict, doc: int):
    r = db.execute(text(f"SELECT * FROM PayPFFinalOSettlement WHERE {DOC} AND DocEntry = :doc"), {**k, "doc": doc}).first()
    if not r:
        raise HTTPException(status_code=404, detail="PF settlement not found")
    return r


def _line_dicts(lines) -> list[dict]:
    return [{"particulars": x[0], "emp": float(x[1]), "comp": float(x[2]), "vpf": float(x[3])} for x in lines]


@router.get("/settle_setup")
def settle_setup(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Banks and authorisers for the payment, and up to which date wages and salary are processed here."""
    _keys(request.query_params)
    try:
        auth = db.execute(text("SELECT ECode, EName FROM PayOEMP WHERE Active = 'Y' AND Grade = 'STAFF' "
                               "AND ECode IN :codes ORDER BY EName"), {"codes": AUTHORISERS}).fetchall()
        return {"data": {
            "banks": [{"value": i, "label": f"{n} - {i}"} for i, n in BANKS.items()],
            "authorisers": [{"value": r.ECode, "label": f"{r.ECode} - {r.EName}"} for r in auth],
            "wages_upto": db.execute(text("SELECT MAX(EDate) FROM PayWages")).scalar(),
            "salary_upto": db.execute(text("SELECT MAX(EDate) FROM PaySalary")).scalar()}}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/settle_employees")
def settle_employees(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Up to 50 employees with a PF number that have no settlement yet, by code, name or PF No (`search`)."""
    k = _keys(request.query_params)
    s = (request.query_params.get("search") or "").strip()
    try:
        rows = db.execute(text(f"""SELECT p.ECode, p.EName, p.PFNo, p.Grade FROM {PF_EMP} p
            WHERE (p.ECode LIKE :q OR p.EName LIKE :q OR p.PFNo LIKE :q) AND NOT EXISTS (
                SELECT 1 FROM PayPFFinalOSettlement s WHERE s.PFNo = p.PFNo AND s.CompCode = :c AND s.Location = :l
                  AND s.FrmName = 'FrmPFSettlement_WIL' AND s.DocStatus = 'OPEN')
            ORDER BY p.ECode LIMIT 50"""), {**k, "q": f"%{s}%"})
        return {"data": [{"value": r.ECode, "label": f"{r.ECode} - {r.EName} (PF No {r.PFNo})"} for r in rows]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/settle_list")
def settle_list(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Settlements, newest first. `status`: DRAFT (to be paid) or APPROVED (paid); default both."""
    q = request.query_params
    p = _paging(q)
    a = {**p, **_keys(q), "st": q.get("status") or None}
    where = f"""{DOC} AND (:st IS NULL OR DocMode = :st) AND (:q IS NULL OR PFNo LIKE :q OR ECode LIKE :q OR EName LIKE :q
        OR CONCAT(Series, '/', DocNum) LIKE :q OR ChequeNo LIKE :q OR DATE_FORMAT(DocDate, '%d-%m-%Y') LIKE :q)"""
    try:
        total = db.execute(text(f"SELECT COUNT(*) FROM PayPFFinalOSettlement WHERE {where}"), a).scalar()
        rows = db.execute(text(f"""SELECT DocEntry AS id, CONCAT(Series, '/', DocNum) AS sett_no, DocDate AS sett_date,
                PFNo AS pf_no, ECode AS ecode, EName AS ename, GrossTotal AS gross, TotalDed AS ded, NetPay AS net,
                DocMode AS status, ChequeNo AS cheque_no
            FROM PayPFFinalOSettlement WHERE {where} ORDER BY DocDate DESC, DocEntry DESC LIMIT :lim OFFSET :off"""), a)
        return {"data": [{**_plain(r), "id": int(r.id)} for r in rows], "total": int(total or 0),
                "page": p["page"], "limit": p["lim"]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/settle_doc")
def settle_doc(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """One settlement as saved. Drafts are editable, paid ones are not."""
    q = request.query_params
    k, doc = _keys(q), _int(q.get("doc_entry"), "doc_entry")
    try:
        r = _doc(db, k, doc)
        lines = db.execute(text("SELECT Particulars, EmpCont, CompCont, VPF FROM PayPFFinalSettlement1 "
                                "WHERE DocEntry = :doc ORDER BY LineID"), {"doc": doc}).fetchall()
        return {"data": {
            "doc_entry": doc, "sett_no": f"{r.Series}/{r.DocNum}", "sett_date": r.DocDate, "status": r.DocMode,
            "editable": r.DocMode == "DRAFT", "ecode": r.ECode, "ename": r.EName, "pf_no": r.PFNo,
            "lines": _line_dicts(lines), "loan": float(r.PFLoanCapBal), "unreal_loan": float(r.UnRealLoan),
            "emp_int": float(r.EmpPFIntTotal), "vpf_int": float(r.EmpVPFIntTotal), "comp_int": float(r.CompPFIntTotal),
            "other_earn": float(r.OtherEarn), "loan_int": float(r.PFLoanIntBal), "other_ded": float(r.OtherDed),
            "gross": float(r.GrossTotal), "ded": float(r.TotalDed), "net_pay": float(r.NetPay),
            "remarks": r.Remarks, "remarks2": r.Remarks2,
            "cheque_no": r.ChequeNo, "cheque_date": r.ChequeDate, "ifsc": r.IFSCCode, "bank": r.BankAccNo,
            "auth_code": r.AuthCode, "auth_name": r.AuthName}}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/settle_calc")
def settle_calc(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """PF balance lines, loan balance and remarks for `ecode` on `sett_date` (`doc_entry` when recalculating a draft)."""
    q = request.query_params
    k, d = _keys(q), _date(q.get("sett_date"), "Settlement Date")
    try:
        emp = _employee(db, str(q.get("ecode") or "").strip())
        _check_not_settled(db, k, emp.PFNo, int(q.get("doc_entry") or 0))
        c = _calc(db, emp, d)
        return {"data": {"ecode": emp.ECode, "ename": emp.EName, "pf_no": emp.PFNo, "lines": _line_dicts(c["lines"]),
                         "loan": float(c["loan"]), "remarks": c["remarks"]}}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/settle_save")
def settle_save(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Create a settlement, or change a draft (`doc_entry`). Body: {branch_id, doc_entry, ecode, sett_date, recalc,
    emp_int, vpf_int, comp_int, other_earn, loan_int, other_ded, remarks, remarks2, net_pay}. A draft keeps its PF lines
    unless `recalc` is set or its date changes. `net_pay` is what the user saw; another result is refused."""
    body = parse_json_body(request)
    k, d = _keys(body), _date(body.get("sett_date"), "Settlement Date")
    doc = int(body.get("doc_entry") or 0)
    a = {f: _amt(body, f, label) for f, label in {
        "emp_int": "Employee PF Interest", "vpf_int": "VPF Interest", "comp_int": "Company PF Interest",
        "other_earn": "Other Earning", "loan_int": "PF Loan Interest Balance", "other_ded": "Other Deduction"}.items()}
    remarks, remarks2 = _txt(body, "remarks", "Remarks", 1000), _txt(body, "remarks2", "Remarks 2", 1000)
    if d > date.today():
        raise HTTPException(status_code=400, detail="Settlement Date can't be in the future")

    def write():
        # first statement: locks the table's rows, so two users can't get one number or settle one PF No twice
        last = db.execute(text("SELECT IFNULL(MAX(DocEntry), 0) FROM PayPFFinalOSettlement FOR UPDATE")).scalar()
        series, unreal, lines = fin_year(d)[0], Decimal(0), None
        if doc:
            old = _doc(db, k, doc)
            if old.DocMode != "DRAFT":
                raise HTTPException(status_code=409, detail="This settlement is already paid, modification is not allowed")
            if old.Series != series:
                raise HTTPException(status_code=400, detail=f"Settlement Date must stay in the financial year {old.Series}")
            ecode, pfno, unreal, loan = old.ECode, old.PFNo, old.UnRealLoan, old.PFLoanCapBal
            if not body.get("recalc") and d == old.DocDate:
                lines = [tuple(r) for r in db.execute(text("SELECT Particulars, EmpCont, CompCont, VPF "
                         "FROM PayPFFinalSettlement1 WHERE DocEntry = :doc ORDER BY LineID"), {"doc": doc})]
        else:
            ecode = str(body.get("ecode") or "").strip()
            pfno = _employee(db, ecode).PFNo
        if not doc or lines is None:
            _check_not_settled(db, k, pfno, doc)
            c = _calc(db, _employee(db, ecode), d)
            lines, loan = c["lines"], c["loan"]
        t = _totals(lines, loan, unreal, a)
        if t["NetPay"] <= 0:
            raise HTTPException(status_code=400, detail="Net Payable can't be less or equal to 0 [ ZERO ].")
        if _amt(body, "net_pay", "Net Pay") != t["NetPay"]:
            raise HTTPException(status_code=409, detail=f"The PF figures have changed: Net Pay is now {t['NetPay']:.2f}. "
                                                        "Press Recalculate, check and save again.")
        v = {**k, **t, "doc": doc or int(last) + 1, "d": d, "r1": remarks, "r2": remarks2, "user": _user(token_data)}
        if doc:
            db.execute(text(f"""UPDATE PayPFFinalOSettlement SET DocDate = :d, {', '.join(f'{f} = :{f}' for f in t)},
                Remarks = :r1, Remarks2 = :r2, UpdatedDate = NOW(), UserID = :user WHERE {DOC} AND DocEntry = :doc"""), v)
            db.execute(text("DELETE FROM PayPFFinalSettlement1 WHERE DocEntry = :doc"), v)
            num = old.DocNum
        else:
            num = f"{int(db.execute(text('SELECT IFNULL(MAX(CAST(DocNum AS UNSIGNED)), 0) FROM PayPFFinalOSettlement '
                                         'WHERE Series = :s'), {'s': series}).scalar()) + 1:05d}"
            db.execute(text(f"""INSERT INTO PayPFFinalOSettlement (CompCode, Location, FrmName, DocEntry, Series, DocNum,
                    DocDate, DocMode, DocStatus, PFNo, OrgECode, ECode, EName, DoJ, DoL, ESINo, TENo, TEDate, DAttachDate,
                    {', '.join(t)}, PFIntRate, ChequeNo, ChequeDate, IFSCCode, BankAccNo, AuthCode, AuthName, AuthOcpCode,
                    AuthOcpName, Remarks, Remarks2, UserID, CreatedDate, UpdatedDate, PCName)
                SELECT :c, :l, '{FORM}', :doc, :s, :num, :d, 'DRAFT', 'OPEN', PFNo, OrgECode, ECode, EName,
                    IFNULL(DoJ, '{NO_DATE}'), IFNULL(LeavingDate, '{NO_DATE}'), ESINo, '', '{NO_DATE}', '{NO_DATE}',
                    {', '.join(':' + f for f in t)}, 0, '', CURDATE(), '', '', '', '', '', '', :r1, :r2, :user, NOW(),
                    '{NO_DATE}', 'VOWERP' FROM {PF_EMP} p WHERE ECode = :e LIMIT 1"""),
                {**v, "s": series, "num": num, "e": ecode})
        db.execute(text("""INSERT INTO PayPFFinalSettlement1 (CompCode, Location, DocEntry, LineID, Particulars, EmpCont,
            CompCont, VPF) VALUES (:c, :l, :doc, :no, :p, :emp, :comp, :vpf)"""),
            [{**k, "doc": v["doc"], "no": i, "p": x[0], "emp": x[1], "comp": x[2], "vpf": x[3]} for i, x in enumerate(lines, 1)])
        db.execute(text("UPDATE PayOEMP SET PFSettlementDate = :d WHERE PFNo = :pf"), {"d": d, "pf": pfno})
        return {"message": f"Settlement {series}/{num} saved", "data": {"doc_entry": v["doc"], "net_pay": float(t["NetPay"])}}

    return _run(db, write)


@router.post("/settle_pay")
def settle_pay(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Record the payment of a draft settlement, which approves it.
    Body: {branch_id, doc_entry, cheque_no, cheque_date, ifsc, auth_code, remarks, remarks2}."""
    body = parse_json_body(request)
    k, doc = _keys(body), _int(body.get("doc_entry"), "doc_entry")
    v = {**k, "doc": doc, "no": _txt(body, "cheque_no", "Cheque No.", 20), "i": str(body.get("ifsc") or ""),
         "a": str(body.get("auth_code") or ""), "r1": _txt(body, "remarks", "Remarks", 1000),
         "r2": _txt(body, "remarks2", "Remarks 2", 1000)}
    if not v["no"]:
        raise HTTPException(status_code=400, detail="Cheque No. can't be blank")
    v["cd"] = _date(body.get("cheque_date"), "Cheque Date")
    if v["i"] not in BANKS:
        raise HTTPException(status_code=400, detail="Bank Details can't be blank")
    if v["a"] not in AUTHORISERS:
        raise HTTPException(status_code=400, detail="Authorised By can't be blank")

    def write():
        n = db.execute(text(f"""UPDATE PayPFFinalOSettlement s JOIN PayOEMP e ON e.ECode = :a AND e.Active = 'Y'
            SET s.DocMode = 'APPROVED', s.ChequeNo = :no, s.ChequeDate = :cd, s.IFSCCode = :i, s.BankAccNo = :bank,
                s.AuthCode = e.ECode, s.AuthName = e.EName, s.AuthOcpCode = e.OcpCode, s.AuthOcpName = e.Designation,
                s.Remarks = :r1, s.Remarks2 = :r2, s.UpdatedDate = NOW()
            WHERE s.CompCode = :c AND s.Location = :l AND s.FrmName = '{FORM}' AND s.DocStatus = 'OPEN'
              AND s.DocMode = 'DRAFT' AND s.DocEntry = :doc"""), {**v, "bank": BANKS[v["i"]]}).rowcount
        if not n:
            r = _doc(db, k, doc)
            raise HTTPException(status_code=409, detail="This settlement is already paid" if r.DocMode != "DRAFT"
                                else "The authorising person is not an active employee")
        return {"message": "Payment saved"}

    return _run(db, write)


# ---------- PF Data Posting ----------

LEDGER_TEXT = ("CompCode", "Location", "Grade", "EGroup", "SubGroup", "EmpType", "TokenNo", "OldECode", "OrgECode", "ECode",
               "EName", "UANNo", "PFNo", "PensionNo")
LEDGER_NUMS = (
    "OP_PF_EMP", "OP_VPF_EMP", "OP_PF_Comp", "OP_Pension", "Wages_Gross", "PF_Gross", "DLI_Gross", "Pension_Gross",
    "NCP_Days", "PF_EMP", "VPF_EMP", "PF_Comp", "Pension", "NR_PF_EMP", "NR_VPF_EMP", "NR_PF_Comp", "INT_PF_EMP",
    "INT_VPF_EMP", "INT_PF_Comp", "INT_Rate", "Cumm_PF_EMP", "Cumm_VPF_EMP", "Cumm_PF_Comp", "Cumm_Pension", "FF_PF_EMP",
    "FF_VPF_EMP", "FF_PF_Comp", "FF_Pension", "OP_PF_LOAN", "NEW_PF_LOAN", "REPAY_PF_LOAN", "REPAYM_PF_LOAN", "ADJ_PF_LOAN",
    "CL_PF_LOAN", "OP_PF_INT", "NEW_PF_INT", "REPAY_PF_INT", "REPAYM_PF_INT", "ADJ_PF_INT", "CL_PF_INT")
EMP_COLS = {"CompCode": "e.CompCode", "Location": "e.Location", "Grade": "e.Grade", "EGroup": "e.EGroup",
            "EmpType": "IF(e.Grade = 'STAFF', 'STAFF', 'WORKER')", "OrgECode": "e.ECode", "ECode": "e.ECode",
            "EName": "e.EName", "UANNo": "e.UAN", "PFNo": "e.PFNo", "PensionNo": "e.PensionNo"}
WORKER = {"CompCode": "'WIL'", "Location": "'FACTORY'", "Grade": "'MILL-WORKMEN'", "EGroup": "''"}
# age at the start of the month, two digits as legacy: no birth date (1900) makes 26, so the pension is kept
AGE = "MOD(TIMESTAMPDIFF(YEAR, e.DOB, :f), 100)"
CAP = "LEAST(ROUND({0}, 0), 15000)"  # PF wage ceiling
# months of the deductions and manual repayments of PF loans, per employee
REPAID = """LEFT JOIN (SELECT ECode, SUM({col}) amt FROM {tab} WHERE EDate BETWEEN :f AND :t GROUP BY ECode) rp ON rp.ECode = e.ECode
    LEFT JOIN (SELECT ECode, SUM(RepayCapital) cap, SUM(RepayInterest) intr FROM PayLoanAdjust WHERE ToDate BETWEEN :f AND :t
               GROUP BY ECode) ra ON ra.ECode = e.ECode"""
REPAID_COLS = {"REPAY_PF_LOAN": "IFNULL(rp.amt, 0)", "REPAYM_PF_LOAN": "IFNULL(ra.cap, 0)", "REPAYM_PF_INT": "IFNULL(ra.intr, 0)"}
TYPES = {"WAGES": 2, "SALARY": 3, "NRLOAN": 13, "PFLOAN": 14, "SETTLEMENT": 9}


def _insert(db: Session, ptype: str, k: dict, cols: dict, source: str) -> int:
    """INSERT INTO PayPFTranDTL: `cols` over the employee columns; the rest is 0, '' or 1900-01-01."""
    m = {"P": str(TYPES[ptype]), "PType": f"'{ptype}'", **{c: "''" for c in LEDGER_TEXT}, **{c: "0" for c in LEDGER_NUMS},
         **EMP_COLS, "FYear": ":fy", "WYear": ":y", "WMonth": ":m", "FromDate": ":f", "ToDate": ":t",
         "INT_Date": f"'{NO_DATE}'", "CreateDate": "NOW()", "UserID": ":user", "PCName": "'VOWERP'", **cols}
    return db.execute(text(f"INSERT INTO PayPFTranDTL ({', '.join(m)}) SELECT {', '.join(m.values())} {source}"), k).rowcount


def _post_wages(db: Session, k: dict) -> int:
    """Mill workers: the month's wages slips with PF (and their OT gross), then a zero row for everyone else in the ledger."""
    gone = "DELETE FROM PayPFTranDTL WHERE P = 2 AND PType = 'WAGES' AND ToDate BETWEEN :f AND :t"
    db.execute(text(gone), k)
    has_uan = "e.UAN NOT IN ('', 'N/A')"
    rep = REPAID.format(col="PFLoanCap", tab="PayWages")
    _insert(db, "WAGES", k, {
        **WORKER, "OldECode": "e.OldECode", "Wages_Gross": "w.gross", "PF_Gross": "ROUND(w.pfg, 0)",
        "DLI_Gross": f"IF({has_uan}, {CAP.format('w.pfg')}, 0)",
        "Pension_Gross": f"IF({has_uan} AND {AGE} < 58, {CAP.format('w.pfg')}, 0)",
        "PF_EMP": "w.pfe", "PF_Comp": "w.coc", "Pension": "w.pen", **REPAID_COLS}, f"""
        FROM PayOEMP e JOIN (SELECT ECode, SUM(Wages_Gross) gross, SUM(IF(PaySlipType = 'WAGES', PF_Gross, 0)) pfg,
                SUM(PFEmployee) pfe, SUM(CoC) coc, SUM(Pension) pen
            FROM PayWages WHERE EDate BETWEEN :f AND :t AND ((PaySlipType = 'WAGES' AND PFEmployee > 0) OR PaySlipType = 'OT')
            GROUP BY ECode) w ON w.ECode = e.ECode {rep}
        WHERE e.Grade = 'MILL-WORKMEN'""")
    _insert(db, "WAGES", k, {**WORKER, "NCP_Days": "DAY(:t)", **REPAID_COLS}, f"""
        FROM PayOEMP e
        JOIN (SELECT ECode, MAX(P = 2 AND PType = 'WAGES' AND ToDate BETWEEN :f AND :t) done FROM PayPFTranDTL
              WHERE ToDate <= :t GROUP BY ECode) x ON x.ECode = e.ECode AND x.done = 0 {rep}
        WHERE e.Grade = 'MILL-WORKMEN' AND e.DoJ <= :t""")
    db.execute(text(gone + " AND ECode LIKE 'OS%'"), k)  # outsiders have no PF
    return _count(db, "WAGES", k)


def _post_salary(db: Session, k: dict) -> int:
    """Staff of all locations: the month's salaries with PF, then a zero row for everyone else in the ledger."""
    db.execute(text("DELETE FROM PayPFTranDTL WHERE P = 3 AND PType = 'SALARY' AND ToDate BETWEEN :f AND :t"), k)
    rep = REPAID.format(col="Loan_PF", tab="PaySalary")
    _insert(db, "SALARY", k, {
        "EmpType": "'STAFF'", "OldECode": "e.OldECode", "Wages_Gross": "s.gross", "PF_Gross": "ROUND(s.pfg, 0)",
        "DLI_Gross": CAP.format("s.pfg"),
        "Pension_Gross": f"IF({AGE} >= 58, 0, {CAP.format('s.pfg')})",
        "NCP_Days": "s.ncp", "PF_EMP": "s.pfe", "VPF_EMP": "s.vpf", "PF_Comp": "s.comp", "Pension": "s.pen", **REPAID_COLS}, f"""
        FROM PayOEMP e JOIN (SELECT ECode, SUM(GROSS_EARN) gross, SUM(PFGross) pfg, SUM(MonthDays) - SUM(PayableDays) ncp,
                SUM(PF_E) pfe, SUM(PF_12) vpf, SUM(FPF_167) comp, SUM(FPF_833) pen
            FROM PaySalary WHERE EDate BETWEEN :f AND :t AND PF_E > 0 GROUP BY ECode) s ON s.ECode = e.ECode {rep}""")
    _insert(db, "SALARY", k, {"EmpType": "'STAFF'", "NCP_Days": "DAY(:t)", **REPAID_COLS}, f"""
        FROM PayOEMP e
        JOIN (SELECT ECode, MAX(PType = 'SALARY' AND ToDate = :t) done FROM PayPFTranDTL WHERE FromDate < :t OR ToDate = :t
              GROUP BY ECode) x ON x.ECode = e.ECode AND x.done = 0 {rep}
        WHERE e.Grade = 'STAFF'""")
    return _count(db, "SALARY", k)


def _post_nrloan(db: Session, k: dict) -> int:
    db.execute(text("DELETE FROM PayPFTranDTL WHERE P = 13 AND PType = 'NRLOAN' AND FromDate >= :f AND ToDate <= :t"), k)
    return _insert(db, "NRLOAN", k, {
        "SubGroup": "e.SubGroup", "TokenNo": "e.ECode", "OldECode": "e.OldECode", "OrgECode": "e.OrgECode",
        "FromDate": "n.LoanDate", "ToDate": "n.LoanDate", "NR_PF_EMP": "-n.EmployeeCont", "NR_PF_Comp": "-n.EmployerCont"}, """
        FROM PayOEMP e JOIN PayOLoan n ON n.ECode = e.ECode
        WHERE n.DocStatus = 'OPEN' AND n.LoanType = 'NRLOAN' AND n.LoanDate BETWEEN :f AND :t
          AND e.Grade IN ('MILL-WORKMEN', 'STAFF')""")


def _post_pfloan(db: Session, k: dict) -> int:
    db.execute(text("DELETE FROM PayPFTranDTL WHERE P = 14 AND PType = 'PFLOAN' AND ToDate BETWEEN :f AND :t"), k)
    return _insert(db, "PFLOAN", k, {
        "TokenNo": "e.CardNo", "OldECode": "e.OldECode", "OrgECode": "e.OrgECode", "FromDate": "n.LoanDate",
        "NEW_PF_LOAN": "n.amt"}, """
        FROM PayOEMP e JOIN (SELECT ECode, LoanDate, SUM(LoanSanction) amt FROM PayOLoan WHERE DocStatus = 'OPEN'
              AND LoanType = 'PFLOAN' AND LoanDate BETWEEN :f AND :t GROUP BY ECode, LoanDate HAVING SUM(LoanSanction) <> 0) n
            ON n.ECode = e.ECode""")


def _post_settlement(db: Session, k: dict) -> int:
    """All settlements of the financial year; :f - :t is the whole year here."""
    db.execute(text("DELETE FROM PayPFTranDTL WHERE P = 9 AND PType = 'SETTLEMENT' AND FromDate >= :f AND ToDate <= :t"), k)
    return _insert(db, "SETTLEMENT", k, {
        "SubGroup": "e.SubGroup", "OrgECode": "e.OrgECode", "FF_PF_EMP": "s.EmpPFGrossTotal + s.EmpPFIntTotal",
        "FF_VPF_EMP": "s.VPFGrossTotal + s.EmpVPFIntTotal", "FF_PF_Comp": "s.CompPFGrossTotal + s.CompPFIntTotal",
        "ADJ_PF_LOAN": "s.PFLoanCapBal", "NEW_PF_INT": "s.PFLoanIntBal", "ADJ_PF_INT": "s.PFLoanIntBal"}, """
        FROM PayPFFinalOSettlement s JOIN PayOEMP e ON e.ECode = s.ECode
        WHERE s.DocStatus = 'OPEN' AND s.DocDate BETWEEN :f AND :t""")


POSTERS = {"WAGES": _post_wages, "SALARY": _post_salary, "NRLOAN": _post_nrloan, "PFLOAN": _post_pfloan,
           "SETTLEMENT": _post_settlement}


def _count(db: Session, ptype: str, k: dict) -> int:
    return int(db.execute(text("SELECT COUNT(*) FROM PayPFTranDTL WHERE P = :p AND PType = :pt AND ToDate BETWEEN :f AND :t"),
                          {**k, "p": TYPES[ptype], "pt": ptype}).scalar())


def _open_year(db: Session) -> tuple[str, date, date]:
    """The financial year of the latest PF opening: the only one that can still be posted."""
    d = db.execute(text("SELECT MAX(ToDate) FROM PayPFTranDTL WHERE P = 1 AND PType = 'PF OPENING'")).scalar()
    if not d:
        raise HTTPException(status_code=400, detail="No PF opening balances found")
    return fin_year(d)


def _months(f: date) -> list[tuple[date, date]]:
    out = []
    for _ in range(12):
        n = (f + timedelta(days=32)).replace(day=1)
        out.append((f, n - timedelta(days=1)))
        f = n
    return out


@router.get("/post_status")
def post_status(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """The open financial year, month by month: what wages / salary hold and what is posted, and the settlements."""
    _keys(request.query_params)
    try:
        fy, f, t = _open_year(db)
        k = {"f": f, "t": t}
        wages = db.execute(text("""SELECT EDate, SUM(PFEmployee) pf FROM PayWages WHERE EDate BETWEEN :f AND :t
            AND PaySlipType = 'WAGES' GROUP BY EDate ORDER BY EDate"""), k).fetchall()
        salary = db.execute(text("""SELECT LAST_DAY(EDate) m, SUM(PF_E) pf FROM PaySalary WHERE EDate BETWEEN :f AND :t
            GROUP BY LAST_DAY(EDate)"""), k).fetchall()
        posted = {(r.PType, r.m): r for r in db.execute(text("""SELECT PType, LAST_DAY(ToDate) m, COUNT(*) n,
                SUM(PF_EMP) pf, MAX(CreateDate) at FROM PayPFTranDTL
            WHERE P IN (2, 3, 13, 14) AND ToDate BETWEEN :f AND :t GROUP BY PType, LAST_DAY(ToDate)"""), k)}

        def cell(ptype, end):
            r = posted.get((ptype, end))
            return {"rows": int(r.n), "pf": float(r.pf), "at": r.at} if r else None

        sal = {r.m: float(r.pf) for r in salary}
        months = []
        for a, b in _months(f):
            fn = [r for r in wages if a <= r.EDate <= b]
            months.append({"value": b, "label": f"{b:%b %Y}", "wages_dates": [r.EDate for r in fn],
                           "wages_pf": float(sum(r.pf for r in fn)), "salary_pf": sal.get(b),
                           **{x.lower(): cell(x, b) for x in ("WAGES", "SALARY", "NRLOAN", "PFLOAN")}})
        net = "COUNT(*) n, IFNULL(SUM(FF_PF_EMP + FF_VPF_EMP + FF_PF_Comp), 0) amt, MAX(CreateDate) at"
        s1 = db.execute(text("""SELECT COUNT(*) n, IFNULL(SUM(GrossTotal - OtherEarn), 0) amt FROM PayPFFinalOSettlement
            WHERE DocStatus = 'OPEN' AND DocDate BETWEEN :f AND :t"""), k).first()
        s2 = db.execute(text(f"SELECT {net} FROM PayPFTranDTL WHERE P = 9 AND PType = 'SETTLEMENT' "
                             "AND ToDate BETWEEN :f AND :t"), k).first()
        return {"data": {"fyear": fy, "months": months, "settlement": {
            "entered": int(s1.n), "entered_amt": float(s1.amt), "rows": int(s2.n), "amt": float(s2.amt), "at": s2.at}}}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/post_data")
def post_data(
    request: Request,
    db: Session = Depends(get_tenant_db),
    token_data: dict = Depends(get_current_user_with_refresh),
):
    """Post one kind of data into the PF ledger, replacing what was posted before. Body: {branch_id, type, month}:
    type WAGES, SALARY, NRLOAN, PFLOAN (month = its last day) or SETTLEMENT (whole open financial year, no month)."""
    body = parse_json_body(request)
    _keys(body)
    ptype = str(body.get("type") or "")
    if ptype not in POSTERS:
        raise HTTPException(status_code=400, detail="Please select the option you want to post")
    end = None if ptype == "SETTLEMENT" else _date(body.get("month"), "Month")

    def write():
        fy, f, t = _open_year(db)
        if end:
            month = next((m for m in _months(f) if m[1] == end), None)
            if not month:
                raise HTTPException(status_code=400, detail=f"Only months of {fy} can be posted")
            f, t = month
        k = {"f": f, "t": t, "fy": fy, "y": str(t.year), "m": str(t.month), "user": _user(token_data)}
        source = {"WAGES": "PayWages", "SALARY": "PaySalary"}.get(ptype)
        if source and not db.execute(text(f"SELECT 1 FROM {source} WHERE EDate BETWEEN :f AND :t LIMIT 1"), k).first():
            raise HTTPException(status_code=400, detail=f"{ptype.capitalize()} of {t:%b %Y} is not processed, nothing to post")
        n = POSTERS[ptype](db, k)
        return {"message": f"{ptype.capitalize()} data posted: {n} row(s)", "data": {"rows": n}}

    return _run(db, write)
