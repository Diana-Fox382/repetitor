@echo off
setlocal
cd /d "%~dp0"
if not exist "scout.py" goto unpack
if exist "..\.venv\Scripts\python.exe" goto venv
where py >nul 2>nul
if not errorlevel 1 goto launcher
where python >nul 2>nul
if errorlevel 1 goto nopython
python scout.py %*
goto end

:venv
"..\.venv\Scripts\python.exe" scout.py %*
goto end

:launcher
py -3 scout.py %*
goto end

:unpack
echo Unpack the whole zip into a folder first, then run scout.bat from that folder.
goto end

:nopython
echo Python was not found. Install Python 3.12 from python.org, tick "Add python.exe to PATH" and run this file again.

:end
echo.
pause
