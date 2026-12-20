# _common.ps1 - shared helpers for the SQL Server migration scripts
$ErrorActionPreference = 'Continue'

function Get-ConnStr {
    param(
        [string]$Server,
        [string]$Database = 'master',
        [System.Management.Automation.PSCredential]$Cred,
        [switch]$Integrated
    )
    if ($Integrated) {
        return "Server=$Server;Database=$Database;Integrated Security=True;TrustServerCertificate=True;Encrypt=False;Connect Timeout=30"
    }
    $u = $Cred.UserName
    $p = $Cred.GetNetworkCredential().Password
    return "Server=$Server;Database=$Database;User ID=$u;Password=$p;TrustServerCertificate=True;Encrypt=False;Connect Timeout=30"
}

function Invoke-Sql {
    param(
        [string]$ConnStr,
        [string]$Query,
        [int]$Timeout = 300
    )
    $cn = New-Object System.Data.SqlClient.SqlConnection($ConnStr)
    $cn.Open()
    try {
        $cmd = $cn.CreateCommand()
        $cmd.CommandText = $Query
        $cmd.CommandTimeout = $Timeout
        $da = New-Object System.Data.SqlClient.SqlDataAdapter($cmd)
        $dt = New-Object System.Data.DataTable
        [void]$da.Fill($dt)
        return ,$dt
    } finally {
        $cn.Close()
        $cn.Dispose()
    }
}

function Show-Table {
    param($Dt, [string]$Title)
    Write-Host ""
    Write-Host "--- $Title ---"
    if ($Dt -eq $null -or $Dt.Rows.Count -eq 0) {
        Write-Host "(no rows)"
        return
    }
    $Dt | Format-Table -AutoSize | Out-String -Width 300 | Write-Host
}

function Find-SqlPackage {
    $cands = @()
    $cands += (Get-Command sqlpackage.exe -ErrorAction SilentlyContinue | ForEach-Object { $_.Source })
    $cands += "$env:USERPROFILE\.dotnet\tools\sqlpackage.exe"
    foreach ($pf in @($env:ProgramFiles, ${env:ProgramFiles(x86)})) {
        if (-not $pf) { continue }
        foreach ($v in @('170','160','150','140','130','120')) {
            $cands += (Join-Path $pf "Microsoft SQL Server\$v\DAC\bin\SqlPackage.exe")
        }
        $cands += (Get-ChildItem -Path (Join-Path $pf 'Microsoft SQL Server Management Studio*') -Filter 'SqlPackage.exe' -Recurse -Depth 8 -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
        $cands += (Get-ChildItem -Path (Join-Path $pf 'Microsoft Visual Studio') -Filter 'SqlPackage.exe' -Recurse -Depth 8 -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
        $cands += (Get-ChildItem -Path (Join-Path $pf 'Azure Data Studio') -Filter 'SqlPackage.exe' -Recurse -Depth 8 -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
    }
    $cands += (Get-ChildItem -Path "$env:USERPROFILE\.dacfx" -Filter 'SqlPackage.exe' -Recurse -Depth 8 -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
    $found = @()
    foreach ($c in $cands) {
        if ($c -and (Test-Path $c)) {
            $ver = (Get-Item $c).VersionInfo.ProductVersion
            $found += [pscustomobject]@{ Path = $c; Version = $ver }
        }
    }
    return ($found | Sort-Object Version -Descending | Group-Object Path | ForEach-Object { $_.Group[0] })
}

function Read-ServerCred {
    param([string]$Label, [string]$DefaultUser = 'sa')
    Write-Host ""
    Write-Host "== Credentials for $Label =="
    $u = Read-Host "  SQL login (blank = $DefaultUser)"
    if ([string]::IsNullOrWhiteSpace($u)) { $u = $DefaultUser }
    $sp = Read-Host "  Password for '$u'" -AsSecureString
    return (New-Object System.Management.Automation.PSCredential($u, $sp))
}

function Ensure-SqlPackage {
    param([string]$ToolRoot)
    $found = Find-SqlPackage
    if ($found) {
        $best = $found | Sort-Object { [version]($_.Version -replace '[^0-9.].*$','') } -Descending | Select-Object -First 1
        Write-Host "Using SqlPackage $($best.Version) at $($best.Path)"
        return $best.Path
    }
    Write-Host "SqlPackage not found. Downloading the standalone build from Microsoft..."
    $dir = Join-Path $ToolRoot 'sqlpackage'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $zip = Join-Path $ToolRoot 'sqlpackage.zip'
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri 'https://aka.ms/sqlpackage-windows' -OutFile $zip -UseBasicParsing
        Expand-Archive -Path $zip -DestinationPath $dir -Force
        Remove-Item $zip -Force -ErrorAction SilentlyContinue
    } catch {
        Write-Host "DOWNLOAD FAILED: $($_.Exception.Message)"
        return $null
    }
    $exe = Join-Path $dir 'SqlPackage.exe'
    if (Test-Path $exe) {
        Write-Host "Installed SqlPackage at $exe"
        return $exe
    }
    Write-Host "SqlPackage.exe not present after extraction."
    return $null
}

function Invoke-SqlPackage {
    param([string]$Exe, [string[]]$SpArgs, [string]$Label)
    Write-Host ""
    Write-Host ">>> $Label"
    $safe = ($SpArgs | ForEach-Object { $_ -replace '(?i)(password=)[^;"]*', '${1}***' })
    foreach ($a in $safe) { Write-Host "      $a" }
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $out = & $Exe $SpArgs 2>&1 | ForEach-Object { Write-Host "    $_"; $_ }
    $script:LastSpOutput = ($out | Out-String)
    $rc = $LASTEXITCODE
    $sw.Stop()
    Write-Host ("<<< $Label exit=$rc elapsed=" + $sw.Elapsed.ToString('hh\:mm\:ss'))
    return $rc
}

function New-RandomPassword {
    # Dependency-free (works on Windows PowerShell 5.1 and PowerShell 7).
    # Alphabet deliberately excludes quotes and brackets so it never needs T-SQL escaping.
    param([int]$Length = 20)
    $chars = 'abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789-_+=@%'
    $bytes = New-Object byte[] $Length
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    $sb = New-Object System.Text.StringBuilder
    foreach ($b in $bytes) { [void]$sb.Append($chars[$b % $chars.Length]) }
    return $sb.ToString()
}
