# Windows launcher (PowerShell 7+ or Windows PowerShell 5.1).
#   powershell -ExecutionPolicy Bypass -File deploy\start.ps1 [-Lan]
param([switch]$Lan)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
$py = if ($env:PYTHON) { $env:PYTHON } else { "py" }
$pyArgs = if ($py -eq "py") { @("-3.14") } else { @() }
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    & $py @pyArgs -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Python 3.14 not found. Install it from python.org (tick 'Add to PATH')." }
    & .venv\Scripts\python.exe -m pip install --upgrade pip
    & .venv\Scripts\python.exe -m pip install -e ".[epub,xlsx]"
}
if (-not (Test-Path "frontend\dist\index.html")) {
    if (Get-Command npm -ErrorAction SilentlyContinue) {
        Push-Location frontend; npm install --no-audit --no-fund; npm run build; Pop-Location
    } else { throw "Node.js not found and frontend\dist is missing. Install Node 20+ from nodejs.org." }
}
if (-not $env:RAMA_PROJECT_ROOT) { $env:RAMA_PROJECT_ROOT = Join-Path $PWD "runtime" }
New-Item -ItemType Directory -Force $env:RAMA_PROJECT_ROOT | Out-Null
$cfg = Join-Path $env:RAMA_PROJECT_ROOT "config.json"
if (-not (Test-Path $cfg)) { Copy-Item "deploy\config.example.json" $cfg }
if ($Lan) {
    $ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.InterfaceAlias -notmatch "Loopback" -and $_.PrefixOrigin -ne "WellKnown" } | Select-Object -First 1).IPAddress
    $env:RAMA_HOST = "0.0.0.0"
    if (-not $env:RAMA_ALLOWED_HOSTS) { $env:RAMA_ALLOWED_HOSTS = "localhost,127.0.0.1,$ip,$env:COMPUTERNAME" }
    Write-Host "LAN mode: open http://${ip}:8767 on other devices. Allow 'Python' through Windows Defender Firewall when prompted."
    Write-Host "Use TLS (see README) before real passwords cross the network."
}
& .venv\Scripts\rama-server.exe serve
