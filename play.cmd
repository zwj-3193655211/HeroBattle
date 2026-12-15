@echo off
rem HeroBattle - start the LAN host with automatic cpolar tunnel
cd /d "%~dp0"
node server.mjs %*
echo.
echo (Press Ctrl+C to stop the server and the tunnel)
pause
