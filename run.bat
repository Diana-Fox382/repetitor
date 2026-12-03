@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" goto run

echo First run: installing what the tutor needs. This takes a minute or two.
where py >nul 2>nul
if errorlevel 1 goto usepython
py -3.12 -m venv .venv >nul 2>nul
if exist ".venv\Scripts\python.exe" goto venvdone
py -3.13 -m venv .venv >nul 2>nul
if exist ".venv\Scripts\python.exe" goto venvdone
py -3 -m venv .venv
goto venvdone
:usepython
python -m venv .venv
:venvdone
if not exist ".venv\Scripts\python.exe" goto nopython
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto pipfail

:run
start "" ".venv\Scripts\pythonw.exe" "%~dp0tutor.py"
exit /b 0

:nopython
echo Python was not found. Install Python 3.12 from python.org, tick "Add python.exe to PATH" and run this file again.
pause
exit /b 1

:pipfail
echo Could not install the packages. Read the messages above.
rmdir /s /q .venv
pause
exit /b 1
