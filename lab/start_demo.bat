@echo off
rem Start the DEMO app (separate database data\demo.db, port 5001). Demo data never mixes with formal data.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" call setup.bat
if not exist ".venv\Scripts\python.exe" exit /b 1
title AgeLens DEMO - close this window to stop
".venv\Scripts\python.exe" lab_app.py --demo --open %*
pause
