@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto novenv
".venv\Scripts\python.exe" tutor.py
pause
exit /b 0
:novenv
echo Run run.bat first.
pause
