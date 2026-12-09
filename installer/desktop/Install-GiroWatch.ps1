<#
Installs GiroWatch for the person running it: no administrator rights needed.
Run through Install.cmd from the extracted GiroWatch-Desktop package.

  Program:   %LOCALAPPDATA%\Programs\GiroWatch   (replaced on every install)
  Data:      %LOCALAPPDATA%\GiroWatch\data        (created once, then kept: history and your changes)
  Shortcuts: Start menu (GiroWatch, Stop GiroWatch) and desktop (GiroWatch)

Running it again with a newer package updates the program and keeps the data.
#>
$ErrorActionPreference = 'Stop'
$package = $PSScriptRoot
$programDir = Join-Path $env:LOCALAPPDATA 'Programs\GiroWatch'
$dataDir = Join-Path $env:LOCALAPPDATA 'GiroWatch\data'
$startMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'GiroWatch'
$desktop = [Environment]::GetFolderPath('Desktop')

# An earlier copy may be running from the program folder: stop it so its files can be replaced.
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
    Where-Object { $_.ExecutablePath -like "$programDir\*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Write-Host "Copying GiroWatch to $programDir"
foreach ($folder in 'runtime', 'app') {
    robocopy "$package\$folder" "$programDir\$folder" /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Could not copy $folder (robocopy code $LASTEXITCODE)." }
}
Copy-Item "$package\Uninstall-GiroWatch.ps1" $programDir -Force

if (Test-Path (Join-Path $dataDir 'server_settings.json')) {
    Write-Host 'Keeping your existing GiroWatch data and settings.'
} else {
    Write-Host "Setting up GiroWatch's configuration in $dataDir"
    New-Item -ItemType Directory -Force $dataDir | Out-Null
    Copy-Item "$package\data\*" $dataDir -Recurse -Force
}

# Shortcuts start GiroWatch with pythonw, so no console window appears.
$shell = New-Object -ComObject WScript.Shell
function New-Shortcut([string]$path, [string]$arguments, [string]$description) {
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = "$programDir\runtime\pythonw.exe"
    $link.Arguments = "`"$programDir\app\desktop_launcher.py`" $arguments".Trim()
    $link.WorkingDirectory = "$programDir\app"
    $link.IconLocation = "$programDir\app\web\assets\girowatch.ico,0"
    $link.Description = $description
    $link.Save()
}
New-Item -ItemType Directory -Force $startMenu | Out-Null
New-Shortcut "$startMenu\GiroWatch.lnk" '' 'Open GiroWatch'
New-Shortcut "$startMenu\Stop GiroWatch.lnk" '--stop' 'Stop GiroWatch scanning in the background'
New-Shortcut "$desktop\GiroWatch.lnk" '' 'Open GiroWatch'

# A quick check that this PC can reach the logs GiroWatch reads.
$shares = @(Get-Content "$package\shares.txt" -ErrorAction SilentlyContinue | Where-Object { $_.Trim() })
$missing = @($shares | Where-Object { -not (Test-Path $_) })

Write-Host ''
Write-Host 'GiroWatch is installed. Open it from the desktop or the Start menu.' -ForegroundColor Green
Write-Host 'There is no sign-in: GiroWatch only runs on this PC.'
foreach ($share in $missing) {
    Write-Warning "This PC cannot open $share right now, so logs there will show as unavailable. Ask IT for read access."
}
Write-Host ''
$answer = Read-Host 'Open GiroWatch now? (Y/n)'
if ($answer -notmatch '^[nN]') { Start-Process "$startMenu\GiroWatch.lnk" }
