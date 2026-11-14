@echo off
rem Start the experiment app (formal database data\agelens_lab.db) and open the browser.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" call setup.bat
if not exist ".venv\Scripts\python.exe" exit /b 1
title AgeLens experiment - close this window to stop
".venv\Scripts\python.exe" lab_app.py --open %*
pause
