@echo off
rem Run by GiroWatch-Setup.exe from its temporary folder: unpack GiroWatch and install it for this user.
set "PACKAGE=%TEMP%\GiroWatch-Setup-%RANDOM%%RANDOM%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "Expand-Archive -LiteralPath '%~dp0GiroWatch-Desktop.zip' -DestinationPath '%PACKAGE%' -Force; & '%PACKAGE%\Install-GiroWatch.ps1' -Quiet; $code = $LASTEXITCODE; Remove-Item -LiteralPath '%PACKAGE%' -Recurse -Force -ErrorAction SilentlyContinue; exit $code"
