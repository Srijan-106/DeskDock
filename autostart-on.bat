@echo off
setlocal
set "HERE=%~dp0"
rem 1) Task Scheduler: starts right after sign-in
powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%autostart.ps1" >nul 2>nul && goto ok
if /i not "%~1"=="quiet" echo Windows will ask for permission (click Yes)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \"%HERE%autostart.ps1\"'" 2>nul
schtasks /query /tn DeskStation >nul 2>nul && goto ok
rem 2) fallback: Startup folder (Windows starts these a little later)
set "SU=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
> "%SU%\DeskStation.bat" (
  echo @echo off
  echo cd /d "%HERE%"
  echo start "" ".venv\Scripts\pythonw.exe" server.py
)
echo         Desk Dock will start from the Startup folder when you sign in.
goto end
:ok
echo         Desk Dock will start right after you sign in to Windows.
:end
if /i not "%~1"=="quiet" pause
endlocal
