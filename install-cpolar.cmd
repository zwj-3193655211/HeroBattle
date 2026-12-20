@echo off
rem HeroBattle - optional helper: download cpolar into tools\cpolar (needed only for cross-network play)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-cpolar.ps1" %*
echo.
pause
