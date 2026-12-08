@echo off
setlocal
set "UI_DIR=%~dp0"
if "%UI_DIR:~-1%"=="\" set "UI_DIR=%UI_DIR:~0,-1%"
cd /d "%UI_DIR%"
if not exist "%UI_DIR%\_tmp" mkdir "%UI_DIR%\_tmp"
if exist "%UI_DIR%\_tmp\server.log" move /Y "%UI_DIR%\_tmp\server.log" "%UI_DIR%\_tmp\server.prev.log" >nul 2>nul

set "PY_BIN="
for /f "delims=" %%I in ('where python 2^>nul') do if not defined PY_BIN set "PY_BIN=%%I"
if not defined PY_BIN if exist "%UI_DIR%\..\ComfyUI_windows_portable\python_embeded\python.exe" set "PY_BIN=%UI_DIR%\..\ComfyUI_windows_portable\python_embeded\python.exe"
if not defined PY_BIN exit /b 1

"%PY_BIN%" -u "%UI_DIR%\server.py" --no-browser --port 8192 --strict-port >> "%UI_DIR%\_tmp\server.log" 2>&1
