@echo off
rem Course Courier: double-click this file to open its page in your browser.
rem
rem The first time, this makes a private Python environment in .venv and
rem installs what the tool needs (a minute or two; needs the internet).
rem After that it starts straight away.
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto run

set "PY=python"
where py >nul 2>nul
if not errorlevel 1 set "PY=py -3"
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if errorlevel 1 goto nopython

echo Setting up Course Courier for the first time. This takes a minute or two...
%PY% -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed

:run
".venv\Scripts\python.exe" -m courier %*
if errorlevel 1 pause
exit /b

:nopython
echo Course Courier needs Python 3.11 or newer.
echo Get it from https://www.python.org/downloads/ and, in its installer,
echo tick "Add python.exe to PATH". Then start this again.
pause
exit /b 1

:failed
echo.
echo The set-up did not finish. Check the internet connection and start this again.
if exist ".venv" rmdir /s /q ".venv"
pause
exit /b 1
