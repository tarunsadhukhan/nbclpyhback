/*
================================================================================
 SP_WagesProcessing performance indexes
================================================================================
 Problem
 -------
 SP_WagesProcessing took ~156 s for one fortnight (P20260802, 844 employees),
 burning 56.6 M logical reads. 85% of that was in two child procedures:

     SP_WagesProcessing_GetAtten_DUTY   67 s   26.5 M reads
     SP_WagesProcessing_GetAtten_OT     67 s   27.1 M reads

 Both build the PayWages rows with six correlated sub-queries over ATTEN per
 employee, e.g.

     (Select Top 1 Dept_Code From Atten A1
      Where A1.WDate <= @ToDate and A1.Work_Type = 'DUTY' and Work_HR > 0
        and A1.Emp_Code = T0.ECode
      Order By WDate Desc, Dept_Code Desc, Ocp_Code Desc)

 ATTEN holds 2,056,507 rows and had ONE index: the clustered PK on ID.
 Nothing on Emp_Code, nothing on WDate.  So every one of those sub-queries
 scanned the whole table -- roughly 844 employees x 6 sub-queries x 2 procs.
 The fallback sub-query above has no lower date bound at all, so it walked the
 entire attendance history each time.

 Fix
 ---
 Six indexes.  No procedure changes.  The sub-queries filter on Emp_Code by
 equality, so the leading key must be Emp_Code -- a WDate-leading index was
 tried first and bought nothing (156 s -> 154 s).

 Measured result (same machine, same period, warm)
 -------------------------------------------------
     total elapsed   156 s  ->  21-23 s     (~7x)
     logical reads   56.6 M ->  2.8-3.3 M   (~19x)

     SP_WagesProcessing_GetAtten_DUTY   67 s -> 1.5 s
     SP_WagesProcessing_GetAtten_OT     67 s -> 0.2 s

 Each index was verified to earn its keep: dropping the four smaller ones and
 keeping only the ATTEN pair pushed the total back up to 33 s.

 Notes before running on production
 ----------------------------------
 * MAXDOP 1 / SORT_IN_TEMPDB is used because the test server could not get a
   memory grant for a parallel build.  Drop those hints if yours has headroom;
   they only affect build time, not the finished index.
 * Check the server's memory before blaming the procedure again.  On the test
   box SQL Server had committed only 430 MB of 16 GB (working set 68 MB) because
   other applications had taken the RAM, so the query-workspace semaphore had a
   10 MB target and larger queries sat on RESOURCE_SEMAPHORE indefinitely.
   Worth confirming on production:

       SELECT (SELECT cntr_value/1024 FROM sys.dm_os_performance_counters
               WHERE counter_name = 'Total Server Memory (KB)')  total_mb,
              available_physical_memory_kb/1024                  os_free_mb,
              system_memory_state_desc
       FROM   sys.dm_os_sys_memory;

   If Total Server Memory is far below the box's RAM, set a sane
   `max server memory` and stop other software competing for it.
 * The ATTEN build is the slow one (2 M rows).  Run it in a maintenance window.
   Developer/Enterprise edition can add WITH (ONLINE = ON) to avoid blocking.
 * Extra write cost is small: the mass UPDATEs in SP_WagesProcessing_Daily and
   SP_WagesProcessing_GetAtten_OT set the *_Amt columns, which are not keys of
   any index below.  Only LayOff_HR is both updated and indexed, and that
   update touches ~6 k rows per run.
 * Results are unaffected.  Verified two ways on P20260802:
     - two runs compared row by row, 844 rows x 148 columns, zero differences
       (timestamp columns excluded);
     - every `Top 1 ...` sub-query in GetAtten_DUTY/_OT projects a column that
       is itself in that sub-query's ORDER BY list, so the pick is deterministic
       regardless of access path, and the SUM() sub-queries are over
       numeric(18,2) -- exact, so summation order does not matter either.
   Still re-run one closed period and compare before trusting it on production.
================================================================================
*/

SET NOCOUNT ON;

-- ATTEN: the correlated sub-queries in GetAtten_DUTY / GetAtten_OT.
-- Emp_Code and Work_Type are equality predicates, WDate is the range/ordering
-- column, and the INCLUDE list makes all six sub-queries covering.
CREATE NONCLUSTERED INDEX IX_ATTEN_Emp_Type_WDate
    ON dbo.ATTEN (Emp_Code, Work_Type, WDate DESC)
    INCLUDE (Work_HR, Night_HR, LayOff_HR, Dept_Code, Ocp_Code, WShift)
    WITH (MAXDOP = 1, SORT_IN_TEMPDB = ON);

-- ATTEN: the "which employees worked this fortnight" scans, e.g.
--   Select Emp_Code From ATTEN Where WDate between .. and Work_Type='DUTY' Group by Emp_Code
CREATE NONCLUSTERED INDEX IX_ATTEN_WDate_Type_Emp
    ON dbo.ATTEN (WDate, Work_Type, Emp_Code)
    INCLUDE (Work_HR, Night_HR, LayOff_HR)
    WITH (MAXDOP = 1, SORT_IN_TEMPDB = ON);

-- PayWages was a heap with zero indexes (133 k rows, 1392-byte rows, 26 k pages).
-- Every one of the ~160 reads/updates across the procedure tree scanned all of it.
CREATE NONCLUSTERED INDEX IX_PayWages_PCode_Type_ECode
    ON dbo.PayWages (PCode, PaySlipType, ECode);

CREATE NONCLUSTERED INDEX IX_PayWages_EDate_ECode
    ON dbo.PayWages (EDate, ECode, PaySlipType);

-- PayOWagesRate / PayODARate: the PKs lead with CompCode, Location, UnitCode,
-- so the per-employee "Top 1 ... Order By EffDate Desc" lookups could not seek.
CREATE NONCLUSTERED INDEX IX_PayOWagesRate_ECode_EffDate
    ON dbo.PayOWagesRate (ECode, EffDate DESC, DocEntry DESC);

CREATE NONCLUSTERED INDEX IX_PayODARate_ECode_EffDate
    ON dbo.PayODARate (ECode, EffDate DESC, DocEntry DESC);


/* ---------------------------------------------------------------------------
   Rollback
   ---------------------------------------------------------------------------
DROP INDEX IX_ATTEN_Emp_Type_WDate           ON dbo.ATTEN;
DROP INDEX IX_ATTEN_WDate_Type_Emp           ON dbo.ATTEN;
DROP INDEX IX_PayWages_PCode_Type_ECode      ON dbo.PayWages;
DROP INDEX IX_PayWages_EDate_ECode           ON dbo.PayWages;
DROP INDEX IX_PayOWagesRate_ECode_EffDate    ON dbo.PayOWagesRate;
DROP INDEX IX_PayODARate_ECode_EffDate       ON dbo.PayODARate;
--------------------------------------------------------------------------- */


/* ---------------------------------------------------------------------------
   How the numbers above were taken -- re-run this to profile your own server.
   ---------------------------------------------------------------------------
SET DATEFORMAT dmy;
DBCC FREEPROCCACHE WITH NO_INFOMSGS;      -- clears the stats below; dev boxes only
BEGIN TRAN;
EXEC SP_WagesProcessing 'WIL','Factory','01','P20260802','16/08/2026','31/08/2026',0;
ROLLBACK;

SELECT OBJECT_NAME(object_id)      proc_name,
       total_elapsed_time / 1000   ms_total,
       total_worker_time  / 1000   ms_cpu,
       total_logical_reads         reads_
FROM   sys.dm_exec_procedure_stats
WHERE  database_id = DB_ID()
ORDER  BY total_elapsed_time DESC;
--------------------------------------------------------------------------- */
