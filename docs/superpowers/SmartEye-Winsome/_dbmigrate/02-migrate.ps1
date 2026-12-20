# 02-migrate.ps1 - migrate one database from the remote server to localhost via BACPAC.
#   -Database <name>   which database (default: $DB from config.local.ps1)
#   -SkipExport        reuse an existing .bacpac in out\
#   -ExportOnly        stop after the export; nothing local is touched
param([string]$Database, [switch]$SkipExport, [switch]$ExportOnly)

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $root '_common.ps1')
. (Join-Path $root '_repair.ps1')
$cfg = Join-Path $root 'config.local.ps1'
if (Test-Path $cfg) { . $cfg } else { throw "config.local.ps1 is missing" }
if ($Database) { $DB = $Database }

$logDir  = Join-Path $root 'logs'
$outDir  = Join-Path $root 'out'
$toolDir = Join-Path $root 'tools'
foreach ($d in @($logDir,$outDir,$toolDir)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
Start-Transcript -Path (Join-Path $logDir "migrate-$DB-$stamp.log") -Force | Out-Null

$bacpac   = Join-Path $outDir "$DB.bacpac"
$repaired = Join-Path $outDir "$DB.repaired.bacpac"

Write-Host "=========================================================="
Write-Host " DATABASE : $DB"
Write-Host " SOURCE   : $SRC_SERVER  (login $SRC_USER)"
Write-Host " TARGET   : $DST_SERVER  (Windows Authentication)"
Write-Host " START    : $(Get-Date)"
Write-Host "=========================================================="

$srcCS = "Server=$SRC_SERVER;Initial Catalog=$DB;User ID=$SRC_USER;Password=$SRC_PASS;TrustServerCertificate=True;Encrypt=False;Connect Timeout=60"
if ($DST_INTEGRATED) {
    $dstMasterCS = "Server=$DST_SERVER;Initial Catalog=master;Integrated Security=True;TrustServerCertificate=True;Encrypt=False;Connect Timeout=60"
    $dstDbCS     = "Server=$DST_SERVER;Initial Catalog=$DB;Integrated Security=True;TrustServerCertificate=True;Encrypt=False;Connect Timeout=60"
} else {
    $dstMasterCS = "Server=$DST_SERVER;Initial Catalog=master;User ID=$DST_USER;Password=$DST_PASS;TrustServerCertificate=True;Encrypt=False;Connect Timeout=60"
    $dstDbCS     = "Server=$DST_SERVER;Initial Catalog=$DB;User ID=$DST_USER;Password=$DST_PASS;TrustServerCertificate=True;Encrypt=False;Connect Timeout=60"
}

# ---------------- STEP 0: pre-flight ----------------
Write-Host ""
Write-Host "### STEP 0 - pre-flight"
try {
    $v = Invoke-Sql $srcCS "SELECT SERVERPROPERTY('ProductVersion') AS v, DB_NAME() AS db"
    Write-Host ("  source OK : SQL " + $v.Rows[0]['v'] + " / " + $v.Rows[0]['db'])
} catch { Write-Host "  SOURCE UNREACHABLE: $($_.Exception.Message)"; Stop-Transcript | Out-Null; exit 1 }
try {
    $v = Invoke-Sql $dstMasterCS "SELECT SERVERPROPERTY('ProductVersion') AS v, IS_SRVROLEMEMBER('sysadmin') AS sa"
    Write-Host ("  target OK : SQL " + $v.Rows[0]['v'] + " / sysadmin=" + $v.Rows[0]['sa'])
    if ([int]$v.Rows[0]['sa'] -ne 1) { Write-Host "  WARNING: not sysadmin on target - drop/create may fail" }
} catch { Write-Host "  TARGET UNREACHABLE: $($_.Exception.Message)"; Stop-Transcript | Out-Null; exit 1 }
$sz = Invoke-Sql $srcCS "SELECT CAST(SUM(size)*8.0/1024 AS decimal(12,1)) AS mb FROM sys.database_files WHERE type=0"
Write-Host ("  source data size : " + $sz.Rows[0]['mb'] + " MB")
Write-Host ("  free on drive " + $root.Substring(0,1) + "  : " + [math]::Round((Get-PSDrive -Name ($root.Substring(0,1))).Free/1MB,0) + " MB")

$spExe = Ensure-SqlPackage -ToolRoot $toolDir
if (-not $spExe) { Write-Host "Cannot continue without SqlPackage."; Stop-Transcript | Out-Null; exit 1 }

Write-Host ""
Write-Host "### STEP 0b - SqlPackage argument self-test"
$null = Invoke-SqlPackage -Exe $spExe -SpArgs @("/version:True") -Label "SqlPackage /version"
if ($script:LastSpOutput -match 'Help for command actions') {
    Write-Host "  SELF-TEST FAILED: arguments are not reaching SqlPackage. Aborting."
    Stop-Transcript | Out-Null; exit 9
}
Write-Host "  SELF-TEST PASSED"

# ---------------- STEP 1: export ----------------
if ($SkipExport -and (Test-Path $bacpac)) {
    Write-Host ""
    Write-Host ("### STEP 1 - export SKIPPED, reusing " + [math]::Round((Get-Item $bacpac).Length/1MB,1) + " MB package")
} else {
    Write-Host ""
    Write-Host "### STEP 1 - export BACPAC from source"
    if (Test-Path $bacpac) { Remove-Item $bacpac -Force }
    $exportArgs = @(
        "/Action:Export",
        "/SourceConnectionString:$srcCS",
        "/TargetFile:$bacpac",
        "/DiagnosticsFile:$(Join-Path $logDir "export-$DB-$stamp.log")",
        "/p:VerifyExtraction=False",
        "/p:CommandTimeout=0",
        "/p:LongRunningCommandTimeout=0"
    )
    $rc = Invoke-SqlPackage -Exe $spExe -SpArgs $exportArgs -Label "SqlPackage Export"
    if ($rc -ne 0 -or -not (Test-Path $bacpac)) {
        Write-Host "  retrying export with a minimal argument set"
        if (Test-Path $bacpac) { Remove-Item $bacpac -Force }
        $rc = Invoke-SqlPackage -Exe $spExe -SpArgs @("/Action:Export","/SourceConnectionString:$srcCS","/TargetFile:$bacpac","/p:VerifyExtraction=False") -Label "SqlPackage Export (retry)"
    }
    if ($rc -ne 0 -or -not (Test-Path $bacpac)) {
        Write-Host ""
        Write-Host "EXPORT FAILED. Nothing on the target was touched."
        Stop-Transcript | Out-Null; exit 2
    }
    Write-Host ("  exported " + [math]::Round((Get-Item $bacpac).Length/1MB,1) + " MB")
}
if ($ExportOnly) { Write-Host "ExportOnly - stopping here."; Stop-Transcript | Out-Null; exit 0 }

# ---------------- STEP 1b: repair undeployable elements ----------------
Write-Host ""
Write-Host "### STEP 1b - check package for undeployable elements"
$undeployUsers = @(Get-UndeployableUsers -Path $bacpac)
$importFile = $bacpac
if ($undeployUsers.Count -gt 0) {
    Write-Host ("  package carries login-bound users BACPAC cannot deploy: " + ($undeployUsers -join ', '))
    if (Test-Path $repaired) {
        Write-Host "  reusing existing repaired package"
    } else {
        $null = Repair-Bacpac -InPath $bacpac -OutPath $repaired
        if (-not (Test-Path $repaired)) { Write-Host "  REPAIR FAILED"; Stop-Transcript | Out-Null; exit 4 }
        Write-Host ("  repaired package: " + [math]::Round((Get-Item $repaired).Length/1MB,1) + " MB")
    }
    $importFile = $repaired
} else {
    Write-Host "  none - package imports as-is"
}

# ---------------- STEP 2: drop target ----------------
Write-Host ""
Write-Host "### STEP 2 - drop existing target database"
$exists = Invoke-Sql $dstMasterCS "SELECT COUNT(*) AS c FROM sys.databases WHERE name='$DB'"
if ([int]$exists.Rows[0]['c'] -gt 0) {
    [void](Invoke-Sql $dstMasterCS "ALTER DATABASE [$DB] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;" 600)
    [void](Invoke-Sql $dstMasterCS "DROP DATABASE [$DB];" 600)
    Write-Host "  dropped."
} else { Write-Host "  did not exist - nothing to drop" }

# ---------------- STEP 2b: logins the package cannot carry ----------------
if ($undeployUsers.Count -gt 0) {
    Write-Host ""
    Write-Host "### STEP 2b - ensure server logins exist"
    foreach ($n in $undeployUsers) {
        $c = Invoke-Sql $dstMasterCS "SELECT COUNT(*) AS c FROM sys.server_principals WHERE name = '$($n -replace "'","''")'"
        if ([int]$c.Rows[0]['c'] -gt 0) { Write-Host "  login [$n] already exists"; continue }
        if ($n -ieq $SRC_USER) { $pw = $SRC_PASS; $note = "(same password as the source $SRC_USER login)" }
        else { $pw = New-RandomPassword -Length 20; $note = "generated password: $pw   <-- CHANGE THIS" }
        try {
            [void](Invoke-Sql $dstMasterCS "CREATE LOGIN [$n] WITH PASSWORD = '$($pw -replace "'","''")', CHECK_POLICY = OFF, DEFAULT_DATABASE = [master];")
            Write-Host "  created login [$n] $note"
        } catch { Write-Host "  could not create login [$n]: $($_.Exception.Message)" }
    }
}

# ---------------- STEP 3: import ----------------
Write-Host ""
Write-Host "### STEP 3 - import package into target"
$importArgs = @(
    "/Action:Import",
    "/SourceFile:$importFile",
    "/TargetConnectionString:$dstDbCS",
    "/DiagnosticsFile:$(Join-Path $logDir "import-$DB-$stamp.log")",
    "/p:CommandTimeout=0",
    "/p:LongRunningCommandTimeout=0",
    "/p:DisableIndexesForDataPhase=True"
)
$rc = Invoke-SqlPackage -Exe $spExe -SpArgs $importArgs -Label "SqlPackage Import"
if ($rc -ne 0) {
    Write-Host "  retrying import with a minimal argument set"
    $e2 = Invoke-Sql $dstMasterCS "SELECT COUNT(*) AS c FROM sys.databases WHERE name='$DB'"
    if ([int]$e2.Rows[0]['c'] -gt 0) {
        [void](Invoke-Sql $dstMasterCS "ALTER DATABASE [$DB] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;" 600)
        [void](Invoke-Sql $dstMasterCS "DROP DATABASE [$DB];" 600)
    }
    $rc = Invoke-SqlPackage -Exe $spExe -SpArgs @("/Action:Import","/SourceFile:$importFile","/TargetConnectionString:$dstDbCS") -Label "SqlPackage Import (retry)"
}
if ($rc -ne 0) { Write-Host ""; Write-Host "IMPORT FAILED."; Stop-Transcript | Out-Null; exit 3 }

# ---------------- STEP 4: post-import ----------------
Write-Host ""
Write-Host "### STEP 4 - post-import fixes"
$srcCompat = (Invoke-Sql $srcCS "SELECT compatibility_level c FROM sys.databases WHERE name=DB_NAME()").Rows[0]['c']
$maxCompat = (Invoke-Sql $dstMasterCS "SELECT compatibility_level c FROM sys.databases WHERE name='master'").Rows[0]['c']
if ([int]$srcCompat -le [int]$maxCompat) {
    [void](Invoke-Sql $dstMasterCS "ALTER DATABASE [$DB] SET COMPATIBILITY_LEVEL = $srcCompat;")
    Write-Host "  compatibility_level set to $srcCompat (matching source)"
} else { Write-Host "  source compat $srcCompat exceeds target max $maxCompat - left at default" }
[void](Invoke-Sql $dstMasterCS "ALTER DATABASE [$DB] SET RECOVERY SIMPLE;")
Write-Host "  recovery model SIMPLE"

if ($undeployUsers.Count -gt 0) {
    Write-Host ""
    Write-Host "  recreating the users stripped from the package:"
    foreach ($n in $undeployUsers) {
        try {
            $u = Invoke-Sql $dstDbCS "SELECT COUNT(*) AS c FROM sys.database_principals WHERE name = '$($n -replace "'","''")'"
            if ([int]$u.Rows[0]['c'] -eq 0) { [void](Invoke-Sql $dstDbCS "CREATE USER [$n] FOR LOGIN [$n];"); Write-Host "    created user [$n]" }
            else { Write-Host "    user [$n] already present" }
            [void](Invoke-Sql $dstDbCS "ALTER ROLE [db_owner] ADD MEMBER [$n];")
            Write-Host "    [$n] added to db_owner"
        } catch { Write-Host "    could not set up [$n]: $($_.Exception.Message)" }
    }
}

Write-Host ""
Write-Host "  remapping any orphaned database users:"
$orphans = Invoke-Sql $dstDbCS "SELECT dp.name AS u FROM sys.database_principals dp JOIN sys.server_principals sp ON sp.name = dp.name WHERE dp.type IN ('S','U','G') AND dp.principal_id > 4 AND dp.authentication_type <> 0"
foreach ($r in $orphans.Rows) {
    $u = $r['u']
    try { [void](Invoke-Sql $dstDbCS "ALTER USER [$u] WITH LOGIN = [$u];"); Write-Host "    remapped [$u]" } catch { Write-Host "    could not remap [$u]" }
}

Write-Host ""
Write-Host "  reseeding identity columns from actual data:"
$idt = Invoke-Sql $dstDbCS "SELECT QUOTENAME(SCHEMA_NAME(t.schema_id))+'.'+QUOTENAME(t.name) AS tbl, c.name AS col FROM sys.identity_columns c JOIN sys.tables t ON t.object_id=c.object_id"
$reseeded = 0
foreach ($r in $idt.Rows) {
    $t = $r['tbl']; $c = $r['col']
    try {
        $mx = Invoke-Sql $dstDbCS "SELECT ISNULL(MAX([$c]),0) AS m FROM $t" 600
        [void](Invoke-Sql $dstDbCS "DBCC CHECKIDENT ('$t', RESEED, $($mx.Rows[0]['m'])) WITH NO_INFOMSGS;" 600)
        $reseeded++
    } catch { Write-Host "    reseed failed for $t.$c : $($_.Exception.Message)" }
}
Write-Host "    reseeded $reseeded identity column(s)"

Write-Host ""
Write-Host "  updating statistics"
try { [void](Invoke-Sql $dstDbCS "EXEC sp_updatestats;" 3600); Write-Host "    done" } catch { Write-Host "    sp_updatestats failed: $($_.Exception.Message)" }

Write-Host ""
Write-Host "=========================================================="
Write-Host " $DB MIGRATED  $(Get-Date)"
Write-Host " Verify with:  .\03-verify.ps1 -Database $DB"
Write-Host "=========================================================="
Stop-Transcript | Out-Null
