# Inicializa o Gerenciador Financeiro PF (Offline) exclusivamente no IP privado/local configurado
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$EnvPath = Join-Path $RootDir ".env"

$HostIp = "127.0.0.1"
$Port = "8150"
$DataDir = Join-Path $HOME ".cofre-pf"

if (Test-Path $EnvPath) {
    foreach ($rawLine in Get-Content $EnvPath -Encoding UTF8) {
        $line = $rawLine.Trim()
        if (-not $line -or $line.StartsWith("#")) { continue }
        $parts = $line -split "=", 2
        if ($parts.Count -ne 2) { continue }
        $key = $parts[0].Trim()
        $val = $parts[1].Trim().Trim("'`"")
        if ($key -eq "PF_HOST" -and $val) { $HostIp = $val }
        if ($key -eq "PF_PORT" -and $val) { $Port = $val }
        if ($key -eq "PF_DATA_DIR" -and $val) { $DataDir = $val }
    }
}

$IpAtivo = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -eq $HostIp }

if ($HostIp -ne "127.0.0.1" -and -not $IpAtivo) {
    Write-Warning "O IP configurado ($HostIp) não está ativo nas interfaces de rede no momento. Verifique sua rede local ou VPN privada."
}

Write-Host "Iniciando Gerenciador Financeiro PF em http://${HostIp}:${Port} (cofre: $DataDir) ..." -ForegroundColor Green
Set-Location $RootDir
python (Join-Path $RootDir "app\server.py")
