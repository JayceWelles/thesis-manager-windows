@echo off
setlocal
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\check-libreoffice.ps1" %*
exit /b %ERRORLEVEL%
