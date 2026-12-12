@echo off
setlocal
chcp 65001 >nul
set "ROOT_DIR=%~dp0.."
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8:replace"
set "PYTHONNOUSERSITE=1"
echo [INFO] Reinstalling Python dependencies offline from local wheels...
"%ROOT_DIR%\python\python.exe" -m pip install --isolated --no-index --find-links "%ROOT_DIR%\wheels" --no-cache-dir --disable-pip-version-check --no-warn-script-location --only-binary=:all: --force-reinstall -r "%ROOT_DIR%\backend\requirements.txt"
if errorlevel 1 (
  echo [ERROR] Offline dependency repair failed.
  pause
  exit /b 1
)
echo [OK] Offline dependency verification succeeded.
pause
exit /b 0
