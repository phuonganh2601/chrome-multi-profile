@echo off
setlocal enabledelayedexpansion

cd /d "%~dp0\.."

echo ==> Setting up Chrome Multi-Profile Manager on Windows...

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3.11+ not found in PATH. Please install Python from https://www.python.org/
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 exit /b 1
)

".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 exit /b 1

".venv\Scripts\pip.exe" install -r requirements.txt
if errorlevel 1 exit /b 1

echo.
echo Setup complete! Run the app with:
echo   scripts\run_windows.bat
echo   (or .venv\Scripts\python.exe main.py)
endlocal
