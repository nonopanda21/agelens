@echo off
rem First-time setup: create .venv and install requirements (needs internet once).
cd /d "%~dp0"
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY goto nopython
if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment .venv ...
  %PY% -m venv .venv
  if errorlevel 1 goto nopython
)
echo Installing packages from requirements.txt ...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto pipfail
echo.
echo Setup finished. Double-click start.bat to run the app.
pause
exit /b 0
:nopython
echo.
echo Python 3.10 or newer was not found.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH", then run setup.bat again.
pause
exit /b 1
:pipfail
echo.
echo Package installation failed. Check the internet connection and run setup.bat again.
pause
exit /b 1
