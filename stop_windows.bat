@echo off
chcp 65001 >nul
setlocal EnableExtensions

rem Stop Flowdow without asking for input or opening a browser.
call "%~dp0start_windows.bat" -Stop -NoPause
exit /b %ERRORLEVEL%
