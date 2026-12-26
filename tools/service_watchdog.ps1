# PFBench service watchdog: keeps the log receiver and Streamlit UI available.
param([switch]$Once)
$ErrorActionPreference = 'Continue'
$base = Split-Path -Parent $PSScriptRoot
$logs = Join-Path $base 'output\logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$watchLog = Join-Path $logs 'watchdog.log'
$python = Join-Path $base '.venv\Scripts\python.exe'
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

while ($true) {
    if (-not (Test-Port 9500)) {
        Write-Watch 'log receiver not listening; restarting'
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $base 'tools\start_log_receiver.ps1')
    }
    if (-not (Test-Port 8501)) {
        Write-Watch 'platform not listening; restarting'
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $base 'tools\start_platform.ps1')
    }
    if (Test-Path $python) {
        $ca = Join-Path $base 'output\remote_logs\tls\ca.crt'
        & $python (Join-Path $base 'tools\health_monitor.py') --once --ca $ca 2>&1 |
            ForEach-Object { Write-Watch ("health: " + $_) }
        & $python -c "from pfbench.logging_utils import prune_old_logs; print(len(prune_old_logs()))" 2>$null |
            ForEach-Object { Write-Watch ("logs pruned: " + $_) }
    }
    if ($onceMode) { break }
    Start-Sleep -Seconds 30
}
