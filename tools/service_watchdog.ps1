# PFBench service watchdog: keeps the log receiver and Streamlit UI available.
param([switch]$Once)
$ErrorActionPreference = 'Continue'
$base = Split-Path -Parent $PSScriptRoot
$logs = Join-Path $base 'output\logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$watchLog = Join-Path $logs 'watchdog.log'
$python = Join-Path $base '.venv\Scripts\python.exe'
$ca = Join-Path $base 'output\remote_logs\tls\ca.crt'
$env:PYTHONPATH = $base

$onceMode = [bool]$Once -or ($env:PFBENCH_WATCHDOG_ONCE -eq '1')

function Write-Watch([string]$message) {
    try {
        if ((Test-Path $watchLog) -and ((Get-Item $watchLog).Length -gt 5MB)) {
            Move-Item -LiteralPath $watchLog -Destination ($watchLog + ".1") -Force
        }
    } catch {}
    Add-Content -Path $watchLog -Value ("{0} {1}" -f (Get-Date -Format o), $message)
}
function Test-Port([int]$port) {
    return [bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
}
function Test-PlatformHealthy {
    try {
        $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8501/_stcore/health' -UseBasicParsing -TimeoutSec 5
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}
function Test-ReceiverHealthy {
    if (-not (Test-Port 9500)) { return $false }
    if (-not (Test-Path $ca)) { return $true }
    $py = "import ssl,urllib.request,sys; ctx=ssl.create_default_context(cafile=sys.argv[1]); r=urllib.request.urlopen('https://127.0.0.1:9500/health',context=ctx,timeout=5); raise SystemExit(0 if r.status==200 else 1)"
    & $python -c $py $ca 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}
function Stop-PortListener([int]$port) {
    try {
        Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique |
            ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
    } catch {}
}

$platformBad = 0
$receiverBad = 0
while ($true) {
    if (-not (Test-Port 9500)) {
        Write-Watch 'log receiver not listening; restarting'
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $base 'tools\start_log_receiver.ps1')
        if ($LASTEXITCODE -ne 0) { Write-Watch "receiver start exit=$LASTEXITCODE" }
        $receiverBad = 0
    } elseif (-not (Test-ReceiverHealthy)) {
        $receiverBad++
        Write-Watch "log receiver unhealthy ($receiverBad/2)"
        if ($receiverBad -ge 2) {
            Write-Watch 'log receiver health failed twice; restarting'
            Stop-PortListener 9500
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $base 'tools\start_log_receiver.ps1')
            if ($LASTEXITCODE -ne 0) { Write-Watch "receiver start exit=$LASTEXITCODE" }
            $receiverBad = 0
        }
    } else { $receiverBad = 0 }

    if (-not (Test-Port 8501)) {
        Write-Watch 'platform not listening; restarting'
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $base 'tools\start_platform.ps1')
        if ($LASTEXITCODE -ne 0) { Write-Watch "platform start exit=$LASTEXITCODE" }
        $platformBad = 0
    } elseif (-not (Test-PlatformHealthy)) {
        $platformBad++
        Write-Watch "platform unhealthy ($platformBad/2)"
        if ($platformBad -ge 2) {
            Write-Watch 'platform health failed twice; restarting'
            Stop-PortListener 8501
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $base 'tools\start_platform.ps1')
            if ($LASTEXITCODE -ne 0) { Write-Watch "platform start exit=$LASTEXITCODE" }
            $platformBad = 0
        }
    } else { $platformBad = 0 }

    if (Test-Path $python) {
        & $python (Join-Path $base 'tools\health_monitor.py') --once --ca $ca 2>&1 |
            ForEach-Object { Write-Watch ("health: " + $_) }
        & $python -c "from pfbench.logging_utils import prune_old_logs; print(len(prune_old_logs()))" 2>$null |
            ForEach-Object { Write-Watch ("logs pruned: " + $_) }
    }
    if ($onceMode) { break }
    Start-Sleep -Seconds 30
}
