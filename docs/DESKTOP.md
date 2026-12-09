# GiroWatch for your PC

## Install

1. Extract this zip anywhere (for example your Downloads folder).
2. Double-click **Install.cmd**. No administrator rights are needed.
3. Open **GiroWatch** from the desktop or the Start menu. There is no sign-in: it opens straight away.

GiroWatch comes with the team's configuration already set up: the payer interfaces and web services, the
Operations and Agents logs, their error rules, Contacts and the Logs library.

## Good to know

- GiroWatch opens in its own window. It keeps scanning in the background after you close the window;
  **Stop GiroWatch** in the Start menu ends it. It starts again the next time you open GiroWatch.
- There are no accounts or passwords. GiroWatch only answers on this PC (127.0.0.1), so nobody else on the
  network can open your copy.
- Your history, Resolved marks and any changes you make stay on your PC; they are not shared with
  other people's copies.
- Your PC needs read access to `\\ghq-db\RAID0\GIROSOL` and `\\logs.girosol.com\logrepo\payer-legacy\partners`.
  The installer warns you if it cannot open them.
- Installing a newer package updates the program and keeps your data.

## Where things are

| What | Where |
|---|---|
| Program | `%LOCALAPPDATA%\Programs\GiroWatch` |
| Your data and settings | `%LOCALAPPDATA%\GiroWatch\data` |
| Log of the background program | `%LOCALAPPDATA%\GiroWatch\data\logs\girowatch.log` |

## Uninstall

```
powershell -ExecutionPolicy Bypass -File "%LOCALAPPDATA%\Programs\GiroWatch\Uninstall-GiroWatch.ps1"
```

Add `-RemoveData` to delete your data as well.
