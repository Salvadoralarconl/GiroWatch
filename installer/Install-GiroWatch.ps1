<#
Installs GiroWatch on a Windows server. Run through Install.cmd as Administrator.
Running it again upgrades the program and keeps existing data and settings.
#>
param(
    [string]$InstallDir = "$env:ProgramFiles\GiroWatch",
    [string]$DataDir = "$env:ProgramData\GiroWatch",
    [int]$Port = 8765,
    [string]$AllowedHosts,            # Comma separated names people browse to.
    [string]$AllowFrom = '172.21.0.0/16',
    [string]$ServiceAccount,          # DOMAIN\user with read access to the log share.
    [switch]$NoService                # Copy files only: no task, firewall rule or admin rights.
)
$ErrorActionPreference = 'Stop'
$package = $PSScriptRoot
$taskName = 'GiroWatch'
$share = (Get-Content "$package\share.txt" -TotalCount 1).Trim()

function Resolve-Account([string]$name) {
    # Accepts user, DOMAIN\user, .\user or user@domain, and returns the full DOMAIN\user name.
    $name = $name.Trim()
    if ($name -like '.\*') { $name = "$env:COMPUTERNAME\$($name.Substring(2))" }
    $names = @($name)
    if ($name -and $name -notmatch '[\\@]') {
        # Domain accounts come first: a local account usually cannot read the network share.
        $computer = Get-CimInstance Win32_ComputerSystem
        if ($computer.PartOfDomain) { $names = @("$($computer.Domain.Split('.')[0])\$name", $name) }
    }
    foreach ($candidate in $names) {
        try {
            $sid = (New-Object Security.Principal.NTAccount($candidate)).Translate([Security.Principal.SecurityIdentifier])
            $full = $sid.Translate([Security.Principal.NTAccount]).Value
            # A bare domain name also resolves, but it is not an account that can sign in.
            if ($full -match '\\.+$') { return $full }
        } catch {}
    }
    return $null
}

function Test-ServiceLogon([string]$account, [string]$secret, [string]$folder) {
    # A batch logon is how the task will sign in, so this checks the same thing the task needs.
    if (-not ('GiroLogon' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class GiroLogon {
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool LogonUser(string user, string domain, string password, int type, int provider, out IntPtr token);
    [DllImport("kernel32.dll")]
    public static extern bool CloseHandle(IntPtr handle);
    public static int Check(string user, string domain, string password, out IntPtr token) {
        return LogonUser(user, domain, password, 4, 0, out token) ? 0 : Marshal.GetLastWin32Error();
    }
}
'@
    }
    $domain, $user = $account -split '\\', 2
    $token = [IntPtr]::Zero
    $code = [GiroLogon]::Check($user, $domain, $secret, [ref]$token)
    $canRead = $null
    if ($code -eq 0) {
        $context = (New-Object Security.Principal.WindowsIdentity($token)).Impersonate()
        try { $canRead = [IO.Directory]::Exists($folder) } finally {
            $context.Undo()
            [GiroLogon]::CloseHandle($token) | Out-Null
        }
    }
    @{ Code = $code; CanRead = $canRead }
}

function Get-ServiceLogin([string]$account, [string]$folder) {
    # Three tries at most, so a mistyped password cannot lock the account.
    foreach ($attempt in 1..3) {
        if (-not $account) { $account = Read-Host 'Account that can read the log share (DOMAIN\user)' }
        $resolved = Resolve-Account $account
        if (-not $resolved) {
            Write-Warning "Windows cannot find the account '$account'. Enter it as DOMAIN\user."
            $account = ''
            continue
        }
        $secure = Read-Host "Password for $resolved" -AsSecureString
        $secret = (New-Object Net.NetworkCredential('', $secure)).Password
        if (-not $secret) {
            Write-Warning 'The password was empty. Characters do not appear while you type, so type it and press Enter.'
            continue
        }
        $result = Test-ServiceLogon $resolved $secret $folder
        if ($result.Code -eq 0 -or $result.Code -eq 1385) {
            if ($result.Code -eq 1385) {
                Write-Warning "$resolved is missing 'Log on as a batch job'. If GiroWatch does not start, add it in Local Security Policy."
            }
            return @{ Account = $resolved; Password = $secret; CanRead = $result.CanRead }
        }
        if ($result.Code -eq 1326) {
            Write-Warning "That password is not correct for $resolved."
            continue
        }
        throw "Windows refused $resolved : $((New-Object ComponentModel.Win32Exception($result.Code)).Message)"
    }
    throw 'Too many tries, so nothing was changed. Run Install.cmd again.'
}

if (-not $NoService) {
    $identity = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Right-click Install.cmd and choose Run as administrator.'
    }
    $login = Get-ServiceLogin $ServiceAccount $share
    $ServiceAccount = $login.Account
    Write-Host "Signed in as $ServiceAccount."

    # Stop any earlier version so its files can be replaced.
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $taskName
        Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
            Where-Object { $_.ExecutablePath -like "$InstallDir\*" } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    }
}

Write-Host "Copying program to $InstallDir"
foreach ($folder in 'runtime', 'app') {
    robocopy "$package\$folder" "$InstallDir\$folder" /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Could not copy $folder (robocopy code $LASTEXITCODE)." }
}
Copy-Item "$package\Uninstall-GiroWatch.ps1" $InstallDir -Force

New-Item -ItemType Directory -Force "$DataDir\web_data" | Out-Null
if (Test-Path "$DataDir\web_data\accounts.sqlite3") {
    Write-Host 'Keeping the existing data.'
} else {
    Write-Host "Importing data to $DataDir"
    Copy-Item "$package\data\*" $DataDir -Recurse -Force
}

$settingsPath = "$DataDir\server_settings.json"
$settings = @{ host = '0.0.0.0'; port = $Port; allowed_hosts = ''; webmonitor = "$share\ERRORLOG\WEBMONITOR" }
if (Test-Path $settingsPath) {
    $saved = Get-Content $settingsPath -Raw | ConvertFrom-Json
    $settings.allowed_hosts = $saved.allowed_hosts
    if (-not $PSBoundParameters.ContainsKey('Port')) { $settings.port = $saved.port }
}
if ($AllowedHosts) { $settings.allowed_hosts = $AllowedHosts }
if (-not $settings.allowed_hosts) {
    $names = @($env:COMPUTERNAME)
    try { $names += [Net.Dns]::GetHostEntry($env:COMPUTERNAME).HostName } catch {}
    $names += Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
        ForEach-Object { $_.IPAddress }
    $settings.allowed_hosts = ($names | Select-Object -Unique) -join ','
}
$settings | ConvertTo-Json | Set-Content $settingsPath -Encoding utf8

if ($NoService) {
    Write-Host 'Files copied. No task or firewall rule was created.'
    exit 0
}

# Accounts and log excerpts live here, so only the service account and admins may open it.
icacls $DataDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' "${ServiceAccount}:(OI)(CI)M" | Out-Null
if ($LASTEXITCODE) { throw "Could not give $ServiceAccount access to $DataDir." }

$action = New-ScheduledTaskAction -Execute "$InstallDir\runtime\python.exe" `
    -Argument "`"$InstallDir\app\run_server.py`" `"$DataDir`"" -WorkingDirectory "$InstallDir\app"
$trigger = New-ScheduledTaskTrigger -AtStartup
$options = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $options `
    -User $ServiceAccount -Password $login.Password -RunLevel Limited -Force | Out-Null
$login.Password = $null

Get-NetFirewallRule -DisplayName $taskName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $taskName -Direction Inbound -Action Allow -Protocol TCP `
    -LocalPort $settings.port -RemoteAddress $AllowFrom -Profile Domain, Private | Out-Null

Start-ScheduledTask -TaskName $taskName
$url = "http://127.0.0.1:$($settings.port)/api/account"
$ready = $false
foreach ($attempt in 1..30) {
    Start-Sleep 2
    try { Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 3 | Out-Null; $ready = $true; break } catch {}
}
if (-not $ready) {
    throw "GiroWatch did not start. Check $DataDir\logs\girowatch.log and the GiroWatch task in Task Scheduler."
}
Write-Host ''
Write-Host "GiroWatch is running. Open http://$($env:COMPUTERNAME):$($settings.port)"
Write-Host "Accepted addresses: $($settings.allowed_hosts)"
if ($login.CanRead -eq $false) {
    Write-Warning "$ServiceAccount cannot read $share, so GiroWatch will show no logs. Give it read access, or run Install.cmd again with an account that has it."
} elseif ($null -eq $login.CanRead) {
    Write-Warning "Could not check whether $ServiceAccount can read $share. Confirm logs appear on the Services page."
}
