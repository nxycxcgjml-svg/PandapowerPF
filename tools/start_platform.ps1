# Start PFBench Streamlit UI in the background with remote-log configuration.
$ErrorActionPreference = 'Continue'
$base = Split-Path -Parent $PSScriptRoot
$existing = Get-NetTCPConnection -LocalPort 8501 -State Listen -ErrorAction SilentlyContinue
if ($existing) { exit 0 }
$python = Join-Path $base '.venv\Scripts\python.exe'
$app = Join-Path $base 'ui\app.py'
if (-not (Test-Path $python)) { exit 1 }
$cfgFile = Join-Path $base 'output\remote_log_config.json'
if (Test-Path $cfgFile) {
    $cfg = Get-Content $cfgFile -Raw | ConvertFrom-Json
    if ($cfg.url) { $env:PFBENCH_REMOTE_LOG_URL = $cfg.url }
    if ($cfg.ca) { $env:PFBENCH_REMOTE_LOG_CA = $cfg.ca }
}
$tokenFile = Join-Path $base 'output\remote_log_token.txt'
if (Test-Path $tokenFile) {
    $env:PFBENCH_REMOTE_LOG_TOKEN = (Get-Content $tokenFile -Raw).Trim()
}
$authCfg = Join-Path $base 'output\auth_config.json'
if (Test-Path $authCfg) {
    try {
        $ac = Get-Content $authCfg -Raw | ConvertFrom-Json
        if ($null -eq $ac -or -not ($ac.PSObject.Properties.Name -contains 'enabled') -or ($ac.enabled -isnot [bool])) {
            throw 'auth_config.json must be an object with a boolean enabled field'
        }
    } catch {
        $msg = "auth_config.json invalid; refusing to start platform without authentication: " + $_.Exception.Message
        Add-Content -Path (Join-Path $base 'output\logs\platform_start_errors.log') -Value ("{0} {1}" -f (Get-Date -Format o), $msg)
        exit 2
    }
    if ($ac.enabled) {
        $env:PFBENCH_AUTH_REQUIRED = '1'
        if ($ac.users_file) { $env:PFBENCH_USERS_FILE = $ac.users_file }
    }
}
$env:PYTHONPATH = $base
$outLog = Join-Path $base 'output\logs\platform.stdout.log'
$errLog = Join-Path $base 'output\logs\platform.stderr.log'
New-Item -ItemType Directory -Force -Path (Join-Path $base 'output\logs') | Out-Null
Start-Process -FilePath $python -WorkingDirectory $base -WindowStyle Hidden `
    -ArgumentList @('-m', 'streamlit', 'run', $app, '--server.port', '8501',
                    '--server.address', '127.0.0.1', '--server.headless', 'true',
                    '--browser.gatherUsageStats', 'false') `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog | Out-Null
