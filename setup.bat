@echo off
setlocal
cd /d "%~dp0"
set "HERE=%~dp0"
title Desk Dock setup
rem stop an older copy of the station if it is still running
if not exist station.pid goto nostop
set /p OLDPID=<station.pid
tasklist /fi "PID eq %OLDPID%" 2>nul | find /i "python" >nul && taskkill /f /pid %OLDPID% >nul 2>nul
del station.pid 2>nul
:nostop
echo.
echo   ===== Desk Dock setup =====
echo.
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo   Python was not found.
  echo   Install Python 3.12 or 3.13 from https://www.python.org/downloads/
  echo   and tick "Add python.exe to PATH". Then run setup.bat again.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo   [1/4] Creating a private Python environment...
  %PY% -m venv .venv
  if not exist ".venv\Scripts\python.exe" (
    echo   Could not create it. Install Python from python.org and try again.
    pause
    exit /b 1
  )
)

echo   [2/4] Installing what the station needs (about a minute)...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo   Install failed. If you use Python 3.14, install Python 3.13 instead,
  echo   delete the .venv folder here, and run setup.bat again.
  pause
  exit /b 1
)

echo.
echo   [3/4] Start automatically?
set "AUTO=0"
choice /c YN /m "        Start Desk Dock by itself every time you sign in to Windows"
if not errorlevel 2 set "AUTO=1"

echo.
echo   [4/4] Windows will ask for permission once (click Yes).
echo         This lets your phone reach the laptop and sets up the start at sign-in.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \"%HERE%admin-setup.ps1\" -Auto %AUTO%'" 2>nul

if not "%AUTO%"=="1" goto afterauto
schtasks /query /tn DeskStation >nul 2>nul && goto autook
call "%HERE%autostart-on.bat" quiet
goto afterauto
:autook
echo         Done. It starts right after you sign in.
:afterauto

echo.
echo   All set! Starting Desk Dock now...
echo   If Windows asks whether Python may use the network, click ALLOW.
echo.
call "%HERE%start-hidden.bat"
timeout /t 7 >nul
type phone-link.txt 2>nul
echo.
echo   (This is also saved in phone-link.txt in this folder.)
echo.
pause
endlocal
