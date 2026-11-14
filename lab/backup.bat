@echo off
rem Back up the formal database into the backups folder (safe while the app is running).
cd /d "%~dp0"
".venv\Scripts\python.exe" manage.py backup
pause
