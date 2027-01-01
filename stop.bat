@echo off
cd /d "%~dp0"
if not exist station.pid (
  echo Desk Dock is not running.
  pause
  exit /b
)
set /p PID=<station.pid
tasklist /fi "PID eq %PID%" 2>nul | find /i "python" >nul || (
  echo Desk Dock is not running.
  del station.pid 2>nul
  pause
  exit /b
)
taskkill /f /pid %PID% >nul 2>nul && echo Desk Dock stopped. || echo Desk Dock was not running.
del station.pid 2>nul
pause
