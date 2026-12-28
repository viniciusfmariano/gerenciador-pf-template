# Backup consistente (SQLite Online Backup API) dos bancos locais do Gerenciador PF
$ErrorActionPreference = "Stop"

$PfRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$EnvPath = Join-Path $PfRoot ".env"
$LocalDir = Join-Path $PfRoot "_temp-dados"
$CofreDir = Join-Path $HOME ".cofre-pf"
$DbFile = "financas_pf.sqlite3"

if (Test-Path $EnvPath) {
    foreach ($rawLine in Get-Content $EnvPath -Encoding UTF8) {
        $line = $rawLine.Trim()
        if (-not $line -or $line.StartsWith("#")) { continue }
        $parts = $line -split "=", 2
        if ($parts.Count -ne 2) { continue }
        $key = $parts[0].Trim()
        $val = $parts[1].Trim().Trim("'`"")
        if ($key -eq "PF_DATA_DIR" -and $val) {
            if ([System.IO.Path]::IsPathRooted($val)) {
                $CofreDir = $val
            } else {
                $CofreDir = [System.IO.Path]::GetFullPath((Join-Path $PfRoot $val))
            }
        }
        if ($key -eq "PF_DB_FILE" -and $val) { $DbFile = $val }
    }
}

$CofreBackupDir = Join-Path $CofreDir "backups"
$LocalBackupDir = Join-Path $LocalDir "backups"

$Stamp = Get-Date -Format "yyyy-MM-dd_HHmmss"
$PyScript = @"
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close()
src.close()
"@

$Entries = @(
    @{ Name = "financas_pf"; File = $DbFile; SrcDir = $CofreDir; DstDir = $CofreBackupDir },
    @{ Name = "carreira_pf"; File = "carreira_pf.sqlite3"; SrcDir = $LocalDir; DstDir = $LocalBackupDir }
)

$CreatedCount = 0
foreach ($Entry in $Entries) {
    $SrcPath = Join-Path $Entry.SrcDir $Entry.File
    if (Test-Path $SrcPath) {
        New-Item -ItemType Directory -Path $Entry.DstDir -Force | Out-Null
        $DestPath = Join-Path $Entry.DstDir "$($Entry.Name)_${Stamp}.sqlite3"
        python -c $PyScript $SrcPath $DestPath
        if ($LASTEXITCODE -ne 0) {
            throw "Falha ao executar backup SQLite de $($Entry.File)."
        }
        Get-ChildItem -Path $Entry.DstDir -Filter "$($Entry.Name)_*.sqlite3" |
            Sort-Object LastWriteTime -Descending |
            Select-Object -Skip 14 |
            Remove-Item -Force
        Write-Host "Backup criado: $DestPath" -ForegroundColor Green
        $CreatedCount++
    }
}

if ($CreatedCount -eq 0) {
    Write-Warning "Nenhum banco SQLite encontrado em '$CofreDir' ou '$LocalDir'."
}
