@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto novenv
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 13) else 1)"
if errorlevel 1 goto badpython

:install
echo.
echo Installing the voice part of the tutor:
echo speech recognition (Whisper), speech (Silero) and your own voice (RVC).
echo About 5 GB will be downloaded. Close the tutor window before you continue.
echo If something fails, just run this file again: finished parts are not downloaded twice.
echo.
if not defined REBUILT pause

".venv\Scripts\python.exe" -m pip install --upgrade pip
echo.
echo [1/3] PyTorch with NVIDIA GPU support (the biggest part, about 2.5 GB)...
".venv\Scripts\python.exe" -m pip install --no-cache-dir torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu126
if errorlevel 1 goto torchcpu
goto libs

:torchcpu
echo.
echo Could not install the GPU version of PyTorch. Installing the CPU version instead:
echo the voice will work, just slower. You can run this file again later to retry the GPU version.
".venv\Scripts\python.exe" -m pip install --no-cache-dir torch==2.8.0 torchaudio==2.8.0
if errorlevel 1 goto pipfail

:libs
echo.
echo [2/3] Speech libraries...
".venv\Scripts\python.exe" -m pip install -r requirements-voice.txt
if errorlevel 1 goto pipfail
".venv\Scripts\python.exe" -m pip install --no-deps infer-rvc-python==1.3.1 torchcrepe==0.0.20
if errorlevel 1 goto pipfail

echo.
echo [3/3] Downloading voice models and testing the microphone and speakers...
".venv\Scripts\python.exe" voice_check.py
if exist ".venv_old" rmdir /s /q ".venv_old"
echo.
echo Done. Start the tutor with run.bat. To test the voice again later, run check_voice.bat.
pause
exit /b 0

:novenv
echo Run run.bat once first (it prepares the tutor), close the tutor window, then run this file again.
pause
exit /b 1

:badpython
set "CURVER=a newer version"
for /f "delims=" %%v in ('.venv\Scripts\python.exe -c "import sys; print(*sys.version_info[:2], sep=chr(46))"') do set "CURVER=%%v"
echo.
echo The tutor was set up with Python %CURVER%, but the voice part needs Python 3.10 - 3.13:
echo PyTorch and the speech libraries do not support newer Python yet.
echo This file can rebuild the tutor's environment (.venv) with Python 3.12.
echo Your settings, keys and voice models are kept. Close the tutor window first.
echo.
call :findpython
if defined GOODPY goto rebuild

py list >nul 2>nul <nul
if errorlevel 1 goto manualpython
echo Python 3.12 is not installed yet, but the Python install manager is here and can add it.
choice /c YN /m "Install Python 3.12 now (about 30 MB, it lives next to your other Python)"
if errorlevel 2 goto manualpython
py install 3.12
call :findpython
if defined GOODPY goto rebuild

:manualpython
echo.
echo Python 3.12 is not installed yet. Download the installer from this link,
echo run it and press "Install Now" (it lives next to your other Python), then run this file again:
echo.
echo https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe
echo.
choice /c YN /m "Open the link in the browser now"
if errorlevel 2 exit /b 1
start "" "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"
exit /b 1

:rebuild
echo Found a suitable Python: %GOODPY%
echo The tutor's environment will be rebuilt with it, the old one is kept until the end.
echo.
pause
if exist ".venv_old" rmdir /s /q ".venv_old"
ren ".venv" ".venv_old"
if exist ".venv" goto venvlocked
"%GOODPY%" -m venv .venv
if not exist ".venv\Scripts\python.exe" goto rebuildfail
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto rebuildfail
set "REBUILT=1"
goto install

:rebuildfail
echo.
echo Could not rebuild the environment. The old one is put back: the tutor works as before.
if exist ".venv" rmdir /s /q ".venv"
ren ".venv_old" ".venv"
echo Read the messages above. Most often it is the internet connection: just run this file again.
pause
exit /b 1

:venvlocked
echo.
echo The tutor seems to be still running, so its environment is busy.
echo Close the tutor window (and check_voice.bat if it is open), then run this file again.
pause
exit /b 1

:pipfail
echo.
echo Installation failed. Read the messages above.
echo Most often it is the internet connection: just run this file again.
pause
exit /b 1

:findpython
set "GOODPY="
for /f "delims=" %%e in ('py -3.12 -c "import sys; print(sys.executable)" 2^>nul ^<nul') do call :trypy "%%e"
if not defined GOODPY for /f "delims=" %%e in ('py -3.13 -c "import sys; print(sys.executable)" 2^>nul ^<nul') do call :trypy "%%e"
if not defined GOODPY call :trypy "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined GOODPY call :trypy "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not defined GOODPY call :trypy "%ProgramFiles%\Python312\python.exe"
if not defined GOODPY call :trypy "%ProgramFiles%\Python313\python.exe"
exit /b 0

:trypy
if defined GOODPY exit /b 0
if not exist "%~1" exit /b 0
"%~1" -c "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 13) and sys.maxsize > 2**32 else 1)" >nul 2>nul <nul
if errorlevel 1 exit /b 0
set "GOODPY=%~1"
exit /b 0
