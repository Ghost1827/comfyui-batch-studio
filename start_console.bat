@echo off
chcp 65001 >nul
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-RestMethod -Uri 'http://127.0.0.1:8192/api/run/state' -TimeoutSec 1 | Out-Null; exit 0 } catch { exit 1 }"
if %errorlevel%==0 (
  start "" "http://127.0.0.1:8192/"
  exit /b 0
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ui\ui-ctl.ps1" start
start "" "http://127.0.0.1:8192/"
