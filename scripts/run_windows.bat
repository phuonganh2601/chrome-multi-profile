@echo off
setlocal

cd /d "%~dp0\.."

if not exist ".venv\Scripts\python.exe" (
    call scripts\setup_windows.bat
    if errorlevel 1 exit /b 1
)

start "" ".venv\Scripts\pythonw.exe" main.py
endlocal
