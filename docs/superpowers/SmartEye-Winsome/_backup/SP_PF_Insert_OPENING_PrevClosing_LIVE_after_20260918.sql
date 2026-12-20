

CREATE Proc [dbo].[SP_PF_Insert_OPENING_PrevClosing]
(
	@SP_CompCode As Nvarchar(100), @SP_Location As Nvarchar(100), @SP_FromDate As Date, @SP_ToDate As Date,
	@SP_Grade As Nvarchar(100), @SP_EGroup As Nvarchar(100), @SP_SubGroup As Nvarchar(100),
	@SP_UserID As Nvarchar(20), @SP_PCName As nvarchar(50)
)
As

-- EXEC SP_PF_Insert_OPENING_PrevClosing 'WIL','FACTORY','01/04/2024','31/03/2025','GRADE','EGROUP','SUBGROUP','ADMIN','PRAKASHNAG-PC'
-- EXEC SP_PF_Insert_OPENING_PrevClosing 'WIL','FACTORY','01/04/2025','31/03/2026','GRADE','EGROUP','SUBGROUP','ADMIN','PRAKASHNAG-PC'

IF @SP_FromDate = '01/04/2026' and @SP_ToDate = '31/03/2027'--Date to be changed as Gen. Opening FY 
BEGIN

	Begin

		Declare @FYear NVarchar(10)= (Select FName from FYear Where EndDate >= @SP_FromDate and StartDate <= @SP_ToDate)
		Declare @LY_FromDate as Date= DateAdd(YY,-1,@SP_FromDate)--'01/04/2024'=>'01/04/2023'
		Declare @LY_ToDate as Date= DateAdd(YY,-1,@SP_ToDate)--'31/03/2025'=>'31/03/2024'

		Begin 
			Delete From PayPFTranDTL Where (P='1' And PType='PF OPENING') And FromDate = @SP_FromDate And ToDate = @SP_FromDate
			--And ECode IN ('097042','097330','097917','104981','096523')
			--And ECode in ('095907','096009','096242')

		End

		Insert Into PayPFTranDTL
		(
			P, PType, CompCode, Location, Grade, EGroup,  SubGroup, EmpType,  TokenNo, OldECode, OrgECode, ECode, EName, UANNo, PFNo, PensionNo, 
			FYear, WYear, WMonth, FromDate, ToDate, 
			OP_PF_EMP, OP_VPF_EMP, OP_PF_Comp, OP_Pension, Wages_Gross, PF_Gross, DLI_Gross, Pension_Gross, NCP_Days, PF_EMP, VPF_EMP, PF_Comp, Pension, 
			NR_PF_EMP, NR_VPF_EMP, NR_PF_Comp, INT_PF_EMP, INT_VPF_EMP, INT_PF_Comp, INT_Rate, INT_Date, Cumm_PF_EMP, Cumm_VPF_EMP, Cumm_PF_Comp, Cumm_Pension, 
			FF_PF_EMP, FF_VPF_EMP, FF_PF_Comp, FF_Pension, 
			OP_PF_LOAN, NEW_PF_LOAN, REPAY_PF_LOAN, ADJ_PF_LOAN, CL_PF_LOAN, OP_PF_INT, NEW_PF_INT, REPAY_PF_INT, ADJ_PF_INT, CL_PF_INT, 
			CreateDate, UserID, PCName
		)

		Select '1' P, 'PF OPENING'PType, E0.CompCode, E0.Location, E0.Grade, E0.EGroup, E0.SubGroup, 
		Case When E0.Grade='STAFF' then 'STAFF' ELSE 'WORKER' END EmpType, 
		''TokenNo, ''OldECode, E0.OrgECode, T0.ECode, E0.EName, E0.UAN UANNo, E0.PFNo, E0.PensionNo, 
		@FYear FYear, YEAR(@SP_FromDate) WYear, MONTH(@SP_FromDate) WMonth, @SP_FromDate FromDate, @SP_FromDate ToDate, 
		
		C0.Cumm_PF_EMP OP_PF_EMP, C0.Cumm_VPF_EMP  OP_VPF_EMP, C0.Cumm_PF_Comp OP_PF_Comp, C0.Cumm_Pension OP_Pension, 
		0 Wages_Gross, 0 PF_Gross, 0 DLI_Gross, 0 Pension_Gross, 0 NCP_Days, 0 PF_EMP, 0 VPF_EMP, 0 PF_Comp, 0 Pension, 
		0 NR_PF_EMP, 0 NR_VPF_EMP, 0 NR_PF_Comp, 0 INT_PF_EMP, 0 INT_VPF_EMP, 0 INT_PF_Comp, 0 INT_Rate, ''INT_Date, 
		0 Cumm_PF_EMP, 0 Cumm_VPF_EMP, 0 Cumm_PF_Comp, 0 Cumm_Pension, 
		0 FF_PF_EMP, 0 FF_VPF_EMP, 0 FF_PF_Comp, 0 FF_Pension, 
		'0' OP_PF_LOAN, 0 NEW_PF_LOAN, 0 REPAY_PF_LOAN, 0 ADJ_PF_LOAN, 0 CL_PF_LOAN, 
		'0' OP_PF_INT, 0 NEW_PF_INT, 0 REPAY_PF_INT, 0 ADJ_PF_INT, 0 CL_PF_INT, 
		GETDATE() CreateDate, @SP_UserID UserID, @SP_PCName PCName

		from PayPFTranDTL T0  INNER JOIN PayOEMP E0 ON T0.ECode=E0.ECode 
		LEFT OUTER JOIN
		(Select * from PayPFTranDTL T1 Where T1.FromDate>= @LY_FromDate and T1.ToDate<=@LY_ToDate and P='8' and PType='CLOSING') C0 ON T0.ECode=C0.ECode
		Where T0.FromDate>= @LY_FromDate and T0.ToDate<= @LY_ToDate
		And T0.ECode NOT in (Select ECode from PayPFFinalOSettlement where DocStatus='OPEN' and DocDate<= @LY_ToDate)
		--And T0.ECode IN ('097042','097330','097917','104981','096523')
		--And T0.ECode in ('095907','096009','096242')

		Group By E0.CompCode, E0.Location, E0.Grade, E0.EGroup, E0.SubGroup, E0.OrgECode, T0.ECode, E0.EName, E0.UAN, E0.PFNo, E0.PensionNo,
		C0.Cumm_PF_EMP, C0.Cumm_VPF_EMP, C0.Cumm_PF_Comp, C0.Cumm_Pension
		ORDER By T0.ECode

	End


		/*
		Update PayPFTranDTL  Set
		From PayOEMP T0  Where (PayPFTranDTL.P=1 And PayPFTranDTL.PType='PF OPENING') And PayPFTranDTL.FromDate = @SP_FromDate And PayPFTranDTL.ToDate = @SP_ToDate
		and PayPFTranDTL.ECode=T0.ECode
		*/


	--Declare @CL_FromDate as Date = DATEADD(mm,-1,@SP_FromDate)
	--Declare @CL_ToDate as Date = DATEADD(dd,-1,@SP_FromDate)

	Declare @CL_FromDate as Date = DATEADD(YY,-1,@SP_FromDate) -- 01/04/2024=>01/04/2023
	Declare @CL_ToDate as Date = DATEADD(YY,-1,@SP_ToDate)-- 31/03/2025=>31/03/2024
	
/*
	Declare @ECd as NVarchar(10) = ''--'090014'
	
	Select ECode, MAX(LOANDate) MLoanDate 
	INTO #PayOLOAN From PayOLoan 
	Where DocStatus='OPEN' And LoanType = 'PFLOAN' 
	And LoanDate>='01/04/2023' and LoanDate<= @SP_ToDate  
	Group By ECode

	BEGIN
		Select 'RUNNING LOAN' LOANType,  ECode, SUM(LOANAmt+InterestAmt) LoanAmt INTO #PFLoanCL1  
		From
		(
			Select 'OLD LOAN' Type, T0.ECode, SUM(LoanAmt) LoanAmt, SUM(InterestAmt) InterestAmt from PayOLoan T0

			Where DocStatus='OPEN' and LoanType in ('PFLOAN','PFINT') 
			and T0.LoanDate<= '31/03/2023'
			and (T0.ECode=@ECd OR @ECd='')
			and T0.ECode NOT IN 
			(
				Select ECode From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
				--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023'
				and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
			)
			Group By T0.ECode

			UNION
			Select 'LOAN' Type, T0.ECode, SUM(LoanAmt) LoanAmt, SUM(InterestAmt) InterestAmt from PayOLoan T0
			INNER JOIN #PayOLOAN T1 ON T0.ECode=T1.ECode
			Where DocStatus='OPEN' and LoanType in ('PFLOAN','PFINT') 
			--and LoanDate<= '31/03/2023'
			and T0.LoanDate>= T1.MLoanDate and T0.LoanDate<= @CL_ToDate
			and (T0.ECode=@ECd OR @ECd='')
			and T0.ECode NOT IN 
			(
				Select ECode From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
				--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023'
				and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
			)
			Group By T0.ECode
			UNION
			Select 'ADJ' Type, ECode, 
			-- -1* SUM(Case When RepayCapital<0 then 0 Else RepayCapital End) RepayCapital, 
			0 RepayCapital, 
			-1* SUM(Case When RepayInterest<0 then 0 Else RepayInterest End) RepayInterest from PayLoanAdjust 
			Where LoanType='PFLoan' 
			--and ToDate<='31/03/2023'  
			and ToDate<= @CL_ToDate
			and (ECode=@ECd OR @ECd='')
			and ECode NOT IN 
			(
				Select ECode From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
				--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023'
				and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
			)
			Group By ECode
			UNION
			Select 'SALARY' Type, ECode, -1* SUM(Loan_PF) Loan_PF, 0.00 Loan_Int from PaySalary 
			--where EDate>='01/04/2022' and EDate<='31/03/2023'  
			where EDate>= @CL_FromDate and EDate<= @CL_ToDate
			and (ECode=@ECd OR @ECd='')
			and ECode NOT IN 
			(
				Select ECode From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
				--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023'
				and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
			)
			Group By ECode
			UNION
			Select 'WAGES' Type, ECode, -1* SUM(PFLoanCap) PFLoanCap, SUM(PFLoanInt)PFLoanInt from PayWages 
			--where EDate>='01/04/2022' and EDate<='31/03/2023'  
			where EDate>= @CL_FromDate and EDate<= @CL_ToDate
			and (ECode=@ECd OR @ECd='')
			and ECode NOT IN 
			(
				Select ECode From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
				--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023'
				and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
			)
			Group By ECode
		)X
		--Where ECode NOT in (Select ECode from PayPFFinalOSettlement where DocDate<= '31/03/2023')
		Where ECode NOT in (Select ECode from PayPFFinalOSettlement where DocDate<= @CL_ToDate)
		Group By ECode
		HAVING SUM(LOANAmt+InterestAmt) >0
	END

	BEGIN
		Select 'NEW LOAN' LOANType,  ECode, SUM(LOANAmt+InterestAmt) LoanAmt INTO #PFLoanCL2
		From
		(
			Select '' LoanType, '' ECode, '0.00' LoanAmt, '0.00' InterestAmt
			UNION
			Select T0.LoanType, T0.ECode, T0.LoanAmt, T0.InterestAmt from PayOLoan T0 INNER JOIN
			(
				Select ECode, MAX(LOANDate) MLoanDate From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
				--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023' 
				and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
				Group By ECode
			)T1
			ON T0.ECode=T1.ECode and T0.LoanDate=T1.MLoanDate
			Where DocStatus='OPEN' and LoanType in ('PFLOAN') 
			--and LoanDate<='31/03/2023' 
			and LoanDate<= @CL_ToDate
			and (T0.ECode=@ECd OR @ECd='')
			and T0.ECode IN 
			(
				Select ECode From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
				--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023'
				and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
			)
			Group By T0.LoanType, T0.ECode, T0.LoanAmt, T0.InterestAmt
			UNION
			Select T0.LoanType, T0.ECode, T0.LoanAmt, T0.InterestAmt from PayOLoan T0 INNER JOIN
			(
				Select ECode, MAX(LOANDate) MLoanDate From PayOLoan Where DocStatus='OPEN' and LoanType='PFINT' 
				--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023' 
				and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
				Group By ECode
			)T1
			ON T0.ECode=T1.ECode and T0.LoanDate=T1.MLoanDate
			Where DocStatus='OPEN' and LoanType in ('PFINT') 
			--and LoanDate<='31/03/2023' 
			and LoanDate<= @CL_ToDate
			and (T0.ECode=@ECd OR @ECd='')
			and T0.ECode IN 
			(
				Select ECode From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
				--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023'
				and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
			)
			Group By T0.LoanType, T0.ECode, T0.LoanAmt, T0.InterestAmt
			--UNION	
			--Select 'ADJ' Type, ECode, -1* SUM(RepayCapital) RepayCapital, SUM(RepayInterest) RepayCapital from PayLoanAdjust T0
			--Where LoanType='PFLoan' and ToDate<='31/03/2023'  and ECode='095203'
			--and T0.ToDate >= (Select MAX(LOANDate) MLoanDate From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023' and ECode=T0.ECode Group By ECode)
			--and (T0.ECode=@ECd OR @ECd='')
			--and T0.ECode IN (Select ECode From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023')
			--Group By ECode
			UNION
			Select 'SALARY' Type, ECode, -1* SUM(Loan_PF) Loan_PF, 0.00 Loan_Int from PaySalary T0
			--where EDate>='01/04/2022' and EDate<='31/03/2023'  
			where EDate>= @CL_FromDate and EDate<= @CL_ToDate
			and (T0.ECode=@ECd OR @ECd='')
			and T0.EDate >= @CL_FromDate
			--(
			--	Select MAX(LOANDate) MLoanDate From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
			--	--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023' 
			--	and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
			--	and ECode=T0.ECode Group By ECode
			--)
			and T0.ECode IN 
			(
				Select ECode From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
				--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023'
				and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
			)
			Group By ECode
			UNION
			Select 'WAGES' Type, ECode, -1* SUM(PFLoanCap) PFLoanCap, SUM(PFLoanInt)PFLoanInt from PayWages T0
			--where EDate>='01/04/2022' and EDate<='31/03/2023'  
			where EDate>= @CL_FromDate and EDate<= @CL_ToDate
			and (T0.ECode=@ECd OR @ECd='')
			and T0.EDate >= @CL_FromDate
			--(
			--	Select MAX(LOANDate) MLoanDate From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
			--	--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023' 
			--	and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
			--	and ECode=T0.ECode 
			--	Group By ECode
			--)
			and T0.ECode IN 
			(
				Select ECode From PayOLoan Where DocStatus='OPEN' and LoanType='PFLOAN' 
				--and LoanDate>='01/04/2022' and LoanDate<= '31/03/2023'
				and LoanDate>= @CL_FromDate and LoanDate<= @CL_ToDate
			)
			Group By ECode

		)X
		--Where ECode NOT in (Select ECode from PayPFFinalOSettlement where DocDate<= '31/03/2023')
		Where ECode NOT in (Select ECode from PayPFFinalOSettlement where DocDate<= @CL_ToDate)
		Group By ECode
		HAVING SUM(LOANAmt+InterestAmt) >0		
	END
*/
/*	
	Select ECode, LoanAmt CL_PF_LOAN, 0.00 CL_PF_INT INTO #PFLoanCL From 
	(
		Select * from #PFLoanCL1
		UNION
		Select * from #PFLoanCL2
	)X
*/
	

	IF @SP_FromDate = '01/04/2026' and @SP_ToDate = '31/03/2027'--To Settle Loan against PF OPENING
	BEGIN
		Delete from PayLoanAdjust Where ToDate = '31/03/2026' and Remarks LIKE 'ADJUSTED AGAINST VPF / EMP CONT / EMPR CONT%'
			--And ECode in ('095907','096009','096242')
	
		Select *, BalLoan BalLoan2, BalInt BalInt2 INTO #GetLoanEMI_Adj from GetLoanEMI(@SP_FromDate,'')

		--Select * from #GetLoanEMI_Adj Where ECode='095585'

		Select * INTO #PFTran_OP From PayPFTranDTL Where (P=1 And PType='PF OPENING') And FromDate = @SP_FromDate And ToDate = @SP_FromDate
			--And ECode in ('095907','096009','096242')

		Declare @AdjDocEntry as INT = (Select MAX(DocEntry) From PayLoanAdjust)

		Insert INTO PayLoanAdjust
		(
			CompCode, Location, FrmName, DocEntry, BaseFrmName, BaseDocEntry, Grade, OrgECode, ECode, EName, LoanType, DocType, 
			PCode, PName, FNEDate, FromDate, ToDate, RepayCapital, RepayInterest, RebateAmt, Remarks, CreatedDate, UserID, PCName
		)
		Select E0.CompCode, E0.Location, 'FrmLoanAdjustment'FrmName,
		@AdjDocEntry+(ROW_NUMBER()OVER(Order by E0.Grade, T0.ECode)) DocEntry, 'FrmLoanEntry_WIL' BaseFrmName, 
		T0.BaseDocEntry, E0.Grade, E0.OrgECode, T0.ECode, E0.EName, T0.LoanType, T0.LoanType DocType, 
		Case When T0.Grade = 'MILL-WORKMEN' then 'P20260302' Else 'S20260302' End PCode,  'MAR/26/02' PName, '31/03/2026' FNEDate,
		Case When T0.Grade = 'MILL-WORKMEN' then '16/03/2026' Else '01/03/2026' End FromDate, '31/03/2026' ToDate, 
		T0.BalLoan RepayCapital, '0' RepayInterest, 0 RebateAmt, 'ADJUSTED AGAINST VPF / EMP CONT / EMPR CONT' Remarks, 
		GETDATE() CreatedDate, 'ADMIN' UserID, 'SYSTEM.PC' PCName
		From #GetLoanEMI_Adj T0 INNER JOIN PayOEMP E0 ON T0.ECode = E0.ECode
		Where T0.LoanType = 'PFLOAN'
		--And T0.ECode in ('095907','096009','096242')

		Update PayPFTranDTL set NEW_PF_INT = T0.InterestAmt From
		(
			Select ECode, SUM(InterestAmt) InterestAmt From PayOLoan Where DocStatus = 'OPEN' and LoanType = 'PFINT' and LoanDate = '31/03/2026'
			and Remarks LIKE 'INTEREST GENERATED VIA YEARLY PROCESSING%'
			Group By ECode
		)T0
		Where(P=5 and PType='INTEREST') and Location = @SP_Location and ToDate>= '01/04/2025' and ToDate <= '31/03/2026'
		and Location = @SP_Location and PayPFTranDTL.ECode=T0.ECode


		--Merge OP_PF_EMP &  OP_VPF_EMP
		Update PayPFTranDTL 
		Set OP_PF_EMP = (OP_PF_EMP + OP_VPF_EMP)
		Where (P=1 And PType='PF OPENING') And FromDate = @SP_FromDate And ToDate = @SP_FromDate 
		--And ECode in ('095907','096009','096242')
			-- Set OP_VPF_EMP = 0 After Merge with OP_PF_EMP
			Update PayPFTranDTL 
			Set OP_VPF_EMP = 0
			Where (P=1 And PType='PF OPENING') And FromDate = @SP_FromDate And ToDate = @SP_FromDate 
			--And ECode in ('095907','096009','096242')

		-- Loan Adjust with PF_EMP
		Update PayPFTranDTL 
		Set OP_PF_EMP = (OP_PF_EMP - T0.BalLoan2) 
		From #GetLoanEMI_Adj T0
		Where (P=1 And PType='PF OPENING') And FromDate = @SP_FromDate And ToDate = @SP_FromDate 
		and T0.ECode = PayPFTranDTL.ECode and OP_PF_EMP > 0
		--And T0.ECode in ('095907','096009','096242')

		-- Loan Adjust with PF_COMP
		Update PayPFTranDTL 
		--Set OP_PF_COMP = Case When OP_PF_COMP >= T0.BalLoan2 then (OP_PF_COMP - T0.BalLoan2) Else 0.00 END
		Set OP_PF_Comp = (OP_PF_Comp + OP_PF_EMP)
		From #GetLoanEMI_Adj T0
		Where (P=1 And PType='PF OPENING') And FromDate = @SP_FromDate And ToDate = @SP_FromDate 
		And T0.ECode = PayPFTranDTL.ECode and OP_PF_EMP < 0
		--And T0.ECode in ('095907','096009','096242')
			

		Update PayPFTranDTL 
		Set OP_PF_EMP = 0
		From #GetLoanEMI_Adj T0
		Where (P=1 And PType='PF OPENING') And FromDate = @SP_FromDate And ToDate = @SP_FromDate 
		And T0.ECode = PayPFTranDTL.ECode and OP_PF_Emp < 0
		--And T0.ECode in ('095907','096009','096242')

		Update PayPFTranDTL 
		Set OP_PF_Comp = 0
		From #GetLoanEMI_Adj T0
		Where (P=1 And PType='PF OPENING') And FromDate = @SP_FromDate And ToDate = @SP_FromDate 
		And T0.ECode = PayPFTranDTL.ECode and OP_PF_Comp < 0
		--And T0.ECode in ('095907','096009','096242')


	END

	
	


	BEGIN 
		Delete From PayPFTranDTL Where (P=11 and PType='PFLOAN-OP') And FromDate >= @SP_FromDate And ToDate <= @SP_ToDate
		--And ECode IN ('097042','097330','097917','104981','096523')
		--And ECode in ('095907','096009','096242')
		
		Select * INTO #GetLoanEMI from GetLoanEMI(@SP_FromDate,'')
		--Where ECode in ('095907','096009','096242')

		--Select * from #GetLoanEMI

		Insert Into PayPFTranDTL
		(
			P, PType, CompCode, Location, Grade, EGroup,  SubGroup, EmpType,  TokenNo, OldECode, OrgECode, ECode, EName, UANNo, PFNo, PensionNo, 
			FYear, WYear, WMonth, FromDate, ToDate, 
			OP_PF_EMP, OP_VPF_EMP, OP_PF_Comp, OP_Pension, Wages_Gross, PF_Gross, DLI_Gross, Pension_Gross, NCP_Days, PF_EMP, VPF_EMP, PF_Comp, Pension, 
			NR_PF_EMP, NR_VPF_EMP, NR_PF_Comp, INT_PF_EMP, INT_VPF_EMP, INT_PF_Comp, INT_Rate, INT_Date, Cumm_PF_EMP, Cumm_VPF_EMP, Cumm_PF_Comp, Cumm_Pension, 
			OP_PF_LOAN, NEW_PF_LOAN, REPAY_PF_LOAN, ADJ_PF_LOAN, CL_PF_LOAN, OP_PF_INT, NEW_PF_INT, REPAY_PF_INT, ADJ_PF_INT, CL_PF_INT, 
			CreateDate, UserID, PCName
		)
		Select 
		'11'P, 'PFLOAN-OP' PType, E0.CompCode, E0.Location, E0.Grade, E0.EGroup, E0.SubGroup, 
		Case When E0.Grade='STAFF' then 'STAFF' ELSE 'WORKER' END EmpType, 
		'' TokenNo, '' OldECode, E0.OrgECode, T0.ECode, E0.EName, E0. UAN UANNo, E0.PFNo, E0.PensionNo, 
		@FYear FYear, YEAR(@SP_FromDate) WYear, MONTH(@SP_FromDate) WMonth, @SP_FromDate FromDate, @SP_FromDate ToDate,
		0 OP_PF_EMP, 0 OP_VPF_EMP, 0 OP_PF_Comp, 0 OP_Pension, 
		0 Wages_Gross, 0 PF_Gross, 0 DLI_Gross, 0 Pension_Gross, 0 NCP_Days, 0 PF_EMP, 0 VPF_EMP, 0 PF_Comp, 0 Pension, 
		0 NR_PF_EMP, 0 NR_VPF_EMP, 0 NR_PF_Comp, 0 INT_PF_EMP, 0 INT_VPF_EMP, 0 INT_PF_Comp, 0 INT_Rate, '' INT_Date, 
		0 Cumm_PF_EMP, 0 Cumm_VPF_EMP, 0 Cumm_PF_Comp, 0 Cumm_Pension, 
		C0.BalLoan OP_PF_LOAN, 0 NEW_PF_LOAN, 0 REPAY_PF_LOAN, 0 ADJ_PF_LOAN, 0 CL_PF_LOAN, 
		0 OP_PF_INT, 0 NEW_PF_INT, 0 REPAY_PF_INT, 0 ADJ_PF_INT, 0 CL_PF_INT, 
		GETDATE() CreateDate, @SP_UserID UserID, @SP_PCName PCName

		--from PayPFTranDTL T0 
		--Where (P=10 and PType='PFLOAN-CL') and FromDate >= DATEADD(YY,-1,@SP_FromDate) and ToDate <= DATEADD(YY,-1,@SP_ToDate)
		from PayPFTranDTL T0 INNER JOIN PayOEMP E0 ON T0.ECode=E0.ECode 
		--INNER JOIN #PFLoanCL C0 ON T0.ECode=C0.ECode and E0.ECode=C0.ECode
		INNER JOIN #GetLoanEMI C0 ON E0.ECode=C0.ECode
		Where T0.FromDate >= DATEADD(YY,-1,@SP_FromDate) and T0.ToDate <= DATEADD(YY,-1,@SP_ToDate)
		And T0.ECode NOT IN (Select ECode from PayPFFinalOSettlement Where DocStatus='OPEN' and DocDate< @SP_FromDate )
		--And T0.ECode IN ('097042','097330','097917','104981','096523')
		--And T0.ECode in ('095907','096009','096242')
		Group By   E0.CompCode, E0.Location, E0.Grade, E0.EGroup, E0.SubGroup, 
		E0.OrgECode, T0.ECode, E0.EName, E0. UAN, E0.PFNo, E0.PensionNo,
		--C0.CL_PF_LOAN, C0.CL_PF_INT 
		C0.BalLoan
	END


END



