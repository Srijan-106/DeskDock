@echo off
setlocal
set "HERE=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%autostart.ps1" -Remove >nul 2>nul
schtasks /query /tn DeskStation >nul 2>nul && powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \"%HERE%autostart.ps1\" -Remove'" 2>nul
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\DeskStation.bat" 2>nul
echo Desk Dock will no longer start by itself.
pause
endlocal
