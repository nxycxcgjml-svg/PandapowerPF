$ErrorActionPreference = 'Stop'
$base = Split-Path -Parent $PSScriptRoot
$listening = Get-NetTCPConnection -LocalPort 9500 -State Listen -ErrorAction SilentlyContinue
if ($listening) { exit 0 }
$python = Join-Path $base '.venv\Scripts\python.exe'
$script = Join-Path $base 'tools\log_receiver.py'
$outLog = Join-Path $base 'output\remote_logs\receiver.stdout.log'
$errLog = Join-Path $base 'output\remote_logs\receiver.stderr.log'
$args = @(
  $script, '--host', '0.0.0.0', '--port', '9500',
  '--log-file', (Join-Path $base 'output\remote_logs\ingest.jsonl'),
  '--token-file', (Join-Path $base 'output\remote_log_token.txt'),
  '--certfile', (Join-Path $base 'output\remote_logs\tls\server.crt'),
  '--keyfile', (Join-Path $base 'output\remote_logs\tls\server.key')
)
Start-Process -FilePath $python -ArgumentList $args -WorkingDirectory $base -WindowStyle Hidden `
  -RedirectStandardOutput $outLog -RedirectStandardError $errLog | Out-Null
