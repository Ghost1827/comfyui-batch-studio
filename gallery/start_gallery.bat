@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0_gallery_server.ps1"
if errorlevel 1 pause
