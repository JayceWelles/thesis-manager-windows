@echo off
setlocal
chcp 65001 >nul
set "SVC_EXE=%~dp0..\service\ThesisManagerService.exe"
if not exist "%SVC_EXE%" (
  echo [ERROR] WinSW executable not found: %SVC_EXE%
  pause
  exit /b 1
)
echo [INFO] Installing and starting Windows Service ThesisManager...
"%SVC_EXE%" stop >nul 2>&1
"%SVC_EXE%" uninstall >nul 2>&1
"%SVC_EXE%" install
if errorlevel 1 (
  echo [ERROR] Service installation failed. Please run as Administrator.
  pause
  exit /b 1
)
"%SVC_EXE%" start
if errorlevel 1 (
  echo [WARN] Service installed, but failed to start. Check logs\service for details.
  pause
  exit /b 1
)
echo [OK] Windows Service ThesisManager installed and started.
pause
exit /b 0
