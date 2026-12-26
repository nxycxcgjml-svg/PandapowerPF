# 启动电力系统仿真工作台（本地 Web 界面）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "未找到虚拟环境，请先运行 setup.ps1" -ForegroundColor Red
    exit 1
}
Write-Host "正在启动平台，浏览器将自动打开 http://127.0.0.1:8501 ..." -ForegroundColor Cyan
& $python -m streamlit run (Join-Path $root "ui\app.py") --server.port 8501 --server.address 127.0.0.1
