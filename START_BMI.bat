@echo off
setlocal
set "PROJECT_ROOT=%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PROJECT_ROOT%scripts\start_bmi.ps1" %*
set "BMI_EXIT=%ERRORLEVEL%"
if not "%BMI_EXIT%"=="0" (
  echo.
  echo Startup failed. Review the logs directory for details.
) else (
  echo.
  echo The system is running in the background.
)
exit /b %BMI_EXIT%
