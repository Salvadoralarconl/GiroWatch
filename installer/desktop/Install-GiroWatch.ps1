<#
Installs GiroWatch for the person running it: no administrator rights needed.
GiroWatch-Setup.exe runs this (through setup.cmd); Install.cmd in the extracted zip does the same.

  Program:   %LOCALAPPDATA%\Programs\GiroWatch   (GiroWatch.exe, WebView2 files, runtime\, app\; replaced on every install)
  Data:      %LOCALAPPDATA%\GiroWatch\data        (created once, then kept: history and your changes)
  Shortcuts: Start menu and desktop (GiroWatch)

Running it again with a newer package updates the program and keeps the data.
#>
param([switch]$Quiet)   # Quiet: no console prompts; finish with a message box (GiroWatch-Setup.exe).
$ErrorActionPreference = 'Stop'
$package = $PSScriptRoot
$programDir = Join-Path $env:LOCALAPPDATA 'Programs\GiroWatch'
$dataDir = Join-Path $env:LOCALAPPDATA 'GiroWatch\data'
$startMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'GiroWatch'
$desktop = [Environment]::GetFolderPath('Desktop')
Add-Type -AssemblyName System.Windows.Forms

function Show-Result([string]$text, [string]$kind = 'Information') {
    if ($Quiet) { [Windows.Forms.MessageBox]::Show($text, 'GiroWatch', 'OK', $kind) | Out-Null }
    else { Write-Host $text }
}

try {
    # An earlier GiroWatch may be running from the program folder: close it so its files can be replaced.
    Get-CimInstance Win32_Process -Filter "Name='GiroWatch.exe' OR Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { $_.ExecutablePath -like "$programDir\*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 500

    Write-Host "Copying GiroWatch to $programDir"
    foreach ($folder in 'runtime', 'app') {
        robocopy "$package\$folder" "$programDir\$folder" /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "Could not copy $folder (robocopy code $LASTEXITCODE)." }
    }
    Copy-Item "$package\GiroWatch.exe", "$package\girowatch.ico", "$package\*.dll", "$package\Uninstall-GiroWatch.ps1" $programDir -Force
    Copy-Item "$package\WebView2-LICENSE.txt" $programDir -Force -ErrorAction SilentlyContinue

    if (Test-Path (Join-Path $dataDir 'server_settings.json')) {
        Write-Host 'Keeping your existing GiroWatch data and settings.'
    } else {
        Write-Host "Setting up GiroWatch's configuration in $dataDir"
        New-Item -ItemType Directory -Force $dataDir | Out-Null
        Copy-Item "$package\data\*" $dataDir -Recurse -Force
    }

    $shell = New-Object -ComObject WScript.Shell
    function New-Shortcut([string]$path) {
        $link = $shell.CreateShortcut($path)
        $link.TargetPath = "$programDir\GiroWatch.exe"
        $link.WorkingDirectory = $programDir
        $link.IconLocation = "$programDir\GiroWatch.exe,0"
        $link.Description = 'GiroWatch: payer, Operations and Agents log monitoring'
        $link.Save()
    }
    New-Item -ItemType Directory -Force $startMenu | Out-Null
    Remove-Item "$startMenu\Stop GiroWatch.lnk" -Force -ErrorAction SilentlyContinue  # Replaced by Quit in the tray.
    New-Shortcut "$startMenu\GiroWatch.lnk"
    New-Shortcut "$desktop\GiroWatch.lnk"

    # A quick check that this PC can reach the logs GiroWatch reads.
    $shares = @(Get-Content "$package\shares.txt" -ErrorAction SilentlyContinue | Where-Object { $_.Trim() })
    $missing = @($shares | Where-Object { -not (Test-Path $_) })
    $text = "GiroWatch is installed.`n`nOpen it from the desktop or the Start menu. It keeps scanning in the tray when you close its window; right-click the tray icon and choose Quit to stop it."
    if ($missing) { $text += "`n`nThis PC cannot open these folders right now, so their logs will show as unavailable (ask IT for read access):`n" + ($missing -join "`n") }
    Show-Result $text $(if ($missing) { 'Warning' } else { 'Information' })
    Start-Process "$programDir\GiroWatch.exe"
} catch {
    Show-Result "GiroWatch could not be installed:`n`n$($_.Exception.Message)" 'Error'
    exit 1
}
