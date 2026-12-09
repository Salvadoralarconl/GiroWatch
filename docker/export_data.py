r"""Copy GiroWatch settings into a new folder for the Docker data volume.

  .\.venv\Scripts\python.exe docker\export_data.py --out C:\temp\girowatch-data

Reads this install without changing it, so it is safe while GiroWatch runs.
Log locations change from S:\GIROSOL\... to the container's mount. Monitoring
cursors and caches are left behind: they depend on file IDs that differ on the
server, and GiroWatch rebuilds them from the logs on its first scans.
"""
import argparse
import json
from pathlib import Path
import shutil
import sqlite3

SOURCE = Path(__file__).resolve().parents[1]
PATH_KEYS = ('path', 'root', 'webmonitor_path')
PATH_FILES = ('folder_profiles.json', 'service_profiles.json', 'log_library.json', 'web_data/service_settings.json')
PLAIN_FILES = ('girosol_profiles.json', 'order_profiles.json', 'error_profiles.json',
               'web_data/contacts.json', 'web_data/deleted_profiles.json', 'web_data/incident_statuses.json',
               'web_data/monitoring_settings.json', 'web_data/state.json', 'web_data/search_index.json')
# --settings-only (the desktop package): configuration that every copy shares. No accounts, no Resolved
# marks or other history, and nothing left over from the ML version; each copy builds its own as it runs.
SETTINGS_FILES = ('error_profiles.json', 'web_data/contacts.json', 'web_data/monitoring_settings.json')


def moved_path(value, prefix, mount):
    """Translate one Windows path to a Linux mount or UNC share; None when outside the share."""
    if value.casefold() != prefix.casefold() and not value.casefold().startswith(prefix.casefold() + '\\'):
        return None
    rest = value[len(prefix):]
    return mount + (rest if mount.startswith('\\') else rest.replace('\\', '/'))


def rewrite(value, prefix, mount, skipped):
    """Change only path settings: log text elsewhere must keep its original wording."""
    if isinstance(value, list):
        return [rewrite(item, prefix, mount, skipped) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key in PATH_KEYS and isinstance(item, str) and item:
            moved = moved_path(item, prefix, mount)
            if moved is None:
                skipped.append(item)
            result[key] = item if moved is None else moved
        else:
            result[key] = rewrite(item, prefix, mount, skipped)
    return result


def copy_accounts(source, target):
    """Snapshot through SQLite, because the running app may hold the file open."""
    if not source.exists():
        return
    origin = sqlite3.connect(f'{source.as_uri()}?mode=ro', uri=True)
    copy = sqlite3.connect(target)
    try:
        origin.backup(copy)
        with copy:  # Sign-ins and reset links stay on this PC.
            for table in ('sessions', 'resets', 'attempts'):
                copy.execute(f'DELETE FROM {table}')
    finally:
        copy.close()
        origin.close()


def export(source, out, prefix, mount, settings_only=False):
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f'{out} is not empty. Choose a new folder.')
    (out / 'web_data').mkdir(parents=True, exist_ok=True)
    skipped = []
    for name in PATH_FILES:
        if (source / name).exists():
            data = json.loads((source / name).read_text(encoding='utf-8-sig'))
            text = json.dumps(rewrite(data, prefix, mount, skipped), indent=2, ensure_ascii=False)
            (out / name).write_text(text, encoding='utf-8')
    for name in (SETTINGS_FILES if settings_only else PLAIN_FILES):
        if (source / name).exists():
            shutil.copyfile(source / name, out / name)
    if not settings_only:
        copy_accounts(source / 'web_data' / 'accounts.sqlite3', out / 'web_data' / 'accounts.sqlite3')
    return skipped


def main():
    parser = argparse.ArgumentParser(description='Export GiroWatch settings for the Docker data volume')
    parser.add_argument('--out', required=True, help='New folder to write')
    parser.add_argument('--prefix', default=r'S:\GIROSOL', help='Windows folder that the share mount replaces')
    parser.add_argument('--mount', default='/mnt/girosol', help=r'Container mount, or a UNC path such as \\ghq-db\RAID0\GIROSOL')
    parser.add_argument('--settings-only', action='store_true',
                        help='Configuration only: no accounts and no history (the desktop package)')
    args = parser.parse_args()
    skipped = export(SOURCE, args.out, args.prefix.rstrip('\\'), args.mount.rstrip('/\\'), args.settings_only)
    print(f'Exported to {args.out}')
    for path in skipped:
        print(f'Not under {args.prefix}, left as is: {path}')


if __name__ == '__main__':
    main()
