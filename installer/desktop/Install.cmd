@echo off
rem Installs GiroWatch for you on this PC. No administrator rights needed.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-GiroWatch.ps1"
if errorlevel 1 (
  echo.
  echo GiroWatch could not be installed. See the message above.
)
pause
