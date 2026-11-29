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

set "PS_EXE="
for /f "delims=" %%I in ('where powershell.exe 2^>nul') do (
    if not defined PS_EXE set "PS_EXE=%%I"
)
if not defined PS_EXE if exist "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" (
    set "PS_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
)
if not defined PS_EXE (
    for /f "delims=" %%I in ('where pwsh.exe 2^>nul') do (
        if not defined PS_EXE set "PS_EXE=%%I"
    )
)
if not defined PS_EXE (
    echo [ERROR] Neither powershell.exe nor pwsh.exe was found on this Windows system.
    pause
    exit /b 1
)

"%PS_EXE%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%PS_SCRIPT%" %*
set "EXIT_CODE=%ERRORLEVEL%"

set "HAS_NOPAUSE=0"
for %%A in (%*) do (
    if /I "%%~A"=="-NoPause" set "HAS_NOPAUSE=1"
)

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] Setup finished with exit code %EXIT_CODE%.
    if "%HAS_NOPAUSE%"=="0" pause
    exit /b %EXIT_CODE%
)

exit /b 0
