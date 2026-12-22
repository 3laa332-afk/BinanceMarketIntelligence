@echo off
setlocal
set "PROJECT_ROOT=%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PROJECT_ROOT%scripts\stop_bmi.ps1" -Quiet
if errorlevel 2 (
  echo Restart stopped because shutdown failed.
  exit /b 2
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PROJECT_ROOT%scripts\start_bmi.ps1" %*
set "BMI_EXIT=%ERRORLEVEL%"
if not "%BMI_EXIT%"=="0" (
  echo.
  echo Restart failed. Review the logs directory for details.
) else (
  echo.
  echo The system is running in the background.
)
exit /b %BMI_EXIT%
