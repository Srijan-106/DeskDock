@echo off
cd /d "%~dp0"
title Desk Dock
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" server.py
echo.
pause
