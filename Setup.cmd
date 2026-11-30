@echo off
rem Setup / update: double-click. No admin rights needed.
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "& ([ScriptBlock]::Create([IO.File]::ReadAllText('%~dp0tools\install.ps1'))) -Source '%~dp0.'"
if errorlevel 1 (
  echo.
  echo Setup could not finish. Check the message above.
)
echo.
pause
