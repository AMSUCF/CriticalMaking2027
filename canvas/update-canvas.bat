@echo off
rem Opens the Update Canvas page (gui.py) with the deployer's own Python.
rem Double-click it, or run it from anywhere; see README.md in this folder.
cd /d "%~dp0"
if not exist "..\.venv\Scripts\python.exe" (
  echo The deployer is not set up on this computer yet: ..\.venv is missing.
  echo From the repository root, run:
  echo     python -m venv .venv
  echo     .venv\Scripts\pip install -r canvas\requirements.txt
  echo then start this again.
  pause
  exit /b 1
)
"..\.venv\Scripts\python.exe" gui.py %*
if errorlevel 1 pause
