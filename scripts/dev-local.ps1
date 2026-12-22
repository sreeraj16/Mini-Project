# ORCHESTRA AI — Local Windows Native Development Runner
# Starts the API Gateway (services B–O) and the Vite/React desktop frontend.
# Usage: .\scripts\dev-local.ps1

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Error "Virtual environment not found. Create it with Python 3.11 and run: .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt"
}

Write-Host "[1/2] Starting ORCHESTRA AI API Gateway on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
Start-Process -FilePath "$Root\.venv\Scripts\python.exe" -ArgumentList "-m","uvicorn","services.api_gateway.main:app","--host","127.0.0.1","--port","8000","--reload" -WorkingDirectory $Root

Write-Host "[2/2] Starting Desktop UI Dev Server on http://127.0.0.1:5173 ..." -ForegroundColor Cyan
Start-Process -FilePath "npm.cmd" -ArgumentList "run","dev","--prefix","apps/desktop_client" -WorkingDirectory $Root

Write-Host ""
Write-Host "ORCHESTRA AI is starting!" -ForegroundColor Green
Write-Host "  API Docs : http://127.0.0.1:8000/docs"
Write-Host "  Health   : http://127.0.0.1:8000/health/ready"
Write-Host "  UI Client: http://127.0.0.1:5173"
Write-Host "  (Optional isolated Windows companion: .\.venv\Scripts\python.exe -m uvicorn services.desktop_automation_service.companion_main:app --host 127.0.0.1 --port 8006)"
