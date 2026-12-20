# _repair.ps1 - BACPAC package surgery.
#   Get-UndeployableUsers : list users DACFx flagged as undeployable (login-bound)
#   Repair-Bacpac         : strip those users + their role memberships and CONNECT grants,
#                           then re-sign model.xml so the package checksum stays valid.

function Get-BacpacEntryBytes {
    param([string]$Path, [string]$Name)
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $z = [System.IO.Compression.ZipFile]::OpenRead($Path)
    try {
        $e = $z.GetEntry($Name)
        if (-not $e) { throw "entry '$Name' not found in $Path" }
        $ms = New-Object System.IO.MemoryStream
        $s = $e.Open(); $s.CopyTo($ms); $s.Close()
        return $ms.ToArray()
    } finally { $z.Dispose() }
}

function Get-UndeployableUsers {
    param([string]$Path)
    $enc   = New-Object System.Text.UTF8Encoding($false)
    $model = $enc.GetString((Get-BacpacEntryBytes -Path $Path -Name 'model.xml'))
    $found = @()
    $rx = '(?s)<Element Type="SqlUser" Name="\[([^\]]+)\]">(?:(?!</Element>).)*?UndeployableElementAnnotation'
    foreach ($m in [regex]::Matches($model, $rx)) { $found += $m.Groups[1].Value }
    return @($found | Select-Object -Unique)
}

function Repair-Bacpac {
    param([string]$InPath, [string]$OutPath)

    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem

    $enc        = New-Object System.Text.UTF8Encoding($false)
    $modelBytes = Get-BacpacEntryBytes -Path $InPath -Name 'model.xml'
    $model      = $enc.GetString($modelBytes)
    $origin     = $enc.GetString((Get-BacpacEntryBytes -Path $InPath -Name 'Origin.xml'))

    $users = Get-UndeployableUsers -Path $InPath
    if ($users.Count -eq 0) {
        Write-Host "  no undeployable elements - package can be imported as-is"
        return $false
    }
    Write-Host ("  undeployable users: " + ($users -join ', '))

    $sha    = [System.Security.Cryptography.SHA256]::Create()
    $before = ([BitConverter]::ToString($sha.ComputeHash($modelBytes)) -replace '-','')

    $removed = 0
    foreach ($u in $users) {
        $ue = [regex]::Escape($u)
        $patterns = @(
            ('(?s)\s*<Element Type="SqlUser" Name="\[' + $ue + '\]">.*?</Element>'),
            ('(?s)\s*<Element Type="SqlRoleMembership">\s*<Relationship Name="Member">\s*<Entry>\s*<References Name="\[' + $ue + '\]" />.*?</Element>'),
            ('(?s)\s*<Element Type="SqlPermissionStatement" Name="\[[^"]*\]\.\[' + $ue + '\]\.\[[^"]*\]">.*?</Element>')
        )
        foreach ($p in $patterns) {
            $n = ([regex]::Matches($model, $p)).Count
            if ($n -gt 0) { $model = [regex]::Replace($model, $p, ''); $removed += $n }
        }
    }
    Write-Host "  elements removed: $removed"

    $userAlt  = (($users | ForEach-Object { [regex]::Escape($_) }) -join '|')
    $leftover = ([regex]::Matches($model, ('<References Name="\[(' + $userAlt + ')\]" />'))).Count
    if ($leftover -gt 0) { throw "still $leftover dangling reference(s) to removed users - aborting repair" }

    $newModelBytes  = $enc.GetBytes($model)
    $after          = ([BitConverter]::ToString($sha.ComputeHash($newModelBytes)) -replace '-','')
    if ($origin -notmatch [regex]::Escape($before)) { throw "checksum $before not found in Origin.xml - aborting repair" }
    $newOriginBytes = $enc.GetBytes($origin.Replace($before, $after))
    Write-Host "  model checksum $before -> $after"

    if (Test-Path $OutPath) { Remove-Item $OutPath -Force }
    $src = [System.IO.Compression.ZipFile]::OpenRead($InPath)
    try {
        $outStream = [System.IO.File]::Create($OutPath)
        $dst = New-Object System.IO.Compression.ZipArchive($outStream, [System.IO.Compression.ZipArchiveMode]::Create)
        try {
            $i = 0; $total = $src.Entries.Count
            $sw = [Diagnostics.Stopwatch]::StartNew()
            foreach ($e in $src.Entries) {
                $i++
                if ($i % 250 -eq 0) { Write-Host ("    repacking {0}/{1} ... {2}" -f $i, $total, $sw.Elapsed.ToString('hh\:mm\:ss')) }
                $ne = $dst.CreateEntry($e.FullName, [System.IO.Compression.CompressionLevel]::Fastest)
                $ws = $ne.Open()
                try {
                    switch ($e.FullName) {
                        'model.xml'  { $ws.Write($newModelBytes, 0, $newModelBytes.Length) }
                        'Origin.xml' { $ws.Write($newOriginBytes, 0, $newOriginBytes.Length) }
                        default      { $rs = $e.Open(); try { $rs.CopyTo($ws) } finally { $rs.Close() } }
                    }
                } finally { $ws.Close() }
            }
            Write-Host ("  repacked $total entries in " + $sw.Elapsed.ToString('hh\:mm\:ss'))
        } finally { $dst.Dispose(); $outStream.Close() }
    } finally { $src.Dispose() }
    return $true
}
