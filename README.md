# GiroWatch

**A local Windows dashboard that turns application logs into a clearer view of runs, orders, and incidents.**

GiroWatch combines configurable error rules, one place for every log, a search
across all of them that names the payer behind each match, and Windows application
integration to help operators monitor multiple processing interfaces. Four fictional desktop applications are included for
testing the workflow without connecting to live business systems.

## Why GiroWatch was created

Monitoring multiple desktop processing applications often means watching a wall
of separate windows, opening daily log files, and searching repeated messages to
understand what happened. Each application can use a different log format, and
one order can appear in several processing cycles.

A green application window or a completed cycle does not necessarily mean every
order succeeded. Likewise, a line containing `Success (OK)` can contain a response
payload that reports a business failure. Operators need the surrounding context,
not just a matching word or an isolated error line.

GiroWatch was created to reduce that manual investigation. Its goals are to:

- Bring application health and incidents into one dashboard.
- Keep every log (payer apps, Operations, Agents, reference logs) on one page.
- Search all of them at once and show which payer a match belongs to.
- Preserve the context needed to investigate repeated attempts and failures.
- Show live activity separately from the last assessed log result.
- Offer optional access to existing application Run and Restart controls.
- Keep log processing local, using only the Python standard library.

GiroWatch supports monitoring and investigation. It does not replace the source
applications, their transaction systems, or their developers' diagnostics.

## Features

| Area | What it provides |
| --- | --- |
| Home | System health, active incidents, and today's error log. |
| Logs | One page for every log: payer apps (status from their error rules), Operations and Agents (read-only monitoring of `ERRORLOG`, see [docs/SERVICES_MONITORING.md](docs/SERVICES_MONITORING.md)), and the Logs reference library. |
| Live activity | Countdown badges and animated status rings for connected applications. |
| Search | Searches every log for an order number, payer code or any text over a date range, shows the lines around each match, and identifies the payer from the payer list. |
| Incident review | Severity, active/resolved status, supporting log lines, and configurable explanatory messages. |
| Configuration | Per-application error rules, log folders and application controls; the payer list; Log sources settings. |
| Actions | Individual Scan, Logs, Run, and Restart actions where supported and configured. |
| Contacts | Application-specific support and payer contact information stored locally. |
| Settings | Automatic scanning, quiet periods, in-app notifications, light/dark/system themes, and 80%/100%/120% display sizes. |

## Search and the payer list

Search reads every log GiroWatch knows about: each payer app's log folder,
every Operations and Agents source, and every entry in the Logs library. It
matches the text you type as a whole word (searching `ABC12` does not return
`ABC123`), from today by default or over a date range of up to three months, and
returns the lines around each match. Files are opened read-only with a shared
handle; a folder that does not answer within a few seconds is skipped and named
in the results.

Each match is linked to a payer from **Configuration › Payer list**. Copy the
payer table from Excel, heading row included, and paste it there. Columns are
matched by heading (Main Payer, Py Code, Destin Country, Currency, Delivery,
Name, Order Distribution, Interface Name, Interface Type, Partner Name, Partner
Distribution, Phone Number, Email); blank columns are ignored. A match is linked:

1. to the payer whose **Py Code** or **Main Payer** appears in the matched lines, or
2. otherwise, to every payer whose **Interface Name** is the payer app the log belongs to.

The payer list is stored in `web_data/payers.json`, which is never committed.

## Error detection is rule-based

Explicit text-match rules determine **Warning**, **Critical**, or **Ignore**
findings. Critical findings appear as errors in the UI. Rules can include a
display message, troubleshooting notes, and case-sensitive matching. GiroWatch
does not independently understand every payer response or guarantee that an
order was accepted, paid, or settled.

## How monitoring works

1. **Locate the source:** use the saved folder profile to identify dated
   `YYYYMMDD.log` files, including weekday subfolders when configured.
2. **Watch for changes:** inspect file metadata without reading content on every
   check.
3. **Wait for readiness:** automatic scanning waits for a connected
   application's waiting state and the selected quiet period: 1, 10, 20, or
   30 seconds. Without a readable waiting state, use manual Scan.
4. **Read updates:** only lines appended since the last scan are read; the
   offset and any partial line survive restarts, and a rewritten file is read
   again from the start.
5. **Assess:** each new line is matched against the app's error rules. Every
   Warning or Critical match in today's log becomes an incident that stays
   Active until someone marks it Resolved.
6. **Display results:** an app is red while it has an unresolved error today,
   amber for an unresolved warning, and green otherwise.

System health averages application scores: Stable = 100%, Warning = 50%, and
Error = 0%. Unknown applications currently contribute zero to this calculation.

## Quick start with the test applications

### Requirements

- Windows with **Python 3.12**, including Tkinter.
- Git to clone and synchronize the repository.
- Windows PowerShell for optional real desktop integration.
- Node.js only for the JavaScript tests.

### Install

Run these commands separately in PowerShell or Command Prompt:

```powershell
git clone https://github.com/Salvadoralarconl/GiroWatch.git
cd GiroWatch
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### GiroWatch accounts

GiroWatch uses its own accounts, separate from GiroTrack. On the first visit,
create an account with a name, email, and password of at least 10 characters.
After signing in, use the account icon at the bottom of the sidebar to add a
person or sign out. Existing users can sign in with their GiroWatch credentials.

Passwords are salted and hashed; sessions expire after seven days and are
invalidated on sign-out. All application APIs require a signed-in session.
Accounts are stored locally in `web_data/accounts.sqlite3`, including when the
app runs in local test mode. Test application data remains temporary; accounts
persist across server restarts. Account data is never copied from GiroTrack.

### Start isolated test mode

```powershell
.\.venv\Scripts\python.exe web_app.py --local-test --test-windows
```

Open **http://127.0.0.1:8765** and keep the terminal open.

Four fictional interfaces open: **TEST CAM**, **TEST UNITELLER**, **TEST INTERBANK**,
and **TEST UNITRANSFER**. Each has its own simulated log source, processing cycles,
and waiting countdown. The simulators generate fictional order activity and
occasional failures; they do not send real orders.

Local test mode uses temporary data, does not load production profiles or
contacts, and blocks production configuration routes. Run and Restart target
only simulators owned by that session. Closing the server discards the temporary
session. This mode is for demonstration and development, not permanent profile
editing.

### Try the workflow

1. Open **Logs** and select **Actions -> Run** on a test app.
2. Watch its countdown become **Running** and its status indicator animate.
3. In **Settings**, select a quiet period and resume automatic scanning.
4. After processing finishes, check its status and Home's error log.
5. Open **Actions -> Logs** to inspect the original simulated messages.
6. Search `T100` or a fictional order ID such as `90000000000000002C00`; each
   match names its fictional TEST payer.

Press **Ctrl+C** in the server terminal to stop. Do not start multiple copies on
the same port. Add `--port 8766` if you need a separate port.

Omit `--test-windows` to browse fictional data without opening desktop windows.
The smaller standalone simulator is also available through `Start Test App.cmd`;
it writes simulated logs under `test_app_logs/`.

## Configure your own applications

```powershell
.\.venv\Scripts\python.exe web_app.py
```

Regular mode reads locally saved profiles. Live company profiles, log files,
contacts, the payer list, executable paths, and runtime state are excluded from
this repository. A fresh clone is not a configured live installation.

| Configuration tab | What you supply |
| --- | --- |
| Errors | Match phrases/codes, severity, display messages, and optional notes. |
| Log Folders | Root log folder and whether to include subfolders. |
| Application controls | Executable, working folder, process name, window title, menu/command names, and close timeout. |
| Payer list (area dropdown) | The payer table pasted from Excel; used by Search. |

### External Windows controls

GiroWatch uses a PowerShell helper and a small C# Windows accessibility adapter:

- **Run** finds the configured existing menu command and invokes it by name.
- **Restart** requests a normal close, waits for process exit, then opens the saved
  executable in its working folder. Real-application controls do not force-kill
  the target. Fictional simulators use separate test-session process controls.
- **Live timer** reads a supported waiting/running display from the application.

Compatibility depends on the target's accessibility support. The current adapter
expects a Windows Forms menu and supported display text; this is not a universal
controller for every Windows program.

Controls run on the machine and Windows session hosting GiroWatch. Opening an
executable from a shared drive runs it on that machine, not on the file server.
To operate a server's visible apps, GiroWatch must run in the appropriate logged-in
server session. A remote control agent is not included.

These integrations do not modify the target application's source, executable,
or configuration. However, Run can trigger its real business processing. Use
fictional test mode for development.

## Architecture

The backend uses only the Python standard library: its HTTP server and JSON
persistence. The frontend uses HTML, CSS, and JavaScript with no build step.

| Component | Responsibility |
| --- | --- |
| `web/design.html`, `web/design.css`, `web/design.js` | UI, settings, log dialogs, and configuration editors. |
| `web_app.py` | Local server and API routes. |
| `web_service.py` | Profiles, contacts, configuration, and service coordination. |
| `error_review.py` | Configured error matching. |
| `monitoring_service.py` | Change watching, readiness checks, automatic scans, and status. |
| `home_errors.py` | Incremental reads of today's payer logs and incident tracking. |
| `log_search.py`, `payers.py` | Search across every log, and the payer list that links matches to payers. |
| `service_monitoring.py`, `log_library.py` | Operations/Agents log sources and the Logs library. |
| `application_control.py`, `cam_control.ps1`, `cam_accessibility.cs` | External Windows integration and live display reading. |
| `local_test_mode.py`, `simulator_controls.py`, `test_simulator.py` | Isolated test environment and fictional applications. |
| `tests/` | Python and JavaScript regression tests. |

## Verification

Run the Python suite:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Run JavaScript checks from PowerShell:

```powershell
Get-ChildItem tests/js/*.cjs | ForEach-Object { node $_.FullName }
node tests/actions_menu.test.cjs
```

Tests cover search and payer linking, configuration persistence, incident handling,
incremental reads and handle closure, scanning settings, test-mode boundaries,
simulator behavior, and selected UI logic. Fictional fixtures and temporary
folders keep tests independent of live company data. Passing tests do not
establish production accuracy for an application's real logs.

## Current scope and limitations

- GiroWatch is an actively developed local Windows application.
- The server binds to **localhost** by default. To host it on a server, follow
  [docs/DOCKER.md](docs/DOCKER.md); traffic is plain HTTP, so keep it on a trusted network.
- A scan reflects readable logs, not guaranteed real-time delivery or settlement.
- Closing log handles before rule matching reduces their lifetime but cannot
  guarantee compatibility with another application's exclusive file access.
- New formats and business codes require suitable error rules and validation.
- Restarting an app does not repair an external service, payer failure, or order.
- Production logs, credentials, customer records, contacts, and machine-specific
  settings must remain out of Git. `.gitignore` excludes common local data, but
  review new files before committing them.
