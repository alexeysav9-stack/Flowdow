@echo off
chcp 65001 >nul
setlocal

call "%~dp0start_windows.bat" -Stop %*
exit /b %ERRORLEVEL%
