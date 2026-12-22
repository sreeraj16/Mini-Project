@echo off
title ORCHESTRA AI — Native Windows Launcher
cd /d "%~dp0"

echo ============================================================
echo   ORCHESTRA AI — Starting on your real Windows desktop
echo ============================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo ERROR: Python .venv not found!
    pause
    exit /b 1
)

echo [1/2] Starting API Gateway on http://127.0.0.1:8000 ...
start "ORCHESTRA API Gateway" cmd /k "cd /d "%~dp0" && ".venv\Scripts\python.exe" -m uvicorn services.api_gateway.main:app --host 127.0.0.1 --port 8000 --reload"

echo [2/2] Starting Studio UI on http://127.0.0.1:5173 ...
start "ORCHESTRA Studio UI" cmd /k "cd /d "%~dp0apps\desktop_client" && npm run dev -- --host 127.0.0.1 --port 5173"

echo.
echo Waiting 4 seconds then opening browser...
timeout /t 4 /nobreak >nul
start "" "http://127.0.0.1:5173"

echo.
echo ORCHESTRA AI is running on your real Windows Desktop!
echo Voice commands like "Open Notepad" will now open visibly on your screen.
echo Keep the two black terminal windows open while using ORCHESTRA AI.
pause
