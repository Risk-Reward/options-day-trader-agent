@echo off
rem Double-click to start the paper trading agent. It asks for the INDmoney login if needed.
cd /d "%~dp0"
".venv\Scripts\python.exe" main.py
echo.
echo The agent has stopped. Read any message above, then close this window.
pause >nul
