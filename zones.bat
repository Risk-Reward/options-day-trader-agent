@echo off
rem Double-click to open the zone desk: order blocks on every F&O share. No login needed.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m odta.zones.server
echo.
echo The zone desk has stopped. Read any message above, then close this window.
pause >nul
