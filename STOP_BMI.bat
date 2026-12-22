@echo off
setlocal
set "PROJECT_ROOT=%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PROJECT_ROOT%scripts\stop_bmi.ps1"
set "BMI_EXIT=%ERRORLEVEL%"
echo.
pause
exit /b %BMI_EXIT%
