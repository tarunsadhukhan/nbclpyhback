# SP_WagesProcessing_Cumm — Process F/N Wages, SEP/26/01

Screen: **Process - F/N Wages** → `SP_WagesProcessing` → `SP_WagesProcessing_Cumm`

> These statements have not been run. Most of them change `PayWages`, so run them only on a test copy.
> To inspect without changing anything, run only the `SELECT` statements (steps 4, 5, 7 and the `GetLoanEMI` query in step 10).

## Parameters from the screen

| Parameter | Value | From |
|---|---|---|
| @SP_CompCode | `'WIL'` | Company |
| @SP_Location | `'Factory'` | Location |
| @SP_UnitCode | `'01'` | Unit (Main Mill) |
| @SP_PCode | `'P20260901'` | Period SEP/26/01 = P + yyyy + mm + fortnight number (worked out from the example `EXEC` lines in the procedure; check against `PayWages.PCode`) |
| @SP_FromDate | `'01/09/2026'` | From Date |
| @SP_ToDate | `'15/09/2026'` | To Date |
| @SP_LWFAmt | `0` | L.W.Fund is unticked (only used in the 2nd fortnight of June and December) |

```sql
EXEC SP_WagesProcessing_Cumm 'WIL','Factory','01','P20260901','01/09/2026','15/09/2026',0
```

## Values the procedure works out

| Variable | Value |
|---|---|
| @FromDate / @ToDate | 01/09/2026 / 15/09/2026 |
| @CY_FromDate / @CY_ToDate | 01/01/2026 / 15/09/2026 |
| @PF_ToDate | Start date of the matching `FYEAR` row, expected to be 01/04/2026 |
| GetLoanEMI date | 16/09/2026 (To Date + 1) |
| Which branches run | PF: **NEW** (From Date ≥ 01/04/2025). Days: **CL removed** (To Date ≥ 01/01/2025) |
| Not used | @PFAmt, @PCode, @PCode01, @MaxPENSlab, @MaxCOCSlab |

## Statements in order, with the values filled in

The dates are dd/mm/yyyy, so `SET DATEFORMAT dmy` goes first.

```sql
SET DATEFORMAT dmy;

-- 1. Reset
UPDATE PayWages SET Pension=0, CoC=0, YTD_PFEmployee=0, YTD_Pension=0, YTD_Employer=0, YTD_Days=0, YTD_LoanAmt=0
WHERE CompCode='WIL' AND Location='Factory' AND UnitCode='01' AND PCode='P20260901'
  AND EDate='15/09/2026' AND PaySlipType='WAGES';

-- 2. Pension for this fortnight
UPDATE PayWages SET Pension = ROUND((PFEmployee/10*8.33),0)
WHERE CompCode='WIL' AND Location='Factory' AND UnitCode='01' AND PCode='P20260901'
  AND EDate='15/09/2026' AND OPF='Y';

-- 3. CoC for this fortnight
UPDATE PayWages SET COC = (PFEmployee - Pension)
WHERE CompCode='WIL' AND Location='Factory' AND UnitCode='01' AND PCode='P20260901'
  AND EDate='15/09/2026' AND OPF='Y';

-- 4. FY start (@PF_ToDate)
SELECT StartDate FROM FYEAR WHERE StartDate <= '15/09/2026' AND EndDate >= '15/09/2026';   -- expected 01/04/2026

-- 5. Cumulative PF (NEW branch)
CREATE TABLE #CummPF (ECode NVARCHAR(10), PF_Employee NUMERIC(10,2), PF_Pension NUMERIC(10,2), PF_Comp NUMERIC(10,2), VPF NUMERIC(10,2));

INSERT INTO #CummPF (ECode, PF_Employee, PF_Pension, PF_Comp, VPF)
SELECT ECode, SUM(OP_PF_EMP), SUM(Pension), SUM(OP_PF_Comp), SUM(OP_VPF_EMP)
FROM (
    SELECT T0.ECode, T0.OP_PF_EMP, T0.Pension, T0.OP_PF_Comp, T0.OP_VPF_EMP
    FROM PayPFTranDTL T0
    INNER JOIN (SELECT P, PType, ECode, MAX(ToDate) MToDate FROM PayPFTranDTL
                WHERE P=1 AND ToDate >= '01/04/2026' AND ToDate <= '15/09/2026'
                GROUP BY P, PType, ECode) T1
      ON T0.P=T1.P AND T0.ECode=T1.ECode AND T0.ToDate=T1.MToDate
    UNION ALL
    SELECT ECode, SUM(PFEmployee), SUM(Pension), SUM(COC), 0
    FROM PayWages WHERE EDate >= '01/04/2026' AND EDate <= '15/09/2026'
    GROUP BY ECode
    UNION ALL
    SELECT ECode, -1*SUM(EmployeeCont), 0, -1*SUM(EmployerCont), 0
    FROM PayOLoan WHERE LoanDate >= '01/04/2026' AND LoanDate <= '15/09/2026'
      AND DocStatus='OPEN' AND LoanType='NRLOAN'
    GROUP BY ECode
) X
GROUP BY ECode;

SELECT 'NEW';

-- 6. Write PF YTD
UPDATE PayWages SET YTD_PFEmployee=T0.PF_Employee, YTD_Pension=T0.PF_Pension, YTD_Employer=T0.PF_Comp
FROM #CummPF T0
WHERE PayWages.CompCode='WIL' AND PayWages.Location='Factory' AND PayWages.UnitCode='01'
  AND PayWages.PCode='P20260901' AND PayWages.EDate='15/09/2026'
  AND PayWages.ECode=T0.ECode AND PayWages.PaySlipType='WAGES';

-- 7. Cumulative days (CL removed)
CREATE TABLE #CummDays (ECode NVARCHAR(10), WDays NUMERIC(10,2));

INSERT INTO #CummDays (ECode, WDays)
SELECT ECode, ROUND((SUM(Work_HR)/8.00) + (SUM(PL_HR)/8.00) + ((SUM(LayOff_HR)/2)/8), 2)
FROM PayWages
WHERE EDate >= '01/01/2026' AND EDate <= '15/09/2026' AND PaySlipType='WAGES'
GROUP BY ECode;

-- 8. Write YTD_Days
UPDATE PayWages SET YTD_Days = T0.WDays
FROM #CummDays T0
WHERE PayWages.CompCode='WIL' AND PayWages.Location='Factory' AND PayWages.UnitCode='01'
  AND PayWages.PCode='P20260901' AND PayWages.EDate='15/09/2026'
  AND PayWages.ECode=T0.ECode AND PayWages.PaySlipType='WAGES';

-- 9. New PF loans (EMI starting this fortnight or later)
SELECT DocEntry, LoanType, LoanDate, ECode, EName, Grade, EGroup, LoanSanction, LoanAmt
INTO #GetNEWLoan
FROM PayOLoan
WHERE DocStatus='OPEN' AND LoanType='PFLOAN' AND EMIDate >= '01/09/2026';

UPDATE PayWages SET YTD_LoanAmt = T0.LoanAmt
FROM #GetNEWLoan T0
WHERE PayWages.CompCode='WIL' AND PayWages.Location='Factory' AND PayWages.UnitCode='01'
  AND PayWages.PCode='P20260901' AND PayWages.EDate='15/09/2026'
  AND PayWages.ECode=T0.ECode AND PayWages.PaySlipType='WAGES';

-- 10. Loan balance (overwrites step 9 where a balance exists)
SELECT * INTO #GetLoanBAL
FROM GetLoanEMI('16/09/2026', '')
WHERE Grade='MILL-WORKMEN' AND BalLoan > 0;

UPDATE PayWages SET YTD_LoanAmt = T0.BalLoan
FROM #GetLoanBAL T0
WHERE PayWages.CompCode='WIL' AND PayWages.Location='Factory' AND PayWages.UnitCode='01'
  AND PayWages.PCode='P20260901' AND PayWages.EDate='15/09/2026'
  AND PayWages.ECode=T0.ECode AND PayWages.PaySlipType='WAGES';

-- 11. Timestamp
UPDATE PayWages SET UpdatedDate = GETDATE()
WHERE CompCode='WIL' AND Location='Factory' AND UnitCode='01' AND PCode='P20260901' AND EDate='15/09/2026';
```

## What fills each report column

| Slip caption | Column | Set in step |
|---|---|---|
| YT.Days | YTD_Days | 7–8 |
| PF Emp. | YTD_PFEmployee | 5–6 |
| PF Comp. | YTD_Employer | 5–6 |
| Pension (hidden) | YTD_Pension | 5–6 |
| Loan Bal. | YTD_LoanAmt | 9–10 |
| PF / FPF (row 2 boxes) | Pension / CoC | 2–3 |
