CREATE PROCEDURE [dbo].[SP_WagesBook_NJB]
@SP_CompCode NVARCHAR (10), @SP_Location NVARCHAR (50), @SP_FromDate DATE, @SP_ToDate DATE
AS
BEGIN
    DECLARE @SQL AS NVARCHAR (MAX);
    DECLARE @FromDate AS DATE, @ToDate AS DATE, @MidDate AS DATE;
    DECLARE @D AS NVARCHAR (2), @M AS NVARCHAR (2), @Y AS NVARCHAR (4);
    SET @FromDate = @SP_FromDate;
    SET @ToDate = @SP_ToDate;
    SET @D = Day(@ToDate);
    SET @M = MONTH(@FromDate);
    SET @Y = Year(@FromDate);
    SET @MidDate = CASE WHEN DAY(@FromDate) = 1 THEN '08/' + @M + '/' + @Y ELSE '24/' + @M + '/' + @Y END;
    DECLARE @FN AS NVARCHAR (2) = CASE WHEN DAY(@FromDate) = 1 THEN '01' ELSE '02' END;
    SET @SQL = '';
    SET @SQL = @SQL + CHAR(13) + ' Select Distinct T0.ECode, T0.EName, LEFT(T0.EGroup,2) EGroup, ';
    SET @SQL = @SQL + CHAR(13) + ' T1.Dept_Code DeptCode, IsNULL((Select TOP 1 DeptName from ODPT Where DeptCode=T1.Dept_Code),'''') DeptName,';
    SET @SQL = @SQL + CHAR(13) + ' T1.Ocp_Code OcpCode, IsNULL((Select OcpName from ODPT Where OcpCode=T1.Ocp_Code),'''') OcpName,';
    IF @FN = '01'
        BEGIN
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''01/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D01],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''02/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D02],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''03/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D03],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''04/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D04],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''05/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D05],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''06/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D06],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''07/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D07],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''08/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D08],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''09/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D09],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''10/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D10],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''11/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D11],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''12/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D12],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''13/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D13],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''14/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D14],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''15/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D15],';
            SET @SQL = @SQL + CHAR(13) + ' 0 [D16],';
        END
    IF @FN = '02'
        BEGIN
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''16/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D01],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''17/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D02],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''18/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D03],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''19/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D04],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''20/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D05],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''21/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D06],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''22/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D07],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''23/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D08],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''24/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D09],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''25/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D10],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''26/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D11],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''27/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D12],';
            SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''28/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0) [D13],';
            SET @SQL = @SQL + CHAR(13) + CASE WHEN @D > 28 THEN ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''29/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0)' ELSE ' 0' END + ' [D14],';
            SET @SQL = @SQL + CHAR(13) + CASE WHEN @D > 29 THEN ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''30/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0)' ELSE ' 0' END + ' [D15],';
            SET @SQL = @SQL + CHAR(13) + CASE WHEN @D > 30 THEN ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and  T11.WDate = ''31/' + @M + '/' + @Y + ''' And T11.WShift=T1.WShift And T11.Emp_Code = T0.ECode and T11.Work_Type = ''DUTY''),0)' ELSE ' 0' END + ' [D16],';
        END
    SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select COUNT(Distinct WDate) from ATTEN T11 Where  T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and T11.Work_Type = ''DUTY'' And T11.WShift=T1.WShift and T11.WDate >= ''' + CONVERT (NVARCHAR (10), @FromDate, 103) + ''' and T11.WDate <= ''' + CONVERT (NVARCHAR (10), @ToDate, 103) + ''' and T11.Emp_Code = T0.ECode),0) W_Day,';
    SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and T11.Work_Type = ''DUTY''  And T11.WShift=T1.WShift and  T11.WDate >= ''' + CONVERT (NVARCHAR (10), @FromDate, 103) + ''' and T11.WDate <= ''' + CONVERT (NVARCHAR (10), @ToDate, 103) + ''' and T11.Emp_Code = T0.ECode),0) W_HR,';
    SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Night_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and T11.Work_Type = ''DUTY'' And T11.WShift in (''C'',''C2'') and T11.WDate >= ''' + CONVERT (NVARCHAR (10), @FromDate, 103) + ''' and T11.WDate <= ''' + CONVERT (NVARCHAR (10), @ToDate, 103) + ''' and T11.Emp_Code = T0.ECode),0) NS_HR,';
    SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select ( COUNT(*)* 8 ) D from PayWHoliday Where HolidayDate >=''' + CONVERT (NVARCHAR (10), @FromDate, 103) + ''' and HolidayDate <= ''' + CONVERT (NVARCHAR (10), @ToDate, 103) + ''' and ECode=T0.ECode),0) HolD_HR,';
    SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select SUM(Work_HR) from ATTEN T11 Where T11.Dept_Code=T1.Dept_Code and T11.Ocp_Code=T1.Ocp_Code and T11.Work_Type = ''OT'' and  T11.WDate >= ''' + CONVERT (NVARCHAR (10), @FromDate, 103) + ''' and T11.WDate <= ''' + CONVERT (NVARCHAR (10), @ToDate, 103) + ''' and T11.Emp_Code = T0.ECode),0) OT_HR,';
    SET @SQL = @SQL + CHAR(13) + ' '''' Adj_HR, '''' Lost_HR,';
    SET @SQL = @SQL + CHAR(13) + ' '''' RateCode, ''''Qnty, ''''Quality, ''''Advance,';
    SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select TOP 1(FBasic/FBasic_HR) from PayOWagesRate Where EffDate<=''' + CONVERT (NVARCHAR (10), @FromDate, 103) + ''' and ECode=T0.ECode and DocEntry =(Select MAX(DocEntry) From PayOWagesRate T11 Where T11.ECode=T0.ECode and EffDate<=''' + CONVERT (NVARCHAR (10), @FromDate, 103) + ''')),0) BasicRate,';
    SET @SQL = @SQL + CHAR(13) + ' T0.PFNo, T0.ESINo, T0.RestDay, T1.WShift,  T0.CardNo,';
    SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select (SUM(FBasic_Amt)/SUM(Work_HR))*208 from ATTEN T11 Where Work_Type=''DUTY'' and T11.WDate>=''' + CONVERT (NVARCHAR (10), @FromDate, 103) + ''' and T11.WDate<=''' + CONVERT (NVARCHAR (10), @ToDate, 103) + '''  and Emp_Code=T0.ECode and Dept_Code=T1.Dept_Code and Ocp_Code=T1.Ocp_Code and Work_HR>0),0) Rate,';
    SET @SQL = @SQL + CHAR(13) + ' CASE When T0.EGroup IN (''02 - SPACEL '',''03 - CASUAL '') Then';
    SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select TOP 1 Rate_HR from PayOWagesRate_OCP O Where DeptCode=T1.Dept_Code and OcpCode=T1.OCP_Code and EffDate<=''' + CONVERT (NVARCHAR (10), @FromDate, 103) + '''),0)';
    SET @SQL = @SQL + CHAR(13) + ' Else';
    SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select TOP 1 FBasic_HR from PayOWagesRate W Where ECode=T0.ECode and EffDate<=''' + CONVERT (NVARCHAR (10), @FromDate, 103) + ''' Order by EffDate Desc),0)';
    SET @SQL = @SQL + CHAR(13) + ' End Rate_HR,';
    SET @SQL = @SQL + CHAR(13) + ' IsNULL((Select TOP 1 RateType from PayOWagesRate_OCP O Where DeptCode=T1.Dept_Code and OcpCode=T1.OCP_Code and EffDate<=''' + CONVERT (NVARCHAR (10), @FromDate, 103) + '''),''T'')Rate_Type';
    SET @SQL = @SQL + CHAR(13) + ' from PayOEMP T0 INNER JOIN ATTEN T1 ON T0.ECode = T1.Emp_Code';
    SET @SQL = @SQL + CHAR(13) + ' Where T1.WDate >= ''' + CONVERT (NVARCHAR (10), @FromDate, 103) + ''' and T1.WDate <= ''' + CONVERT (NVARCHAR (10), @ToDate, 103) + '''';
    SET @SQL = @SQL + CHAR(13) + ' Group BY T1.Dept_Code, T1.Ocp_Code, LEFT(T0.EGroup,2), T0.CardNo, T0.ECode, T0.EName, T0.EGroup, T0.PFNo, T0.ESINo, T0.RestDay, T1.WShift ';
    SET @SQL = @SQL + CHAR(13) + ' Order BY T1.WShift, T1.Dept_Code, T1.Ocp_Code, T0.ECode';
    EXECUTE (@SQL);
END
