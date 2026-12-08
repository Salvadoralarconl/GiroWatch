# Running GiroWatch in Docker

The container is a Linux container. It serves GiroWatch on port 8765, reads the
GIROSOL logs from a read-only mount at `/mnt/girosol`, and keeps profiles and
`web_data` in the folder set by `GIROWATCH_DATA_PATH`.

A Windows server needs Docker Desktop or WSL2 to run Linux containers. The
server must be able to reach the share (`\\ghq-db\RAID0`, 172.21.10.3, port 445).

## What does not work in the container

- **Run and Restart** and the live Cam status. They drive the application's
  window on Windows, so they show a message or "unavailable" instead.
- **Show in Explorer** in the Log Library.

Log monitoring, Home, Search, Services and accounts are unaffected.

## First run

1. On the PC, export the settings. This reads the current install and changes nothing:

   ```powershell
   .\.venv\Scripts\python.exe docker\export_data.py --out C:\temp\girowatch-data
   ```

   It moves accounts, profiles, contacts and saved statuses, and changes log
   locations to `/mnt/girosol/...`. Sign-ins are not copied, so everyone signs
   in again. Monitoring cursors, Home incidents, Service findings and their
   statuses, and run counts are not copied; the first scans rebuild them from
   the logs. The export holds password hashes and authenticator secrets, so
   move it over a trusted channel and delete it afterwards.

2. Copy the project and the export to the server. The export's contents go in
   `./data`, so `./data/folder_profiles.json` exists. On a Linux host, give the
   container's user access:

   ```bash
   sudo chown -R 1000:1000 data
   ```

3. Create `.env` from `.env.example`, then fill in the server name and the
   share account. Keep it private (`chmod 600 .env`).

4. Start it:

   ```bash
   docker compose up -d --build
   ```

5. Open `http://<server>:8765`. Check `docker compose ps` shows `healthy`, then
   confirm the logs are visible:

   ```bash
   docker compose exec girowatch ls /mnt/girosol/PYINT
   ```

## Before anyone else can reach it

- Traffic is plain HTTP, so passwords and log content cross the network
  unencrypted. Limit port 8765 to the office network with the server's firewall.
- Without an exported `accounts.sqlite3`, the first person to open the page
  creates the Manager account. Do that before opening the firewall.
- Browsers disable the offline page on plain HTTP addresses. Everything else keeps working.

## Day to day

| Task | Command |
| --- | --- |
| Logs | `docker compose logs -f girowatch` |
| Stop | `docker compose stop` |
| Update after changing code | `docker compose up -d --build` |
| Back up | Copy the data folder while stopped |

Changing the share settings in `.env` needs the old volume removed first, because
Docker keeps the options it was created with. This removes only the mount
definition, not the logs:

```bash
docker compose down
docker volume rm girowatch_girosol
docker compose up -d
```

The volume's name starts with the project folder's name; `docker volume ls` shows it.

The PC's GiroWatch and the container can run at the same time. Both only read
the logs, but they keep separate settings and statuses.

## Settings

| Variable | Purpose | Default without Docker |
| --- | --- | --- |
| `GIROWATCH_HOST` | Address to listen on | `127.0.0.1` |
| `GIROWATCH_ALLOWED_HOSTS` | Extra names accepted in the browser address | none |
| `GIROWATCH_DATA_DIR` | Folder for profiles and `web_data` | the project folder |
| `GIROWATCH_WEBMONITOR` | Default WEBMONITOR folder | `S:\GIROSOL\ERRORLOG\WEBMONITOR` |
