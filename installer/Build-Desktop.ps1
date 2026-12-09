<#
Builds output\GiroWatch-Desktop.zip: GiroWatch for one person's PC, with this install's configuration.
Reads the live install without changing it.

What the package carries: the Python runtime, the program, and the configuration (payer folders and error
rules, web services, Operations and Agents sources, Contacts, the Logs library, scan settings), with
S:\GIROSOL paths rewritten to the share's network name so they work on any PC.
What it does not carry: accounts (the desktop copy has no sign-in), history and Resolved marks.

Give people the zip; they extract it and run Install.cmd. No administrator rights are needed.
#>
param(
    [string]$Prefix = 'S:\GIROSOL',
    [string]$Share = '\\ghq-db\RAID0\GIROSOL',
    [string]$Output = "$PSScriptRoot\..\output"
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot\..").Path
$python = "$root\.venv\Scripts\python.exe"
New-Item -ItemType Directory -Force $Output | Out-Null
$stage = Join-Path (Resolve-Path $Output).Path 'GiroWatch-Desktop'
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
Copy-Tree "$root\web" "$stage\app\web"

Write-Host 'Making the app icon'
# A 256 px PNG inside an .ico file: Windows shows it for the shortcuts and the taskbar.
Add-Type -AssemblyName System.Drawing
$source = [Drawing.Image]::FromFile("$root\web\assets\logo.png")
$bitmap = New-Object Drawing.Bitmap 256, 256
$graphics = [Drawing.Graphics]::FromImage($bitmap)
$graphics.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$graphics.Clear([Drawing.Color]::Transparent)
$scale = [Math]::Min(256 / $source.Width, 256 / $source.Height)
$width = [int]($source.Width * $scale); $height = [int]($source.Height * $scale)
$graphics.DrawImage($source, [int]((256 - $width) / 2), [int]((256 - $height) / 2), $width, $height)
$png = New-Object IO.MemoryStream
$bitmap.Save($png, [Drawing.Imaging.ImageFormat]::Png)
$graphics.Dispose(); $bitmap.Dispose(); $source.Dispose()
$bytes = $png.ToArray()
$icon = New-Object IO.MemoryStream
$writer = New-Object IO.BinaryWriter $icon
$writer.Write([UInt16]0); $writer.Write([UInt16]1); $writer.Write([UInt16]1)                  # icon file, one image
$writer.Write([Byte]0); $writer.Write([Byte]0); $writer.Write([Byte]0); $writer.Write([Byte]0) # 256 x 256
$writer.Write([UInt16]1); $writer.Write([UInt16]32); $writer.Write([UInt32]$bytes.Length); $writer.Write([UInt32]22)
$writer.Write($bytes); $writer.Flush()
[IO.File]::WriteAllBytes("$stage\app\web\assets\girowatch.ico", $icon.ToArray())

Write-Host 'Exporting the configuration (no accounts, no history)'
& $python "$root\docker\export_data.py" --out "$stage\data" --prefix $Prefix --mount $Share --settings-only
if ($LASTEXITCODE) { throw 'The export failed.' }
# Each copy listens only on this PC, so it needs no accounts or passwords: sign-in is off.
@{ host = '127.0.0.1'; port = 8765; allowed_hosts = ''; webmonitor = "$Share\ERRORLOG\WEBMONITOR"; sign_in = $false } |
    ConvertTo-Json | Set-Content "$stage\data\server_settings.json" -Encoding utf8

# The installer checks that the PC can open the places GiroWatch reads.
$shares = @($Share)
$profiles = Get-Content "$stage\data\service_profiles.json" -Raw | ConvertFrom-Json
$shares += $profiles.services | ForEach-Object { $_.root } | Where-Object { $_ -like '\\*' -and $_ -notlike "$Share*" } |
    ForEach-Object { Split-Path $_ -Parent } | Select-Object -Unique
Set-Content "$stage\shares.txt" ($shares | Select-Object -Unique) -Encoding ascii

Copy-Item "$PSScriptRoot\desktop\Install.cmd", "$PSScriptRoot\desktop\Install-GiroWatch.ps1", "$PSScriptRoot\desktop\Uninstall-GiroWatch.ps1" $stage
Copy-Item "$root\docs\DESKTOP.md" "$stage\README.md"

Write-Host 'Compressing'
& $python -c "import shutil,sys; shutil.make_archive(sys.argv[1], 'zip', sys.argv[2])" $stage $stage
if ($LASTEXITCODE) { throw 'Compression failed.' }
Remove-Item $stage -Recurse -Force
Write-Host "Built $zip ($([math]::Round((Get-Item $zip).Length / 1MB)) MB)"
