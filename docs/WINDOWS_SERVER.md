# Installing GiroWatch on a Windows server

The package includes its own Python, so the server needs nothing else installed.
It needs 64-bit Windows Server 2016 or newer, and must reach `\\ghq-db\RAID0`.
Double-click `Check-Server.cmd` in the extracted package to check all of this
first. It changes nothing and needs no admin rights.

## Install

1. Copy `GiroWatch-Setup.zip` to the server and extract it.
2. Right-click `Install.cmd` and choose **Run as administrator**.
3. Enter a domain account that can read `\\ghq-db\RAID0\GIROSOL`, then its password.
   The password does not show as you type. The installer checks both before it
   changes anything, and warns if the account cannot read the share. GiroWatch
   runs as this account, so it needs "Log on as a batch job" on the server.
4. Open `http://<server>:8765` from another PC and sign in with your usual account.
5. Check that logs appear on Home and Services.

The installer creates a `GiroWatch` task that starts with the server and restarts
after a failure, plus a firewall rule for 172.21.0.0/16. The program goes in
`C:\Program Files\GiroWatch`. Data goes in `C:\ProgramData\GiroWatch`, which only
administrators and the service account can open.

Options go after `Install.cmd` in a command prompt, for example
`Install.cmd -Port 9000 -AllowFrom 172.21.10.0/24 -AllowedHosts "gserv,gserv.girosol.local"`.
By default the browser may use the server's name or any of its IP addresses.

## What moves and what does not

Accounts, profiles, contacts and saved statuses move. Log locations change from
`S:\GIROSOL` to `\\ghq-db\RAID0\GIROSOL`, because mapped drives are not available
to background tasks. Home incidents, Service findings and their statuses, and run
counts rebuild from the logs on the first scans. Everyone signs in again.

Run, Restart and live Cam status are not moved: they control an application's
window, which a background task cannot see. Show in Explorer also opens nothing
for people using a browser on another PC.

The server's time zone must match the logs. The zip contains password hashes and
authenticator secrets, so delete it from the server after installing.

Traffic is plain HTTP, so keep the firewall rule limited to the office network.

## Day to day

| Task | How |
| --- | --- |
| See what went wrong | `C:\ProgramData\GiroWatch\logs\girowatch.log` |
| Stop or start | Task Scheduler, or `Stop-ScheduledTask GiroWatch` and `Start-ScheduledTask GiroWatch` |
| Upgrade | Extract a newer package and run `Install.cmd`; data and settings stay |
| Change the account's password | Run `Install.cmd` again |
| Uninstall | Run `C:\Program Files\GiroWatch\Uninstall-GiroWatch.ps1` as administrator; data stays |

## Building the package

On the PC with GiroWatch:

```powershell
powershell -ExecutionPolicy Bypass -File installer\Build-Installer.ps1
```

This writes `output\GiroWatch-Setup.zip` from the current code and settings.
