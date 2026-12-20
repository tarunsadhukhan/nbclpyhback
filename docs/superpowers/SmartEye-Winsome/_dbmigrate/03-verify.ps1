# 03-verify.ps1 - compare source vs migrated target. Read-only.
param([string]$Database)
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $root '_common.ps1')
. (Join-Path $root 'config.local.ps1')
if ($Database) { $DB = $Database }

$logDir = Join-Path $root 'logs'; $outDir = Join-Path $root 'out'
foreach ($d in @($logDir,$outDir)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }
Start-Transcript -Path (Join-Path $logDir "verify-$DB.log") -Force | Out-Null

$srcCS = "Server=$SRC_SERVER;Initial Catalog=$DB;User ID=$SRC_USER;Password=$SRC_PASS;TrustServerCertificate=True;Encrypt=False;Connect Timeout=60"
if ($DST_INTEGRATED) { $dstCS = "Server=$DST_SERVER;Initial Catalog=$DB;Integrated Security=True;TrustServerCertificate=True;Encrypt=False;Connect Timeout=60" }
else { $dstCS = "Server=$DST_SERVER;Initial Catalog=$DB;User ID=$DST_USER;Password=$DST_PASS;TrustServerCertificate=True;Encrypt=False;Connect Timeout=60" }

$inventoryQ = @"
SELECT kind, name FROM (
  SELECT o.type_desc COLLATE DATABASE_DEFAULT AS kind,
         (SCHEMA_NAME(o.schema_id)+'.'+o.name) COLLATE DATABASE_DEFAULT AS name
    FROM sys.objects o WHERE o.is_ms_shipped=0 AND o.type<>'IT'
  UNION ALL
  SELECT 'INDEX', (SCHEMA_NAME(t.schema_id)+'.'+t.name+'.'+i.name) COLLATE DATABASE_DEFAULT
    FROM sys.indexes i JOIN sys.tables t ON t.object_id=i.object_id
   WHERE i.name IS NOT NULL AND t.is_ms_shipped=0
  UNION ALL
  SELECT 'COLUMN', (SCHEMA_NAME(t.schema_id)+'.'+t.name+'.'+c.name) COLLATE DATABASE_DEFAULT
    FROM sys.columns c JOIN sys.tables t ON t.object_id=c.object_id WHERE t.is_ms_shipped=0
  UNION ALL
  SELECT 'USERTYPE', ('.'+name) COLLATE DATABASE_DEFAULT FROM sys.types WHERE is_user_defined=1
  UNION ALL
  SELECT 'SCHEMA', ('.'+name) COLLATE DATABASE_DEFAULT FROM sys.schemas WHERE schema_id BETWEEN 5 AND 16000
) x
"@

$rowsQ = @"
SELECT (SCHEMA_NAME(t.schema_id)+'.'+t.name) COLLATE DATABASE_DEFAULT AS tbl, SUM(p.rows) AS rws
  FROM sys.tables t JOIN sys.partitions p ON p.object_id=t.object_id AND p.index_id IN (0,1)
 WHERE t.is_ms_shipped=0
 GROUP BY t.schema_id, t.name
"@

Write-Host "Collecting inventory from SOURCE..."
$si = Invoke-Sql $srcCS $inventoryQ 600
$sr = Invoke-Sql $srcCS $rowsQ 600
Write-Host "Collecting inventory from TARGET..."
$ti = Invoke-Sql $dstCS $inventoryQ 600
$tr = Invoke-Sql $dstCS $rowsQ 600

function ToSet($dt) {
    $h = @{}
    foreach ($r in $dt.Rows) { $h[("{0}|{1}" -f $r['kind'], $r['name'])] = $true }
    return $h
}
$S = ToSet $si; $T = ToSet $ti

Write-Host ""
Write-Host "================ OBJECT COUNTS ================"
$kinds = ($si.Rows | ForEach-Object { $_['kind'] }) + ($ti.Rows | ForEach-Object { $_['kind'] }) | Sort-Object -Unique
$summary = foreach ($k in $kinds) {
    $s = @($si.Rows | Where-Object { $_['kind'] -eq $k }).Count
    $t = @($ti.Rows | Where-Object { $_['kind'] -eq $k }).Count
    [pscustomobject]@{ Kind=$k; Source=$s; Target=$t; Delta=($t-$s); Status=$(if($s -eq $t){'OK'}else{'** MISMATCH **'}) }
}
$summary | Format-Table -AutoSize | Out-String -Width 200 | Write-Host
$summary | Export-Csv (Join-Path $outDir "verify-$DB-summary.csv") -NoTypeInformation

$missing = @($S.Keys | Where-Object { -not $T.ContainsKey($_) } | Sort-Object)
$extra   = @($T.Keys | Where-Object { -not $S.ContainsKey($_) } | Sort-Object)

Write-Host ""
Write-Host "================ MISSING IN TARGET ($($missing.Count)) ================"
$missing | Select-Object -First 100 | ForEach-Object { Write-Host "  $_" }
if ($missing.Count -gt 100) { Write-Host "  ... $($missing.Count - 100) more (see verify-missing.csv)" }
$missing | ForEach-Object { [pscustomobject]@{ Kind=$_.Split('|')[0]; Name=$_.Split('|')[1] } } | Export-Csv (Join-Path $outDir "verify-$DB-missing.csv") -NoTypeInformation

Write-Host ""
Write-Host "================ EXTRA IN TARGET ($($extra.Count)) ================"
$extra | Select-Object -First 50 | ForEach-Object { Write-Host "  $_" }
$extra | ForEach-Object { [pscustomobject]@{ Kind=$_.Split('|')[0]; Name=$_.Split('|')[1] } } | Export-Csv (Join-Path $outDir "verify-$DB-extra.csv") -NoTypeInformation

Write-Host ""
Write-Host "================ ROW COUNTS ================"
$srcRows = @{}; foreach ($r in $sr.Rows) { $srcRows[[string]$r['tbl']] = [long]$r['rws'] }
$tgtRows = @{}; foreach ($r in $tr.Rows) { $tgtRows[[string]$r['tbl']] = [long]$r['rws'] }
$diffs = foreach ($t in ($srcRows.Keys | Sort-Object)) {
    $tv = if ($tgtRows.ContainsKey($t)) { $tgtRows[$t] } else { -1 }
    [pscustomobject]@{ Table=$t; Source=$srcRows[$t]; Target=$tv; Delta=($tv - $srcRows[$t]) }
}
$bad = @($diffs | Where-Object { $_.Delta -ne 0 })
Write-Host ("  tables compared : " + $diffs.Count)
Write-Host ("  total src rows  : " + (($diffs | Measure-Object Source -Sum).Sum))
Write-Host ("  total tgt rows  : " + (($diffs | Measure-Object Target -Sum).Sum))
Write-Host ("  tables differing: " + $bad.Count)
if ($bad.Count -gt 0) { $bad | Select-Object -First 60 | Format-Table -AutoSize | Out-String -Width 200 | Write-Host }
$diffs | Export-Csv (Join-Path $outDir "verify-$DB-rowcounts.csv") -NoTypeInformation

Write-Host ""
Write-Host "================ VERDICT ================"
if ($missing.Count -eq 0 -and $bad.Count -eq 0) { Write-Host "  PASS - schema and row counts match." }
else { Write-Host "  REVIEW NEEDED - $($missing.Count) missing objects, $($bad.Count) row-count mismatches." }
Stop-Transcript | Out-Null
