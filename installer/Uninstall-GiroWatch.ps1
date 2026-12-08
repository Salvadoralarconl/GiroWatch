<#
Removes the GiroWatch program, task and firewall rule. Run as Administrator.
Data stays in the data folder (normally C:\ProgramData\GiroWatch) until you delete it.
#>
$ErrorActionPreference = 'Stop'
$installDir = $PSScriptRoot
if (Get-ScheduledTask -TaskName 'GiroWatch' -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName 'GiroWatch'
    Unregister-ScheduledTask -TaskName 'GiroWatch' -Confirm:$false
}
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.ExecutablePath -like "$installDir\*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Get-NetFirewallRule -DisplayName 'GiroWatch' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Set-Location $env:TEMP
Remove-Item $installDir -Recurse -Force
Write-Host 'GiroWatch was removed. Its data folder was kept.'
