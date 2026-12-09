<#
Builds output\GiroWatch-Setup.exe (and GiroWatch-Desktop.zip): GiroWatch for one person's PC, with this
install's configuration. GiroWatch.exe is the desktop application; the installer puts it in the Start menu.
Reads the live install without changing it.

What the package carries: the Python runtime, the program, and the configuration (payer folders and error
rules, web services, Operations and Agents sources, Contacts, the Logs library, scan settings), with
S:\GIROSOL paths rewritten to the share's network name so they work on any PC.
What it does not carry: accounts (the desktop copy has no sign-in), history and Resolved marks.

Give people GiroWatch-Setup.exe: they double-click it, and GiroWatch is installed and opens. No administrator
rights are needed. (The zip, extracted, installs the same way with Install.cmd.)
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

Write-Host 'Building GiroWatch.exe'
# The desktop application: its own window (Microsoft WebView2), tray icon, and the scanner started with it.
# Compiled with the C# compiler that comes with Windows (.NET Framework 4.x); WebView2 files from installer\desktop\webview2.
$webview = "$PSScriptRoot\desktop\webview2"
$framework = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319"
& $python "$PSScriptRoot\desktop\make_icon.py" "$stage\girowatch.ico"
if ($LASTEXITCODE) { throw 'The icon could not be made.' }
& "$framework\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ "/out:$stage\GiroWatch.exe" "/win32icon:$stage\girowatch.ico" `
    "/r:$webview\Microsoft.Web.WebView2.Core.dll" "/r:$webview\Microsoft.Web.WebView2.WinForms.dll" `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll "/r:$framework\WPF\WindowsBase.dll" "$PSScriptRoot\desktop\GiroWatch.cs"
if ($LASTEXITCODE) { throw 'GiroWatch.exe did not compile.' }
# girowatch.ico stays beside GiroWatch.exe: the window and tray load every size from it.
Copy-Item "$webview\*.dll" $stage
Copy-Item "$webview\LICENSE.txt" "$stage\WebView2-LICENSE.txt"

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

Write-Host 'Making GiroWatch-Setup.exe'
# IExpress (built into Windows) wraps the zip and setup.cmd into one program people double-click.
$setup = Join-Path (Split-Path $zip) 'GiroWatch-Setup.exe'
$work = Join-Path $env:TEMP "girowatch-iexpress-$PID"
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory $work | Out-Null
Copy-Item $zip "$work\GiroWatch-Desktop.zip"
Copy-Item "$PSScriptRoot\desktop\setup.cmd" "$work\setup.cmd"
if (Test-Path $setup) { Remove-Item $setup -Force }
@"
[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=1
HideExtractAnimation=1
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=
DisplayLicense=
FinishMessage=
TargetName=$setup
FriendlyName=GiroWatch Setup
AppLaunched=cmd /c setup.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
SourceFiles=SourceFiles
[Strings]
FILE0="GiroWatch-Desktop.zip"
FILE1="setup.cmd"
[SourceFiles]
SourceFiles0=$work\
[SourceFiles0]
%FILE0%=
%FILE1%=
"@ | Set-Content "$work\setup.sed" -Encoding ascii
Start-Process "$env:WINDIR\System32\iexpress.exe" -ArgumentList '/N', '/Q', "$work\setup.sed" -Wait -WindowStyle Hidden
Remove-Item $work -Recurse -Force
if (-not (Test-Path $setup)) { throw 'IExpress did not create GiroWatch-Setup.exe.' }
Write-Host "Built $setup ($([math]::Round((Get-Item $setup).Length / 1MB)) MB)"
