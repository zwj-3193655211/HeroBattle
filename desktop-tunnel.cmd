@echo off
rem HeroBattle desktop - optional helper: enable cpolar tunnel for the portable/installed app.
rem Usage: desktop-tunnel.cmd [-Exe path] [-Cpolar path] [-Stop]
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0desktop-tunnel.ps1" %*
echo.
pause
