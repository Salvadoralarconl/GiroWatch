<#
Removes GiroWatch for the person running it. Keeps the data folder unless -RemoveData is given.
  powershell -ExecutionPolicy Bypass -File "%LOCALAPPDATA%\Programs\GiroWatch\Uninstall-GiroWatch.ps1" [-RemoveData]
#>
param([switch]$RemoveData)
$programDir = Join-Path $env:LOCALAPPDATA 'Programs\GiroWatch'
$dataDir = Join-Path $env:LOCALAPPDATA 'GiroWatch'

Get-CimInstance Win32_Process -Filter "Name='GiroWatch.exe' OR Name='python.exe' OR Name='pythonw.exe'" |
    Where-Object { $_.ExecutablePath -like "$programDir\*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Remove-Item (Join-Path ([Environment]::GetFolderPath('Programs')) 'GiroWatch') -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath('Desktop')) 'GiroWatch.lnk') -Force -ErrorAction SilentlyContinue
# This script lives in the program folder, so remove the folder after it exits.
Start-Process cmd.exe -ArgumentList '/c', "timeout /t 2 >nul & rmdir /s /q `"$programDir`"" -WindowStyle Hidden

if ($RemoveData) {
    Remove-Item $dataDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host 'GiroWatch and its data were removed.'
} else {
    Write-Host "GiroWatch was removed. Your data is kept in $dataDir (run again with -RemoveData to delete it)."
}
