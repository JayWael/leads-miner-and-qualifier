@echo off
rem Opens the Leads Miner page in your browser. It runs on this PC only.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo The miner is not installed yet. Right-click setup.ps1 in this folder and choose "Run with PowerShell" first.
  echo.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m miner ui
