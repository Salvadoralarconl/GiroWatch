<#
Builds output\GiroWatch-Setup.zip on this PC. Reads the live install without changing it.
The zip contains password hashes and authenticator secrets, so keep it private.
#>
param(
    [string]$Share = '\\ghq-db\RAID0\GIROSOL',
    [string]$Output = "$PSScriptRoot\..\output"
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot\..").Path
$python = "$root\.venv\Scripts\python.exe"
$stage = Join-Path (Resolve-Path $Output).Path 'GiroWatch-Setup'
$zip = "$stage.zip"
$base = ((Get-Content "$root\.venv\pyvenv.cfg" | Where-Object { $_ -match '^home' }) -split '=', 2)[1].Trim()

function Copy-Tree($from, $to, [string[]]$skipFolders = @(), [string[]]$skipFiles = @()) {
    robocopy $from $to /E /NFL /NDL /NJH /NJS /NP /XD __pycache__ @skipFolders /XF @skipFiles | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Could not copy $from (robocopy code $LASTEXITCODE)." }
}

if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
if (Test-Path $zip) { Remove-Item $zip -Force }

Write-Host 'Copying the Python runtime'
Copy-Tree $base "$stage\runtime" -skipFolders @(
    "$base\include", "$base\libs", "$base\Scripts", "$base\tcl", "$base\Lib\site-packages", "$base\Lib\test",
    "$base\Lib\tkinter", "$base\Lib\idlelib", "$base\Lib\turtledemo", "$base\Lib\ensurepip", "$base\Lib\venv"
) -skipFiles @('_tkinter.pyd', 'tcl*.dll', 'tk*.dll')
# GiroWatch uses only the Python standard library: no third-party packages are bundled.
New-Item -ItemType Directory "$stage\runtime\Lib\site-packages" -Force | Out-Null

Write-Host 'Copying GiroWatch'
New-Item -ItemType Directory "$stage\app" | Out-Null
Get-ChildItem "$root\*.py" | Where-Object { $_.Name -notlike '*_colab*' } | Copy-Item -Destination "$stage\app"
Copy-Item "$root\cam_control.ps1", "$root\cam_accessibility.cs" "$stage\app"
Copy-Tree "$root\web" "$stage\app\web"

Write-Host 'Exporting settings and accounts'
& $python "$root\docker\export_data.py" --out "$stage\data" --mount $Share
if ($LASTEXITCODE) { throw 'The export failed.' }

Set-Content "$stage\share.txt" $Share -Encoding ascii
Copy-Item "$PSScriptRoot\Install.cmd", "$PSScriptRoot\Install-GiroWatch.ps1", "$PSScriptRoot\Uninstall-GiroWatch.ps1", "$PSScriptRoot\Check-Server.cmd", "$PSScriptRoot\Check-Server.ps1" $stage
Copy-Item "$root\docs\WINDOWS_SERVER.md" "$stage\README.md"

Write-Host 'Compressing'
& $python -c "import shutil,sys; shutil.make_archive(sys.argv[1], 'zip', sys.argv[2])" $stage $stage
if ($LASTEXITCODE) { throw 'Compression failed.' }
Remove-Item $stage -Recurse -Force
Write-Host "Built $zip ($([math]::Round((Get-Item $zip).Length / 1MB)) MB)"
