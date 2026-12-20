# 01-probe.ps1 - inventory tooling + inspect both SQL Servers. Read-only, changes nothing.
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $root '_common.ps1')
$logDir = Join-Path $root 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
Start-Transcript -Path (Join-Path $logDir '01-probe.log') -Force | Out-Null

$cfg = Join-Path $root 'config.local.ps1'
if (Test-Path $cfg) { . $cfg; Write-Host "Loaded config.local.ps1" }
if (-not $SRC_SERVER) { $SRC_SERVER = '3.109.237.102,7070' }
if (-not $DST_SERVER) { $DST_SERVER = 'localhost,1433' }
if (-not $DB)         { $DB = 'Smart_Eye_Jute_Purnasar_Winsome_Live' }

Write-Host "================ ENVIRONMENT ================"
Write-Host ("PowerShell : " + $PSVersionTable.PSVersion)
Write-Host ("OS         : " + (Get-CimInstance Win32_OperatingSystem).Caption)
Write-Host ("User       : " + $env:USERNAME)
Write-Host ("Date       : " + (Get-Date))

Write-Host ""
Write-Host "================ TOOLING ================"
foreach ($t in @('sqlcmd','bcp','dotnet','sqlpackage')) {
    $c = Get-Command $t -ErrorAction SilentlyContinue
    if ($c) { Write-Host ("{0,-12} FOUND  {1}" -f $t, $c.Source) } else { Write-Host ("{0,-12} not on PATH" -f $t) }
}
Write-Host ""
Write-Host "SqlPackage candidates:"
$sp = Find-SqlPackage
if ($sp) { $sp | Format-Table -AutoSize | Out-String -Width 300 | Write-Host } else { Write-Host "  NONE FOUND" }

Write-Host ""
Write-Host "PowerShell modules:"
foreach ($m in @('SqlServer','dbatools','SQLPS')) {
    $mm = Get-Module -ListAvailable -Name $m -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($mm) { Write-Host ("  {0,-10} {1}" -f $m, $mm.Version) } else { Write-Host ("  {0,-10} not installed" -f $m) }
}

Write-Host ""
Write-Host "Local SQL Server services:"
Get-Service -Name 'MSSQL*' -ErrorAction SilentlyContinue | Select-Object Name,Status,DisplayName | Format-Table -AutoSize | Out-String -Width 300 | Write-Host

# ---------------- source ----------------
if ($SRC_USER -and $SRC_PASS) {
    $srcCred = New-Object System.Management.Automation.PSCredential($SRC_USER, (ConvertTo-SecureString $SRC_PASS -AsPlainText -Force))
    Write-Host "Using source login '$SRC_USER' from config.local.ps1"
} else {
    $srcCred = Read-ServerCred -Label "SOURCE $SRC_SERVER"
}
Write-Host ""
Write-Host "================ SOURCE $SRC_SERVER ================"
try {
    $cs = Get-ConnStr -Server $SRC_SERVER -Database $DB -Cred $srcCred
    Show-Table (Invoke-Sql $cs "SELECT @@VERSION AS version") 'source @@VERSION'
    Show-Table (Invoke-Sql $cs "SELECT SERVERPROPERTY('ProductVersion') AS product_version, SERVERPROPERTY('ProductLevel') AS lvl, SERVERPROPERTY('Edition') AS edition, DB_NAME() AS db, (SELECT compatibility_level FROM sys.databases WHERE name=DB_NAME()) AS compat, (SELECT collation_name FROM sys.databases WHERE name=DB_NAME()) AS collation") 'source properties'
    Show-Table (Invoke-Sql $cs "SELECT name, type_desc, CAST(size*8.0/1024 AS decimal(12,1)) AS size_mb, physical_name FROM sys.database_files") 'source files'
    Show-Table (Invoke-Sql $cs "SELECT type_desc, COUNT(*) AS cnt FROM sys.objects WHERE is_ms_shipped=0 GROUP BY type_desc ORDER BY type_desc") 'source object counts'
    Show-Table (Invoke-Sql $cs @"
SELECT
 (SELECT COUNT(*) FROM sys.indexes i JOIN sys.objects o ON o.object_id=i.object_id WHERE o.is_ms_shipped=0 AND i.index_id>0) AS indexes_all,
 (SELECT COUNT(*) FROM sys.triggers WHERE is_ms_shipped=0) AS triggers_all,
 (SELECT COUNT(*) FROM sys.schemas WHERE schema_id BETWEEN 5 AND 16000) AS user_schemas,
 (SELECT COUNT(*) FROM sys.types WHERE is_user_defined=1) AS user_types,
 (SELECT COUNT(*) FROM sys.database_principals WHERE type IN ('S','U','G') AND principal_id>4) AS db_users,
 (SELECT COUNT(*) FROM sys.assemblies WHERE is_user_defined=1) AS clr_assemblies,
 (SELECT COUNT(*) FROM sys.fulltext_indexes) AS fulltext_indexes,
 (SELECT COUNT(*) FROM sys.columns WHERE is_filestream=1) AS filestream_cols,
 (SELECT COUNT(*) FROM sys.xml_schema_collections WHERE schema_id<>4) AS xml_schema_colls,
 (SELECT COUNT(*) FROM sys.partition_schemes) AS partition_schemes,
 (SELECT COUNT(*) FROM sys.tables t WHERE t.temporal_type<>0) AS temporal_tables
"@) 'source feature scan (BACPAC risk indicators)'
    Show-Table (Invoke-Sql $cs "SELECT TOP 25 SCHEMA_NAME(t.schema_id)+'.'+t.name AS tbl, SUM(p.rows) AS rows FROM sys.tables t JOIN sys.partitions p ON p.object_id=t.object_id AND p.index_id IN (0,1) GROUP BY t.schema_id,t.name ORDER BY SUM(p.rows) DESC") 'source top 25 tables by rows'
    Show-Table (Invoke-Sql $cs "SELECT COUNT(*) AS total_tables, SUM(r) AS total_rows FROM (SELECT SUM(p.rows) AS r FROM sys.tables t JOIN sys.partitions p ON p.object_id=t.object_id AND p.index_id IN (0,1) GROUP BY t.object_id) x") 'source totals'
    Show-Table (Invoke-Sql $cs "SELECT SCHEMA_NAME(t.schema_id)+'.'+t.name AS heap_table FROM sys.tables t WHERE NOT EXISTS (SELECT 1 FROM sys.indexes i WHERE i.object_id=t.object_id AND i.index_id=1)") 'source heap tables (no clustered index)'
    $srcOK = $true
} catch {
    Write-Host "SOURCE CONNECTION FAILED: $($_.Exception.Message)"
    $srcOK = $false
}

# ---------------- destination ----------------
Write-Host ""
if ($DST_INTEGRATED -eq $null) {
    $useWin = Read-Host "Use Windows Authentication for $DST_SERVER ? (Y/n)"
    $DST_INTEGRATED = -not ($useWin -match '^[Nn]')
}
if ($DST_INTEGRATED) {
    Write-Host "Target auth: Windows Authentication"
    $dcs = Get-ConnStr -Server $DST_SERVER -Database 'master' -Integrated
} else {
    Write-Host "Target auth: SQL login '$DST_USER'"
    $dstCred = New-Object System.Management.Automation.PSCredential($DST_USER, (ConvertTo-SecureString $DST_PASS -AsPlainText -Force))
    $dcs = Get-ConnStr -Server $DST_SERVER -Database 'master' -Cred $dstCred
}
# If Windows auth fails on the target, retry with the SQL login
try { [void](Invoke-Sql $dcs "SELECT 1") } catch {
    Write-Host "Target connect failed with first method: $($_.Exception.Message)"
    if ($DST_INTEGRATED -and $DST_USER -and $DST_PASS) {
        Write-Host "Retrying target with SQL login '$DST_USER'..."
        $dstCred = New-Object System.Management.Automation.PSCredential($DST_USER, (ConvertTo-SecureString $DST_PASS -AsPlainText -Force))
        $dcs = Get-ConnStr -Server $DST_SERVER -Database 'master' -Cred $dstCred
        $DST_INTEGRATED = $false
    }
}
Write-Host ""
Write-Host "================ TARGET $DST_SERVER ================"
try {
    Show-Table (Invoke-Sql $dcs "SELECT @@VERSION AS version") 'target @@VERSION'
    Show-Table (Invoke-Sql $dcs "SELECT SERVERPROPERTY('ProductVersion') AS product_version, SERVERPROPERTY('Edition') AS edition, SERVERPROPERTY('Collation') AS server_collation, IS_SRVROLEMEMBER('sysadmin') AS is_sysadmin") 'target properties'
    Show-Table (Invoke-Sql $dcs "SELECT name, state_desc, recovery_model_desc, collation_name FROM sys.databases ORDER BY database_id") 'target databases'
    Show-Table (Invoke-Sql $dcs "SELECT SERVERPROPERTY('InstanceDefaultDataPath') AS data_path, SERVERPROPERTY('InstanceDefaultLogPath') AS log_path") 'target default paths'
} catch {
    Write-Host "TARGET CONNECTION FAILED: $($_.Exception.Message)"
}

Write-Host ""
Write-Host "Free space on drives:"
Get-PSDrive -PSProvider FileSystem | Select-Object Name,@{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}},@{n='UsedGB';e={[math]::Round($_.Used/1GB,1)}} | Format-Table -AutoSize | Out-String -Width 200 | Write-Host

Write-Host ""
Write-Host "================ PROBE COMPLETE ================"
Stop-Transcript | Out-Null
Write-Host "Log written to: $(Join-Path $logDir '01-probe.log')"
