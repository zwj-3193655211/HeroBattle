@echo off
rem HeroBattle - stop all background processes (server / training / tunnel)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-background.ps1" %*
echo.
pause
