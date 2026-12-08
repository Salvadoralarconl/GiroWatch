# Log sources tab

The **Log sources** tab, in the sidebar after Monitoring, groups non-payer
logs into four boxes. **Monitoring** is unchanged and remains responsible for
the payers. Log sources are read only:
there are no Run or Restart controls for them, and nothing is ever started,
stopped or restarted.

## Category ownership

The layout (confirmed 29 Oct 2026) is Operations and Customers side by side,
with Systems below. There is no Agencies box.

| Box | Sources | File selection |
| --- | --- | --- |
| Operations | `S:\GIROSOL\ERRORLOG\IncomingJobDistProcess.log`, `OutgoingJobProcess.log`, `EnvDist.log`, `OdMgrSrv_ERRORS.LOG` | Exact named files. `*Bkp.log` copies and `OdMgrSrv_ERRORS_ 0.LOG` are never selected. |
| Customers | Future category. Confirmed but not added: AgentService, WebAuthn, Signature, Update (folders in `S:\GIROSOL\ERRORLOG`). The request said "WebAuth"; the folder on disk is `WebAuthn`. | Not configured yet. |
| Systems | None configured. | — |

Payer apps sit in their own box at the top of the same Logs page (they were a separate Monitoring tab before 2026-12-08).

Parsers: the three job-process logs use `yyyy.MM.dd  HH:mm:ss`. `OdMgrSrv_ERRORS.LOG` uses `M/d/yyyy HH:mm:ss,` and every entry counts as an error. That file was last written on 24 Jun 2026.

Operations rules, added 30 Oct 2026 from Salvador's review of the four logs:

- **IncomingJobDistProcess:** document-classification messages are Warnings (route them to document review). A PDF processing failure or a job marked failed is an Error.
- **OutgoingJobProcess:** a backup cleanup failure is a Warning, a SQLException is an Error, and an interrupted process loop is a Warning.
- **EnvDist:** record locks and sleep interruptions are Warnings. Normal "no more records" messages raise nothing.
- **OdMgrSrv_ERRORS:** a missing BrandCode and locks held too long are Warnings. Failed updates, reads and deletes, Btrieve or data-conversion errors, and orders that could not be processed are Errors.

Each rule's notes say who to route the finding to. Grouped findings list the affected job files and order numbers. A log whose format has no ERROR or WARN level and has no rules shows **Rules needed**, never green.

Classify a log by what it is for and who owns it, not by its file name.
AgentService and CustomerRestServices are server services, so they belong in
Systems even though they handle agency and customer requests. Each log file
is monitored by one profile only. A future Agencies or Customers source can
link to Systems records instead of reading the same file again. Configure
can place any log source in any box.

The payer app rows keep their actions (Scan, Logs, Run and Restart), their
settings, Home and system health. Log sources never feed Home incidents or
system health. Search reads log sources too, together with payer app logs and
the Logs library.

Possible matches from the manager discussion still need confirmation:

- **Incoming**: probably `IncomingJobDistProcess.log`, with `OutgoingJobProcess.log` as its counterpart.
- **City Center**: `CCDEBUG.LOG` identifies itself as "CCenter". This may be City Center; the log does not say so.
- **SR logs**: no file is named SR. `SuspiciousActRep.txt` is a possible match and is not configured.

## Configuring a service

Use **Discover** to list candidates from a folder. Nothing is monitored until
you tick a candidate and add it. The 17 services agreed for the first review
are tagged Recommended. Folders that have not been written to for 30 days are
tagged Inactive.

A service profile (`service_profiles.json`, not committed) has these settings:

- **Name** and **Log folder**.
- **File rules**. Each rule has a folder, a selection and a name:
  - Folder: blank means the log folder itself. `*` makes each subfolder its own *source* (WebServ and PayerRest have one subfolder per payer).
  - Fixed file name, for example `AgentService.log`. Rotation to `app-YYYYMMDD.log` or `.LOG.1` is followed.
  - Newest dated file, for example `customer-{date}.log` or `{folder}-{date}.log`.
  - Newest matching file, for example `*.log`. This is used for month-named logs.
- **Include and exclude filters**. By default `.gz`, `.bak`, `*bkp*`, `*old*`, `.tmp` and Btrieve files are excluded.
- **Parser**: log4j (date, time and level), `yyyy.MM.dd`, `MM/dd/yyyy h:mm:ss AM`, `ErrStop -` (every entry is an error), quoted lines, or plain lines. The parser decides where an entry starts, so stack traces and wrapped lines stay with their entry.
- **Error rules**: the same Warning, Critical and Ignore rules as payer monitoring. A rule can also have a threshold of N matches within M minutes, which still applies across scans and restarts. Explicit rules take precedence. An Ignore rule silences that entry. If no rule matches, ERROR becomes an error and WARN becomes a warning; this can be turned off.
- **Quiet warning** after N minutes without writes. Set it to 0 to turn it off.
- **WEBMONITOR name**: the exact name WEBMONITOR uses. Only names spelled identically are pre-filled (Signature, Update, Sales, EPayer). Agent, Customer, Payer REST, Authorization and Payer (*) look related to AgentService, CustomerRestServices, PayerRest, WebAuthn and WebServ, but they are not confirmed.

Frequent findings (200 or more in a day) show a suggestion to review an Ignore
or Warning rule. GiroWatch never ignores anything automatically.

## Status meanings

Each service shows four separate facts:

| Column | Values | Meaning |
| --- | --- | --- |
| Findings | errors, warnings, or *No matching errors in scanned entries* | Open findings (Active or Investigating). A clean result only covers the entries that were scanned. |
| Scan | Not scanned, Readable, Temporarily locked, Unavailable, Catching up | Whether the logs could be read. Unavailable is grey, never green. Existing findings and the last successful scan time are kept. |
| Availability | WEBMONITOR reports OK / ERROR / WARMING, Stale, Not checked | WEBMONITOR's latest status change for the mapped name, with its time. |
| Last log write | time, plus *Quiet* | When the log was last written to. A quiet log does not prove the service stopped. |

WEBMONITOR writes status changes only, not periodic checks; gaps of about four
hours are normal. A report older than the freshness window (default 6 hours,
set in Settings) shows **Stale**. A missing or unconfirmed mapping shows **Not
checked**. Clean or recently written logs never count as proof of availability.

Findings use the existing Active, Investigating and Resolved statuses and their
colours. If a Resolved finding happens again, it goes back to Active and keeps
its history. Service findings are not added to Home incidents or to payer
system health.

## Monitoring coverage

- **First scan**: GiroWatch reads at most the last 256 KB of each file. Entries older than 24 hours before that first scan are not raised as findings. The service details show where coverage starts.
- **Afterwards**: GiroWatch reads only new bytes. A partial line, a split UTF-8 character or an unfinished stack trace waits for the next scan. An entry is assessed once its file has been quiet for 5 seconds.
- **Size limits**: lines longer than 16 KB and entries longer than 200 lines or 32 KB are shortened and marked as shortened.
- **Rotation and replacement**: a renamed file is found again by its file identity, or by the bytes just before the saved position, and its remaining bytes are read. Truncation or replacement before content was read is recorded as a **coverage gap**.
- **Dated files and late writes**: after the date changes, the previous file is read to its end. It is checked for late writes for 2 hours after its last write. Writes after that are not read.
- **Budgets**: each scan reads at most 16 MB in 8 seconds, in 2 MB slices taken round-robin across sources, so one busy source cannot starve the others. Unread content shows **Catching up**.
- **Network and locks**: files are opened read-only, and the writer can keep appending, renaming or deleting them. A locked file is retried briefly, then marked Temporarily locked, and its cursor is kept. Every drive operation runs off the page's thread with a timeout. At most four can be stuck at once, and a source is never read twice at the same time.
- **Duplicates**: a finding is identified by the service, the source, the rule and the normalised message. Numbers of five or more digits, tokens, IPs, user names, dates and times are masked, while short error codes such as `BtrErr: 84` are kept. Cursors and findings are saved in one atomic write, so restarting never counts the same bytes twice.

## Sensitive information

Passwords, tokens, authorization headers, session values, WebAuthn challenges,
long credential strings and phone numbers are redacted on the server as soon
as an entry is read. The redacted text is what gets saved in excerpts and
messages, returned by the API, shown in the log viewer and written into
diagnostics. Unfinished raw lines are re-read after a restart rather than saved.
Tests use fictional fixtures only.

## Settings and files

- Settings, Services monitoring: an automatic monitoring switch (off by default), a polling interval (30 seconds to 10 minutes) and the WEBMONITOR freshness window.
- `service_profiles.json`: service profiles.
- `web_data/service_monitoring.json`: cursors and findings.
- `web_data/service_settings.json`: settings.
- Payer files are never read or written by the Services code.
- Local test mode (`--local-test`) has fictional service logs and a fictional WEBMONITOR file. Services can only read inside that test folder.

## Known limitations

- Only the log sources above are covered. Operators, Agencies, Customers and Office still need their sources identified.
- `.gz` archives are not read.
- The parser presets cover the formats seen in October 2026; other formats use plain lines.
- Rules start empty. Several services log the same ERROR many times a day (for example name verification in WebServ, and expired sessions in PayerRest), so the team should review rules before relying on the counts.
- WEBMONITOR only reports changes, so Availability can only be as current as its last change.
