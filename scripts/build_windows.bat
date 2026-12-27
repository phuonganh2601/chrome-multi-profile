@echo off
setlocal enabledelayedexpansion

cd /d "%~dp0\.."

echo ==> Building standalone Windows executable with PyInstaller...

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3.11+ not found in PATH.
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 exit /b 1
)

".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 exit /b 1

".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt
if errorlevel 1 exit /b 1

".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean packaging\chrome_multi_profile.spec
if errorlevel 1 exit /b 1

if /I "%~1"=="--no-zip" (
    echo.
    echo Build complete: dist\ChromeMultiProfile\ChromeMultiProfile.exe
    exit /b 0
)

set "ZIP_PATH=dist\ChromeMultiProfile-windows-x64.zip"
if exist "%ZIP_PATH%" del /f /q "%ZIP_PATH%"

echo ==> Compressing distribution archive...
tar -a -c -f "%ZIP_PATH%" -C dist ChromeMultiProfile
if errorlevel 1 (
    powershell -NoProfile -Command "Compress-Archive -Path 'dist\ChromeMultiProfile' -DestinationPath '%ZIP_PATH%' -Force"
    if errorlevel 1 exit /b 1
)

echo.
echo Build complete:
echo   Executable: dist\ChromeMultiProfile\ChromeMultiProfile.exe
echo   Archive:    %ZIP_PATH%
endlocal
