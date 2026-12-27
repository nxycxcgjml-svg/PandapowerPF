# Install PFBench watchdog as a Windows startup scheduled task (SYSTEM).
# Run this script elevated (UAC). It replaces the user-login startup shortcut.
$ErrorActionPreference = 'Stop'
$base = Split-Path -Parent $PSScriptRoot
$logs = Join-Path $base 'output\logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$logFile = Join-Path $logs 'install_task.log'
$taskName = 'PFBench Services'
$watchdog = Join-Path $base 'tools\service_watchdog.ps1'
$powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$result = @()
try {
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
        $result += 'removed existing task'
    }

    # Stop the old per-user watchdog so it does not race the scheduled task.
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
        Where-Object { $_.CommandLine -match 'service_watchdog\.ps1' -and $_.CommandLine -match '-File' } |
        ForEach-Object {
            try { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } catch {}
        }

    $action = New-ScheduledTaskAction -Execute $powershell `
        -Argument ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $watchdog + '"')
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
        -Principal $principal -Settings $settings -Force `
        -Description "PFBench UI and log receiver watchdog (SYSTEM, startup)" | Out-Null
    $result += 'registered task'

    # Stop existing user-session listeners so the SYSTEM watchdog creates and
    # owns its replacement services immediately instead of waiting for logout.
    foreach ($port in 8501, 9500) {
        $connections = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
        foreach ($conn in @($connections)) {
            try {
                Stop-Process -Id $conn.OwningProcess -Force -ErrorAction Stop
                $result += "stopped old listener $port pid=$($conn.OwningProcess)"
            } catch {
                $result += ("WARN stop listener $port : " + $_.Exception.Message)
            }
        }
    }
    Start-ScheduledTask -TaskName $taskName
    $result += 'started task'

    $harden = Join-Path $base 'tools\harden_acls.ps1'
    if (Test-Path -LiteralPath $harden) {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $harden | Out-Null
        $result += "harden_acls exit=$LASTEXITCODE"
    }

    # Remove the old login shortcut; the scheduled task now owns supervision.
    $shortcut = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\PFBench Services.lnk'
    if (Test-Path $shortcut) {
        Remove-Item -LiteralPath $shortcut -Force
        $result += 'removed login shortcut'
    }
    $result += 'OK'
    $exitCode = 0
} catch {
    $result += ('ERROR: ' + $_.Exception.Message)
    $exitCode = 1
}
$result | Set-Content -LiteralPath $logFile -Encoding UTF8
exit $exitCode
