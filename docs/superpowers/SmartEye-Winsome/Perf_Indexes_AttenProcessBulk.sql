/*
================================================================================
 Attendance Process - BULK performance
================================================================================
 What the screen runs
 --------------------
     ATTEN_PROCESS_BULK @From, @To
         deletes ATTEN for the range, then loops a cursor over every
         (WDate, WShift) found in ATTENDANCE and calls Attn_Process once each.

 So a 15-day range with ~6 shifts a day = ~90 executions of Attn_Process.
 Everything that is slow inside Attn_Process is paid 90 times.

 Measured on the local copy, one Attn_Process call (20/08/2026, shift A1),
 statement times from sys.dm_exec_query_stats:

     6-day continuous-duty -> OT update   472 ms   39,644 reads
     DELETE FROM Atten                    166 ms    6,926 reads
     INSERT INTO Atten                    145 ms   85,129 reads   <= see below
     everything else                      ~100 ms
     ------------------------------------------------------------
     total                                ~880 ms  x ~90 calls = ~80 s

 Problem 1 - ATTENDANCE has no usable index
 ------------------------------------------
 ATTENDANCE holds 2,078,521 rows and has only the clustered PK on ID plus a
 unique index on entry_id.  The INSERT reads it twice per call:

     (SELECT emp_code, MAX(ID) FROM ATTENDANCE WHERE WDate=@WDATE AND WShift=@WSHIFT ...) X3,
      ATTENDANCE X5 WHERE X3.ID = X5.ID ...

 With no index on WDate/WShift both sides scan the whole table -- 85,129
 logical reads for the few hundred rows of one shift.

 Measured with IX_ATTENDANCE_WDate_WShift_Emp in place, same call:

     INSERT INTO Atten                     27 ms    7,803 reads   (was 145 ms / 85,129)
     whole Attn_Process call              596 ms                  (was ~880 ms)

 Problem 2 - the 6-day rule is now the biggest single statement
 -------------------------------------------------------------
 The last UPDATE in Attn_Process ("Continue Duty in Prev 6Days Now OT") reads
 the view AttendanceReport for a 7-day window, for ALL employees, to update
 the rows of one date and shift.  AttendanceReport joins ATTEN to PayOEMP,
 ODPT, Shift, OUNIT and to this derived table:

     Left Join (Select T10.EffDate, T10.ECode, RateType from PayOWagesRate T10
                Inner Join (Select ECode, MAX(EffDate) EffDate
                            from PayOWagesRate Group By ECode) T12 ...)

 That inner aggregate has no WHERE clause, so the whole rate table is grouped
 on every reference, even though the query does not use RateType.  Index 2
 below is the cheap half of the fix (it makes that aggregate an index scan
 instead of a table scan); it was not measured -- creating it on the shared
 database was not permitted from here.  Run the timing block at the bottom
 before and after to see what it is worth on your data.

 Note also that the range ATTEN_PROCESS_BULK deletes is the FULL From..To
 range, but the 6-day rule looks back 6 days and reads ATTEN for those days.
 Processing a fortnight in one go is therefore correct only because the
 look-back is clamped to the pay period (PaySalaryPeriod.FromDate).
 Do not "optimise" by shortening the range to single days without checking
 that rule.

 Fix
 ---
 Indexes only.  No procedure changes, so nothing about the numbers changes.
================================================================================
*/
USE Smart_Eye_Jute_Purnasar_Winsome_Live;

-- what is already there
SELECT OBJECT_NAME(object_id) tbl, name idx
FROM sys.indexes
WHERE object_id IN (OBJECT_ID('ATTENDANCE'), OBJECT_ID('ATTEN'), OBJECT_ID('PayOWagesRate'))
  AND name IS NOT NULL
ORDER BY 1, 2;

------------------------------------------------------------------------
-- 1. ATTENDANCE : the big one, worth ~120 ms and 77,000 reads per call
------------------------------------------------------------------------
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_ATTENDANCE_WDate_WShift_Emp' AND object_id = OBJECT_ID('ATTENDANCE'))
CREATE NONCLUSTERED INDEX IX_ATTENDANCE_WDate_WShift_Emp
    ON ATTENDANCE (WDate, WShift, emp_code) INCLUDE (ID);

------------------------------------------------------------------------
-- 2. PayOWagesRate : for the MAX(EffDate) aggregate inside AttendanceReport
------------------------------------------------------------------------
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_PayOWagesRate_ECode_EffDate' AND object_id = OBJECT_ID('PayOWagesRate'))
CREATE NONCLUSTERED INDEX IX_PayOWagesRate_ECode_EffDate
    ON PayOWagesRate (ECode, EffDate) INCLUDE (RateType);

------------------------------------------------------------------------
-- 3. ATTEN : same two indexes as Perf_Indexes_WagesProcessing.sql.
--    Attn_Process filters ATTEN by WDate/WShift/work_type in ~10 statements,
--    so if the wages-processing indexes were never applied on this server,
--    apply that file too -- this screen needs them just as much.
------------------------------------------------------------------------
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_ATTEN_WDate_Type_Emp' AND object_id = OBJECT_ID('ATTEN'))
CREATE NONCLUSTERED INDEX IX_ATTEN_WDate_Type_Emp
    ON ATTEN (WDate, work_type, emp_code) INCLUDE (WShift, Work_HR, dept_code, ocp_code);

------------------------------------------------------------------------
-- timing block : run before and after, one shift, changes nothing (rollback)
------------------------------------------------------------------------
SET DATEFORMAT dmy;
DECLARE @t0 datetime2 = SYSDATETIME();
BEGIN TRAN;
EXEC Attn_Process '20260820', 'A1';          -- a date/shift that has attendance
ROLLBACK;
PRINT 'one call: ' + CAST(DATEDIFF(ms, @t0, SYSDATETIME()) AS varchar) + ' ms'
    + '  x number of (date, shift) pairs in the range';

-- slowest statements inside Attn_Process since the last cache flush
SELECT TOP 10
       CAST(qs.total_elapsed_time / 1000.0 / qs.execution_count AS decimal(10,1)) ms_per_exec,
       qs.total_logical_reads / qs.execution_count reads_per_exec,
       qs.execution_count,
       SUBSTRING(st.text, (qs.statement_start_offset / 2) + 1, 150) stmt
FROM sys.dm_exec_query_stats qs
CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) st
WHERE st.objectid = OBJECT_ID('Attn_Process')
ORDER BY qs.total_elapsed_time DESC;
