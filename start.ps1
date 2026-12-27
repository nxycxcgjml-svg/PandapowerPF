# 启动电力系统仿真工作台（本地 Web 界面）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "未找到虚拟环境，请先运行 setup.ps1" -ForegroundColor Red
    exit 1
}
$authCfg = Join-Path $root "output\auth_config.json"
if (Test-Path $authCfg) {
    try {
        $ac = Get-Content $authCfg -Raw | ConvertFrom-Json
        if ($null -eq $ac -or -not ($ac.PSObject.Properties.Name -contains 'enabled') -or ($ac.enabled -isnot [bool])) {
            throw 'auth_config.json must be an object with a boolean enabled field'
        }
    } catch {
        Write-Host "auth_config.json 无效；为避免绕过认证，拒绝启动平台。" -ForegroundColor Red
        Write-Host $_.Exception.Message -ForegroundColor DarkRed
        exit 2
    }
    if ($ac.enabled) {
        $env:PFBENCH_AUTH_REQUIRED = "1"
        if ($ac.users_file) { $env:PFBENCH_USERS_FILE = $ac.users_file }
    }
}
Write-Host "正在启动平台，浏览器将自动打开 http://127.0.0.1:8501 ..." -ForegroundColor Cyan
& $python -m streamlit run (Join-Path $root "ui\app.py") --server.port 8501 --server.address 127.0.0.1
