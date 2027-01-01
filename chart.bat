@echo off
rem Double-click to open INDmoney's Nifty charts in Edge with the agent's marks. No login needed.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m odta.monitor.indmoney_chart
echo.
echo The charts have stopped. Read any message above, then close this window.
pause >nul
