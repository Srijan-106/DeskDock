@echo off
rem Builds a signed release (for the author). See RELEASING.md.
cd /d "%~dp0"
set "PY=py -3"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
%PY% -c "import cryptography" 2>nul || %PY% -m pip install cryptography
%PY% tools\make_release.py %*
pause
