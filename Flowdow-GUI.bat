@echo off
chcp 65001 >nul
setlocal EnableExtensions

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%"

set "VENV_DIR=%SCRIPT_DIR%.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "VENV_PYW=%VENV_DIR%\Scripts\pythonw.exe"

rem Fast path: if venv already has GUI + runtime packages, launch immediately with no console.
if exist "%VENV_PY%" (
    "%VENV_PY%" -c "import django, waitress, PIL, pystray, tkinter" >nul 2>nul
    if "%ERRORLEVEL%"=="0" goto :launch_gui
)

echo [Flowdow] Preparing GUI launcher environment (first run setup)...

set "BASE_PY="
if exist "%VENV_PY%" set "BASE_PY=%VENV_PY%"

if not defined BASE_PY (
    for /f "delims=" %%I in ('py -3.12 -c "import sys; print(sys.executable)" 2^>nul') do (
        if not defined BASE_PY set "BASE_PY=%%I"
    )
)
if not defined BASE_PY (
    for /f "delims=" %%I in ('py -3 -c "import sys; print(sys.executable) if sys.version_info >= (3, 12) else sys.exit(1)" 2^>nul') do (
        if not defined BASE_PY set "BASE_PY=%%I"
    )
)
if not defined BASE_PY (
    for /f "delims=" %%I in ('where python.exe 2^>nul') do (
        if not defined BASE_PY (
            "%%I" -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
            if not errorlevel 1 set "BASE_PY=%%I"
        )
    )
)
if not defined BASE_PY (
    for %%P in (
        "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
        "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
        "%ProgramFiles%\Python312\python.exe"
        "%ProgramFiles%\Python313\python.exe"
    ) do (
        if not defined BASE_PY if exist "%%~P" set "BASE_PY=%%~P"
    )
)

if not defined BASE_PY (
    where winget.exe >nul 2>nul
    if not errorlevel 1 (
        echo [Flowdow] Python 3.12+ not found. Installing Python 3.12 per-user via winget...
        winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
        if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
            set "BASE_PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
        )
    )
)

if not defined BASE_PY (
    echo.
    echo [ERROR] Python 3.12 or newer was not found on this PC.
    echo Install Python 3.12+ from https://www.python.org/downloads/windows/
    echo or run start_windows.bat which installs Python automatically.
    pause
    exit /b 1
)

if not exist "%VENV_PY%" (
    echo [Flowdow] Creating virtual environment in ".venv"...
    "%BASE_PY%" -m venv "%VENV_DIR%"
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

echo [Flowdow] Installing Flowdow GUI dependencies...
"%VENV_PY%" -m pip install --upgrade pip >nul 2>nul
"%VENV_PY%" -m pip install -e ".[desktop]"
if errorlevel 1 (
    echo [Flowdow] Retrying with base GUI dependencies...
    "%VENV_PY%" -m pip install -e ".[gui]"
    if errorlevel 1 (
        echo [ERROR] Dependency installation failed. Check internet connection or logs above.
        pause
        exit /b 1
    )
)

"%VENV_PY%" -c "import django, waitress, PIL, pystray, tkinter" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Required Python GUI/Tkinter modules failed to load.
    pause
    exit /b 1
)

:launch_gui
if exist "%VENV_PYW%" (
    start "" "%VENV_PYW%" -m launcher.gui
) else (
    start "" "%VENV_PY%" -m launcher.gui
)
exit /b 0
