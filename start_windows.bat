@echo off
chcp 65001 >nul
setlocal

set "SCRIPT_DIR=%~dp0"
set "PS_SCRIPT=%SCRIPT_DIR%scripts\windows_setup.ps1"

if not exist "%PS_SCRIPT%" (
    echo [ERROR] Setup script not found: "%PS_SCRIPT%"
    echo Make sure you extracted the full Flowdow ZIP archive into a folder before running start_windows.bat.
    pause
    exit /b 1
)

where powershell.exe >nul 2>&1
if errorlevel 1 (
    echo [ERROR] powershell.exe was not found on this Windows system.
    pause
    exit /b 1
)

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%PS_SCRIPT%" %*
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] Setup finished with exit code %EXIT_CODE%.
    pause
    exit /b %EXIT_CODE%
)

exit /b 0

