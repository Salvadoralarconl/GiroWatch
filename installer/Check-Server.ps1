<#
Checks whether this Windows server can run GiroWatch. Changes nothing, and needs no admin rights.
Run through Check-Server.cmd from the extracted package.
#>
param([int]$Port = 8765, [string]$ShareHost = '172.21.10.3', [string]$Share = '\\ghq-db\RAID0\GIROSOL')
$script:failed = 0

function Report([bool]$ok, [string]$name, [string]$detail) {
    if ($ok) { Write-Host "[ OK ] $name - $detail" -ForegroundColor Green }
    else { $script:failed++; Write-Host "[FAIL] $name - $detail" -ForegroundColor Red }
}

$os = Get-CimInstance Win32_OperatingSystem
$computer = Get-CimInstance Win32_ComputerSystem
Report ([Environment]::Is64BitOperatingSystem -and [int]$os.BuildNumber -ge 14393) 'Windows' "$($os.Caption), build $($os.BuildNumber) (needs 64-bit Server 2016 or newer)"
Report ($PSVersionTable.PSVersion.Major -ge 5) 'PowerShell' "$($PSVersionTable.PSVersion) (needs 5 or newer)"
foreach ($module in 'ScheduledTasks', 'NetSecurity') {
    Report ([bool](Get-Module -ListAvailable $module)) "$module module" 'used to create the startup task and firewall rule'
}
foreach ($tool in 'robocopy.exe', 'icacls.exe') {
    Report ([bool](Get-Command $tool -ErrorAction SilentlyContinue)) $tool 'used to copy files and protect the data folder'
}
Report (Test-Path "$env:WINDIR\System32\ucrtbase.dll") 'Universal C Runtime' 'needed by the bundled Python'

$free = [math]::Round((Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$env:SystemDrive'").FreeSpace / 1GB, 1)
Report ($free -ge 2) 'Disk space' "$free GB free on $env:SystemDrive (needs 2 GB)"
Report ($computer.PartOfDomain) 'Domain' "$($computer.Domain) (a domain account is needed to read the logs)"

$used = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
$owner = if ($used) { (Get-Process -Id $used[0].OwningProcess -ErrorAction SilentlyContinue).ProcessName }
Report (-not $used) "Port $Port" $(if ($used) { "already used by $owner (fine if that is GiroWatch)" } else { 'free' })

$client = New-Object Net.Sockets.TcpClient
try { $reached = $client.ConnectAsync($ShareHost, 445).Wait(3000) } catch { $reached = $false } finally { $client.Close() }
Report $reached 'Log server' "$ShareHost port 445 (file sharing)"
Report (Test-Path $Share) 'Log share' "$Share as $env:USERDOMAIN\$env:USERNAME"

$python = Join-Path $PSScriptRoot 'runtime\python.exe'
if (Test-Path $python) {
    $version = & $python -c "import sqlite3, platform; print(platform.python_version())" 2>$null
    Report ($LASTEXITCODE -eq 0) 'Bundled Python' $(if ($LASTEXITCODE -eq 0) { "runs, Python $version" } else { 'would not start' })
} else {
    Write-Host '[SKIP] Bundled Python - run this from the extracted package to test it'
}

Write-Host "Time zone: $((Get-TimeZone).Id). It must match the logs (Eastern on the current PC)."
Write-Host ''
if ($script:failed) { Write-Host "$script:failed check(s) need attention." -ForegroundColor Red }
else { Write-Host 'Everything GiroWatch needs is here.' -ForegroundColor Green }
