# 重建虚拟环境并安装依赖（仅在需要时运行）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
if (-not (Test-Path ".\Python\python.exe")) {
    Write-Host "缺少 Python 目录，请先安装 Python 3.12 到 .\Python" -ForegroundColor Red
    exit 1
}
.\Python\python.exe -m venv .venv
& ".\.venv\Scripts\python.exe" -m pip install --upgrade pip
& ".\.venv\Scripts\python.exe" -m pip install -r requirements.txt
Write-Host "环境重建完成。" -ForegroundColor Green
