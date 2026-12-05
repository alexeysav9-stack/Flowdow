@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion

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

rem Inspect the original arguments so a Local Mode retry keeps the user's choices.
set "HAS_NOPAUSE=0"
set "HAS_STOP=0"
set "HAS_LOCAL=0"
set "RETRY_EXTRA="
:parse_args
if "%~1"=="" goto :args_done
if /I "%~1"=="-NoPause" (
    set "HAS_NOPAUSE=1"
) else if /I "%~1"=="-Stop" (
    set "HAS_STOP=1"
) else if /I "%~1"=="-NoBrowser" (
    set "RETRY_EXTRA=!RETRY_EXTRA! -NoBrowser"
) else if /I "%~1"=="-SkipAdminPrompt" (
    set "RETRY_EXTRA=!RETRY_EXTRA! -SkipAdminPrompt"
) else if /I "%~1"=="-Lang" (
    if not "%~2"=="" set "RETRY_EXTRA=!RETRY_EXTRA! -Lang %~2"
    shift
) else if /I "%~1"=="-Mode" (
    if /I "%~2"=="local" set "HAS_LOCAL=1"
    shift
) else if /I "%~1"=="-Mode:local" (
    set "HAS_LOCAL=1"
)
shift
goto :parse_args
:args_done

"%PS_EXE%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%PS_SCRIPT%" %*
set "EXIT_CODE=%ERRORLEVEL%"

if "%EXIT_CODE%"=="0" exit /b 0

echo.
echo [ERROR] Setup finished with exit code %EXIT_CODE%.
if "%HAS_STOP%"=="1" exit /b %EXIT_CODE%
if "%HAS_NOPAUSE%"=="1" goto :finish_error
if "%HAS_LOCAL%"=="1" goto :finish_error

echo.
echo If Docker is outdated, not running, or cannot be repaired without
echo administrator rights, Flowdow can run in Local Mode (Python + SQLite).
echo Local Mode does not need Docker and does not need administrator rights.
echo.
set "RETRY_LOCAL="
set /p "RETRY_LOCAL=Retry now in Local Mode? [Y/n]: "
if /I "%RETRY_LOCAL%"=="n" goto :finish_error
if /I "%RETRY_LOCAL%"=="no" goto :finish_error

echo.
echo Restarting setup in Local Mode...
"%PS_EXE%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%PS_SCRIPT%" -Mode local%RETRY_EXTRA%
set "EXIT_CODE=%ERRORLEVEL%"
if "%EXIT_CODE%"=="0" exit /b 0

:finish_error
echo.
echo [ERROR] Setup did not complete. Full setup log: "%TEMP%\flowdow_windows_setup.log"
if "%HAS_NOPAUSE%"=="0" pause
exit /b %EXIT_CODE%
