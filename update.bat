@echo off
cd /d "%~dp0"
title Desk Dock update
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" updater.py
echo.
pause
