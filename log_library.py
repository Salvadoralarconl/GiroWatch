"""Logs box: a read-only library of logs kept for reference, not monitored.

Each log has a name, a category and a path (a file, or a folder whose newest
log is shown). Categories carry a colour. Nothing is scanned, scored or
alerted on; opening a log reads a bounded, redacted tail of it.
Stored in log_library.json beside the other profiles.
"""
import re
import secrets
from pathlib import Path
import sys
import threading

import service_logs as logs
from service_monitoring import BoundedWorkers, read_json, write_json

COLOUR = re.compile(r'^#[0-9a-fA-F]{6}$')
LOG_SUFFIXES = ('.log', '.txt')
DEFAULT_LIBRARY = {'categories': [{'id': 'cat-payers', 'name': 'Payers', 'color': '#2f7de1'},
                                  {'id': 'cat-interfaces', 'name': 'Interfaces', 'color': '#8a5cd6'}],
                   'logs': []}


def _name(value, label):
    text = str(value or '').strip()
    if not text or len(text) > 80:
        raise ValueError(f'{label} must be 1 to 80 characters.')
    return text


def newest_log(folder):
    files = [path for path in Path(folder).iterdir() if path.is_file() and path.suffix.casefold() in LOG_SUFFIXES]
    if not files:
        raise FileNotFoundError(f'No .log or .txt file in {folder}')
    return max(files, key=lambda path: path.stat().st_mtime)


def read_tail(path, max_bytes, max_lines):
    target = Path(path)
    if target.is_dir():
        target = newest_log(target)
    stat = target.stat()
    start = max(0, stat.st_size - max_bytes)
    data = logs.read_range(target, start, stat.st_size - start)
    lines = [logs.decode_line(raw) for raw in data.split(b'\n')]
    if start:
        lines = lines[1:]  # The first line may be cut in half.
    if lines and not lines[-1]:
        lines.pop()
    cut = start > 0 or len(lines) > max_lines
    return {'file': str(target), 'size': stat.st_size, 'modified': stat.st_mtime, 'truncated_before': cut,
            'lines': [logs.redact(text)[:2000] for text in lines[-max_lines:]]}


class LogLibrary:
    # Logs are shown whole; only very large files are cut to their newest part.
    TAIL_BYTES = 8 * 1024 * 1024
    MAX_LINES = 500_000
    IO_TIMEOUT = 10

    def __init__(self, root, *, allowed_roots=None, workers=None):
        self.path = Path(root) / 'log_library.json'
        self.allowed_roots = [Path(item).resolve() for item in allowed_roots] if allowed_roots else None
        self.workers = workers or BoundedWorkers(2)
        self.lock = threading.Lock()

    def library(self):
        return read_json(self.path, DEFAULT_LIBRARY)

    def check_path(self, path):
        if not Path(path).is_absolute():
            raise ValueError('Enter the full path of the log file or folder.')
        if self.allowed_roots is None:
            return
        resolved = Path(path).resolve()
        if not any(resolved == root or root in resolved.parents for root in self.allowed_roots):
            raise ValueError('Local test mode only reads its fictional logs.')

    def save(self, payload):
        action = payload.get('action')
        with self.lock:
            data = self.library()
            categories, entries = data['categories'], data['logs']
            if action == 'categories':
                given = payload.get('categories')
                if not isinstance(given, list) or len(given) > 50:
                    raise ValueError('Send up to 50 categories.')
                saved, names = [], set()
                for item in given:
                    name = _name(item.get('name'), 'A category name')
                    if name.casefold() in names:
                        raise ValueError(f'There are two categories named {name}.')
                    names.add(name.casefold())
                    color = str(item.get('color', ''))
                    if not COLOUR.match(color):
                        raise ValueError(f'Choose a colour for {name}.')
                    saved.append({'id': item.get('id') or 'cat-' + secrets.token_hex(5), 'name': name, 'color': color.lower()})
                kept = {item['id'] for item in saved}
                in_use = sorted({entry['category'] for entry in entries} - kept)
                if in_use:
                    removed = next(item['name'] for item in categories if item['id'] == in_use[0])
                    raise ValueError(f'{removed} still has logs. Move them to another category first.')
                data['categories'] = saved
            elif action == 'save':
                item = payload.get('log') or {}
                path = str(item.get('path', '')).strip()
                self.check_path(path)
                entry = {'id': item.get('id') or 'log-' + secrets.token_hex(5), 'name': _name(item.get('name'), 'The log name'),
                         'path': path, 'category': item.get('category')}
                if not any(category['id'] == entry['category'] for category in categories):
                    raise ValueError('Choose a category.')
                if any(other['name'].casefold() == entry['name'].casefold() and other['id'] != entry['id'] for other in entries):
                    raise ValueError('Another log already has that name.')
                if item.get('id') and not any(other['id'] == item['id'] for other in entries):
                    raise ValueError('That log no longer exists. Refresh the page.')
                data['logs'] = [entry if other['id'] == entry['id'] else other for other in entries]
                if not item.get('id'):
                    data['logs'].append(entry)
            elif action == 'delete':
                if not any(other['id'] == payload.get('id') for other in entries):
                    raise ValueError('That log no longer exists.')
                data['logs'] = [other for other in entries if other['id'] != payload.get('id')]
            else:
                raise ValueError('Choose categories, save or delete.')
            write_json(self.path, data)
            return data

    def view(self, log_id):
        entry = next((item for item in self.library()['logs'] if item['id'] == log_id), None)
        if entry is None:
            raise ValueError('That log no longer exists. Refresh the page.')
        self.check_path(entry['path'])
        try:
            result = self.workers.call(read_tail, entry['path'], self.TAIL_BYTES, self.MAX_LINES,
                                       timeout=self.IO_TIMEOUT, key=('library', log_id))
        except FileNotFoundError as error:
            return {'available': False, 'name': entry['name'], 'lines': [], 'note': f'Not found: {error.filename or error}'}
        except logs.LockedError:
            return {'available': False, 'name': entry['name'], 'lines': [], 'note': 'The log is locked by its writer. Try again shortly.'}
        except OSError as error:
            return {'available': False, 'name': entry['name'], 'lines': [], 'note': logs.redact(str(error))[:300]}
        return {'available': True, 'name': entry['name'], **result}

    def reveal(self, payload):
        """Open Windows Explorer at the log (or folder) on this PC. Nothing is read or changed."""
        if sys.platform != 'win32':
            raise ValueError('Show in Explorer only works when GiroWatch runs on your Windows PC.')
        entry =next((item for item in self.library()['logs'] if item['id'] == payload.get('id')), None)
        if entry is None:
            raise ValueError('That log no longer exists. Refresh the page.')
        self.check_path(entry['path'])
        target = Path(entry['path'])
        if target.is_dir():
            try:
                target = newest_log(target)
            except FileNotFoundError:
                return self.launch(['explorer.exe', str(target)])
        if not target.exists():
            raise ValueError(f'Not found: {target}')
        return self.launch(['explorer.exe', '/select,', str(target)])

    @staticmethod
    def launch(command):
        import subprocess
        subprocess.Popen(command)
        return {'opened': True}
