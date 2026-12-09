"""Services tab: read-only monitoring of server application and background-program logs.

Kept apart from payer monitoring: its own profiles (service_profiles.json),
cursors and findings (web_data/service_monitoring.json) and settings
(web_data/service_settings.json). Home incidents, payer health and the payer
Monitor are never read or written here.

Four facts are reported separately for each service:
  findings      open Critical/Warning findings from scanned log entries
  scan          whether the logs could be read (not scanned, readable,
                temporarily locked, unavailable, catching up)
  activity      when the log was last written, with an optional quiet warning
  availability  what WEBMONITOR last reported, if mapped; never inferred
                from clean or recent logs
"""
import base64
from collections import deque
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time

from error_review import review_lines
import service_logs as logs
import service_profiles as profiles_module
from service_profiles import ALERT_TODAY, validate_service_profile, enumerate_sources, select_files, rotation_candidates

POLL_CHOICES = (30, 60, 120, 300, 600)
STATUSES = ('Active', 'Investigating', 'Resolved')
DEFAULT_WEBMONITOR = os.environ.get('GIROWATCH_WEBMONITOR') or r'S:\GIROSOL\ERRORLOG\WEBMONITOR'
WEBMONITOR_LINE = re.compile(r'^(\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2} [AP]M) (.+?) status change\s+-\s*([A-Za-z]+)\s*-', re.I)
REFERENCE = re.compile(r'\b(?=[A-Za-z0-9_\-]*\d{5})[A-Za-z0-9_\-]+(?:\.[A-Za-z]{3,4})?\b')
# Presets without ERROR/WARN levels: such a log only raises findings through text rules.
LEVELLESS = ('dotted', 'us_time', 'quoted', 'plain')
CONDITION_ORDER = ['unavailable', 'locked', 'catching_up', 'readable', 'not_scanned']
CONDITION_LABELS = {'not_scanned': 'Not scanned', 'readable': 'Readable', 'locked': 'Temporarily locked',
                    'unavailable': 'Unavailable', 'catching_up': 'Catching up'}


def iso(epoch):
    return datetime.fromtimestamp(epoch).isoformat(timespec='seconds')


def epoch_of(value, fallback):
    try:
        return datetime.fromisoformat(value).timestamp() if value else fallback
    except ValueError:
        return fallback


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return deepcopy(default)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    temporary.replace(path)


class DriveTimeout(TimeoutError):
    pass


class BoundedWorkers:
    """Run filesystem calls off the caller's thread with a timeout.

    A call that hangs on a network drive keeps its slot until it returns, so
    at most `limit` calls can ever be stuck; further calls fail fast instead of
    piling up threads. `key` prevents two reads of the same source at once.
    """

    def __init__(self, limit=4):
        self.slots = threading.BoundedSemaphore(limit)
        self.lock = threading.Lock()
        self.inflight = set()

    def busy(self, key):
        with self.lock:
            return key in self.inflight

    def call(self, function, *args, timeout=10, key=None, **kwargs):
        with self.lock:
            if key is not None and key in self.inflight:
                raise DriveTimeout('An earlier read of this log is still waiting for the drive.')
            if not self.slots.acquire(blocking=False):
                raise DriveTimeout('The drive is not responding; earlier requests are still waiting.')
            if key is not None:
                self.inflight.add(key)
        result, done = {}, threading.Event()

        def run():
            try:
                result['value'] = function(*args, **kwargs)
            except BaseException as error:
                result['error'] = error
            finally:
                with self.lock:
                    self.inflight.discard(key)
                self.slots.release()
                done.set()

        threading.Thread(target=run, name='girowatch-service-io', daemon=True).start()
        if not done.wait(timeout):
            raise DriveTimeout(f'The drive did not respond within {timeout} seconds.')
        if 'error' in result:
            raise result['error']
        return result['value']


def read_webmonitor(folder, days=7, max_bytes=4 * 1024 * 1024):
    """Latest status-change report per WEBMONITOR name from the newest dated files."""
    root = Path(folder)
    if not root.is_dir():
        raise FileNotFoundError(f'WEBMONITOR folder is unavailable: {folder}')
    files = []
    for directory in [root] + [path for path in root.iterdir() if path.is_dir() and path.name.casefold() != 'back up']:
        for path in directory.glob('*.log'):
            if re.fullmatch(r'\d{8}\.log', path.name, re.I):
                files.append(path)
    files.sort(key=lambda path: path.name, reverse=True)
    reports = {}
    for path in files[:days]:
        size = path.stat().st_size
        data = logs.read_range(path, max(0, size - max_bytes), max_bytes)
        for raw in data.split(b'\n'):
            match = WEBMONITOR_LINE.match(logs.decode_line(raw))
            if not match:
                continue
            stamp = datetime.strptime(match.group(1), '%m/%d/%Y %I:%M:%S %p')
            name = match.group(2).strip()
            current = reports.get(name.casefold())
            if current is None or stamp >= current['time']:
                reports[name.casefold()] = {'name': name, 'status': match.group(3).upper(), 'time': stamp}
    return reports


class ServiceMonitor:
    SCAN_BYTES = 16 * 1024 * 1024
    SCAN_SECONDS = 8.0
    SLICE_BYTES = 2 * 1024 * 1024
    INITIAL_TAIL = 256 * 1024
    RESTART_FULL_READ = 8 * 1024 * 1024
    LATE_WRITE_HOURS = 2
    ROTATION_HOURS = 48
    FLUSH_SECONDS = 5
    BACKFILL_HOURS = 24
    IO_TIMEOUT = 10
    MAX_FINDINGS = 500
    FREQUENT_PER_DAY = 200
    CONTEXT_BYTES = 48 * 1024
    # Logs opened from Actions are shown whole; only very large files are cut to their newest part.
    FULL_LOG_BYTES = 8 * 1024 * 1024

    def __init__(self, root, *, allowed_roots=None, clock=time.time, workers=None, settings=None):
        self.root = Path(root)
        self.profiles_path = self.root / 'service_profiles.json'
        self.state_path = self.root / 'web_data' / 'service_monitoring.json'
        self.settings_path = self.root / 'web_data' / 'service_settings.json'
        self.allowed_roots = [Path(item).resolve() for item in allowed_roots] if allowed_roots else None
        self.clock = clock
        self.workers = workers or BoundedWorkers()
        self.lock, self.scan_lock = threading.RLock(), threading.Lock()
        self.stop_event, self.wake = threading.Event(), threading.Event()
        self.thread = None
        self.state = read_json(self.state_path, {'version': 1, 'services': {}, 'findings': {}})
        self.settings = {'automatic': False, 'poll_seconds': 60, 'webmonitor_path': DEFAULT_WEBMONITOR,
                         'webmonitor_fresh_hours': 6}
        self.settings.update(settings or {})
        self.settings.update(read_json(self.settings_path, {}))
        self.queue, self.queue_all = set(), False
        self.scanning, self.current = False, None
        self.next_poll = 0
        self.webmonitor = {'reports': {}, 'error': 'Not read yet', 'read_at': None, 'signature': None}
        self.last_error = None
        self._ws = None
        self.status_changes = []
        self.reset_services = set()
        self.rotation = 0

    # ---- profiles and settings ------------------------------------------

    def profiles(self):
        return read_json(self.profiles_path, {'services': []})['services']

    def profile(self, service_id):
        profile = next((item for item in self.profiles() if item['id'] == service_id), None)
        if profile is None:
            raise ValueError('That service no longer exists. Refresh the page.')
        return profile

    def check_path(self, path):
        if self.allowed_roots is None:
            return
        resolved = Path(path).resolve()
        if not any(resolved == root or root in resolved.parents for root in self.allowed_roots):
            raise ValueError('Local test mode only reads its fictional service logs.')

    def save_profile(self, payload):
        action = payload.get('action')
        with self.lock:
            services = self.profiles()
            if action == 'delete':
                service_id = payload.get('id')
                if not any(item['id'] == service_id for item in services):
                    raise ValueError('That service no longer exists.')
                services = [item for item in services if item['id'] != service_id]
                write_json(self.profiles_path, {'services': services})
                self.state['services'].pop(service_id, None)
                self.state['findings'] = {key: item for key, item in self.state['findings'].items() if item['service_id'] != service_id}
                self._save()
                return {'deleted': True}
            if action != 'save':
                raise ValueError('Choose save or delete.')
            profile = validate_service_profile(payload.get('profile') or {})
            self.check_path(profile['root'])
            if any(item['name'].casefold() == profile['name'].casefold() and item['id'] != profile['id'] for item in services):
                raise ValueError('Another service already has that name.')
            existing = next((item for item in services if item['id'] == profile['id']), None)
            if existing is None and (payload.get('profile') or {}).get('id'):
                raise ValueError('That service no longer exists. Refresh the page.')
            if existing and (existing['files'] != profile['files'] or existing['root'] != profile['root']):
                # Different files are different sources: start their cursors again.
                self.state['services'].pop(profile['id'], None)
                self.reset_services.add(profile['id'])
                self._save()
            services = [profile if item['id'] == profile['id'] else item for item in services]
            if existing is None:
                services.append(profile)
            write_json(self.profiles_path, {'services': services})
            return {'profile': profile, 'saved': True}

    def add_candidates(self, payload):
        """Add only the candidates the user ticked; discovery itself never saves."""
        chosen = payload.get('profiles')
        if not isinstance(chosen, list) or not 1 <= len(chosen) <= 100:
            raise ValueError('Choose at least one candidate to add.')
        with self.lock:
            services = self.profiles()
            names = {item['name'].casefold() for item in services}
            added = []
            for item in chosen:
                profile = validate_service_profile({**item, 'id': None})
                self.check_path(profile['root'])
                if profile['name'].casefold() in names:
                    raise ValueError(f'{profile["name"]} is already configured.')
                names.add(profile['name'].casefold())
                services.append(profile)
                added.append(profile['name'])
            write_json(self.profiles_path, {'services': services})
        return {'added': added}

    def discover(self, payload):
        root = str(payload.get('root', '')).strip()
        if not root or not Path(root).is_absolute():
            raise ValueError('Enter an absolute folder path to discover.')
        self.check_path(root)
        candidates = self.workers.call(profiles_module.discover, root, timeout=90)
        configured = {(item['root'].casefold(), json.dumps(item['files'], sort_keys=True).casefold()) for item in self.profiles()}
        for candidate in candidates:
            profile = candidate['profile']
            candidate['configured'] = (profile['root'].casefold(), json.dumps(profile['files'], sort_keys=True).casefold()) in configured
        return {'root': root, 'candidates': candidates, 'presets': {key: value['label'] for key, value in logs.PRESETS.items()}}

    def configure(self, payload):
        changes = {}
        if 'automatic' in payload:
            if not isinstance(payload['automatic'], bool):
                raise ValueError('Automatic monitoring must be on or off.')
            changes['automatic'] = payload['automatic']
        if 'poll_seconds' in payload:
            if payload['poll_seconds'] not in POLL_CHOICES:
                raise ValueError('Choose a polling interval of 30 seconds to 10 minutes.')
            changes['poll_seconds'] = payload['poll_seconds']
        if 'webmonitor_path' in payload:
            path = str(payload['webmonitor_path']).strip()
            if path and not Path(path).is_absolute():
                raise ValueError('Enter an absolute WEBMONITOR folder, or leave it empty.')
            if path:
                self.check_path(path)
            changes['webmonitor_path'] = path
        if 'webmonitor_fresh_hours' in payload:
            hours = payload['webmonitor_fresh_hours']
            if type(hours) is not int or not 1 <= hours <= 72:
                raise ValueError('The freshness window must be 1 to 72 hours.')
            changes['webmonitor_fresh_hours'] = hours
        with self.lock:
            self.settings.update(changes)
            write_json(self.settings_path, self.settings)
            self.next_poll = 0
        self.wake.set()
        return self.status()

    # ---- scheduling -----------------------------------------------------

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, name='girowatch-services', daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake.set()

    def _loop(self):
        while not self.stop_event.is_set():
            try:
                with self.lock:
                    targets = None if self.queue_all else set(self.queue)
                    requested = self.queue_all or bool(self.queue)
                    self.queue, self.queue_all = set(), False
                    due = self.settings['automatic'] and self.clock() >= self.next_poll
                if requested:
                    self.scan_once(targets)
                elif due:
                    self.next_poll = self.clock() + self.settings['poll_seconds']
                    self.scan_once(None)
                elif self.settings['automatic'] and self._catching_up():
                    # Unread backlog continues sooner than the polling interval.
                    self.scan_once({sid for sid, svc in self.state['services'].items() if svc.get('unread_bytes')})
            except Exception as error:  # Keep monitoring alive; show the failure.
                with self.lock:
                    self.last_error = str(error)
            self.wake.wait(1)
            self.wake.clear()

    def _catching_up(self):
        with self.lock:
            return any(svc.get('unread_bytes') for svc in self.state['services'].values())

    def request_scan(self, payload=None):
        service_id = (payload or {}).get('id')
        with self.lock:
            if service_id:
                profile = self.profile(service_id)
                if not profile['enabled']:
                    raise ValueError('Monitoring is off for this service. Turn it on in Configure first.')
                self.queue.add(service_id)
            else:
                self.queue_all = True
        self.wake.set()
        return {'scheduled': True}

    # ---- scanning -------------------------------------------------------

    def io(self, function, *args, key=None, **kwargs):
        return self.workers.call(function, *args, timeout=self.IO_TIMEOUT, key=key, **kwargs)

    def scan_once(self, service_ids=None):
        if not self.scan_lock.acquire(blocking=False):
            with self.lock:
                if service_ids is None:
                    self.queue_all = True
                else:
                    self.queue.update(service_ids)
            return
        try:
            # Scan a private copy so the page can read status without waiting;
            # status changes made meanwhile are re-applied before the swap.
            with self.lock:
                self.scanning = True
                self._ws = deepcopy(self.state)
                self.status_changes = []
            started = self.clock()
            deadline, budget = started + self.SCAN_SECONDS, [self.SCAN_BYTES]
            chosen = [item for item in self.profiles() if item['enabled'] and (service_ids is None or item['id'] in service_ids)]
            work = deque()
            for profile in chosen:
                with self.lock:
                    self.current = profile['id']
                work.extend(self._prepare(profile))
            if work:
                # Start where the last budget-limited scan stopped, so later sources are not starved.
                work.rotate(-(self.rotation % len(work)))
            self.rotation += self._read_fairly(work, deadline, budget)
            for profile in chosen:
                self._finish(profile)
            self._refresh_webmonitor()
            with self.lock:
                for finding_id, status, entry in self.status_changes:
                    finding = self._ws['findings'].get(finding_id)
                    if finding:
                        finding['status'] = status
                        finding['history'] = (finding['history'] + [entry])[-30:]
                        if status == 'Resolved':
                            finding['window'] = []
                configured = {item['id'] for item in self.profiles()}
                self._ws['services'] = {key: value for key, value in self._ws['services'].items()
                                        if key in configured and key not in self.reset_services}
                self.reset_services.clear()
                self._ws['findings'] = {key: value for key, value in self._ws['findings'].items() if value['service_id'] in configured}
                self._prune_findings()
                self.state, self._ws = self._ws, None
                self._save()
                self.last_error = None
        finally:
            with self.lock:
                self.scanning, self.current = False, None
            self.scan_lock.release()

    def _save(self):
        """Cursors and findings go to disk in one atomic write, so counts never run ahead of cursors."""
        saved = deepcopy(self.state)
        for service in saved['services'].values():
            for source in service.get('sources', {}).values():
                source['files'] = {key: logs.persistable(cursor) for key, cursor in source.get('files', {}).items()}
        write_json(self.state_path, saved)

    def _service_state(self, service_id):
        return self._ws['services'].setdefault(service_id, {'sources': {}, 'condition': 'not_scanned', 'detail': '',
                                                               'last_scan_at': None, 'last_success_at': None})

    def _prepare(self, profile):
        """Stat sources, handle rotation and handoffs, and return files with unread bytes."""
        service = self._service_state(profile['id'])
        # Errors and warnings found in this scan's new entries decide the colour, not open findings.
        service['window'] = {'from': service.get('last_scan_at'), 'to': iso(self.clock()), 'errors': 0, 'warnings': 0}
        service['last_scan_at'] = iso(self.clock())
        try:
            self.check_path(profile['root'])
            sources = self.io(enumerate_sources, profile, key=('enumerate', profile['id']))
        except (OSError, ValueError) as error:
            service.update(condition='unavailable', detail=self._describe(error))
            for source in service['sources'].values():
                source.update(condition='unavailable', detail=self._describe(error))
            return []
        work, seen = [], set()
        for source in sources:
            seen.add(source['id'])
            state = service['sources'].setdefault(source['id'], {'label': source['label'], 'files': {}, 'gaps': [],
                                                                 'condition': 'not_scanned', 'detail': ''})
            state['label'] = source['label']
            key = ('source', profile['id'], source['id'])
            if self.workers.busy(key):
                state.update(condition='unavailable', detail='An earlier read is still waiting for the drive.')
                continue
            try:
                selection = self.io(select_files, profile, source, now=self.clock(), key=key)
                if not selection['active']:
                    # A missing named file or empty folder is Unavailable; cursors and findings are kept.
                    rule = profile['files'][source['rule']]
                    where = Path(profile['root']) / source['folder']
                    state.update(condition='unavailable', active=None,
                                 detail=f'File not found: {where / source["pattern"]}' if rule['selection'] == 'fixed'
                                 else f'No matching log file in {where}')
                    continue
                work.extend(self._plan_source(profile, source, state, selection))
                state.update(condition='readable', detail='')
            except logs.LockedError as error:
                state.update(condition='locked', detail=self._describe(error))
            except OSError as error:
                state.update(condition='unavailable', detail=self._describe(error))
        service['sources'] = {key: value for key, value in service['sources'].items() if key in seen}
        return work

    def _plan_source(self, profile, source, state, selection):
        now = self.clock()
        files = state['files']
        first_time = not files and not state.get('enrolled')
        state['active'] = selection['active']
        state['last_write'] = iso(selection['active_mtime']) if selection['active_mtime'] else None
        candidates = []
        if selection['active']:
            candidates.append((selection['active'], True))
        for relative, mtime in selection['previous']:
            # Late writes: a recent previous file is followed only if already tracked.
            if relative in files and now - mtime <= self.LATE_WRITE_HOURS * 3600:
                candidates.append((relative, False))
        for relative in list(files):
            if relative not in {item for item, _ in candidates}:
                candidates.append((relative, False))
        key = ('source', profile['id'], source['id'])
        for relative, active in candidates:
            if relative not in files and not active:
                continue
            path = Path(profile['root']) / relative
            try:
                stat = self.io(os.stat, path, key=key)
            except FileNotFoundError:
                stat = None
            cursor = files.get(relative)
            if cursor is None:
                if stat is not None:
                    files[relative] = self._enroll(state, relative, stat, first_time)
                    state['enrolled'] = True
            else:
                self._verify(profile, source, state, relative, cursor, stat, key)
        work = []
        for relative, cursor in files.items():
            # Previous-day and rotated files are read to their end, then retired.
            cursor['retired_candidate'] = relative != selection['active']
            if cursor['size'] > cursor['offset']:
                work.append((profile, source, state, relative))
        return work

    def _enroll(self, state, relative, stat, first_time):
        if first_time:
            start = max(0, stat.st_size - self.INITIAL_TAIL)
            reason = 'First scan read only the last 256 KB.' if start else 'Whole file read on first scan.'
            reason += f' Entries older than {self.BACKFILL_HOURS} hours before enrollment were not assessed.'
        elif stat.st_size <= self.RESTART_FULL_READ:
            start, reason = 0, 'New file read from the start.'
        else:
            start = stat.st_size - self.INITIAL_TAIL
            reason = 'New file was larger than 8 MB when found; only its last 256 KB was read.'
            self._gap(state, relative, start, 'A new file was already large when found; its start was not scanned.')
        cursor = logs.new_cursor(relative, stat, start, reason=reason)
        if first_time:
            # A slow log's first 256 KB can reach back months; old entries are not raised as new findings.
            cursor['assess_from'] = iso(self.clock() - self.BACKFILL_HOURS * 3600)
        cursor['tail'] = None
        cursor['enrolled_at'] = iso(self.clock())
        cursor['last_growth'] = self.clock()
        return cursor

    def _verify(self, profile, source, state, relative, cursor, stat, key):
        """Detect rotation, truncation and replacement before trusting a cursor."""
        path = Path(profile['root']) / relative
        changed = stat is None or logs.file_key(stat) != cursor['identity'] or stat.st_size < cursor['offset']
        if not changed and cursor.get('tail') and stat.st_mtime_ns != cursor['mtime']:
            changed = self.io(logs.anchor_of, path, cursor['offset'], key=key) != cursor['tail']
        if not changed:
            if stat.st_size > cursor['size']:
                cursor['last_growth'] = self.clock()
            cursor.update(size=stat.st_size, mtime=stat.st_mtime_ns)
            return
        renamed = None
        if cursor['offset'] > 0:
            try:
                for item in self.io(rotation_candidates, path.parent, path.name, now=self.clock(), hours=self.ROTATION_HOURS, key=key):
                    other = str(Path(relative).parent / item['name']) if Path(relative).parent != Path('.') else item['name']
                    if other in state['files']:
                        continue
                    other_stat = self.io(os.stat, path.parent / item['name'], key=key)
                    same = logs.file_key(other_stat) == cursor['identity'] and not cursor['identity'].startswith('ctime:')
                    if not same and cursor.get('tail') and other_stat.st_size >= cursor['offset']:
                        same = self.io(logs.anchor_of, path.parent / item['name'], cursor['offset'], key=key) == cursor['tail']
                    if same:
                        renamed = (other, other_stat)
                        break
            except OSError:
                renamed = None
        events = []
        if renamed:
            other, other_stat = renamed
            moved = dict(cursor, path=other, identity=logs.file_key(other_stat), size=other_stat.st_size,
                         mtime=other_stat.st_mtime_ns, rotated_from=relative, retired_candidate=True)
            state['files'][other] = moved
        else:
            events = logs.consume(cursor, b'', profile['format'], final=True)
            unread = cursor['size'] - cursor['offset']
            if unread > 0:
                self._gap(state, relative, cursor['offset'], f'{unread:,} bytes were rotated, truncated or replaced before they were read.', unread)
            elif stat is None or logs.file_key(stat) != cursor['identity']:
                self._gap(state, relative, cursor['offset'], 'The file was rotated and its renamed copy was not found; entries written just before rotation may be missing.')
        del state['files'][relative]
        if events:
            self._emit(profile, source, state, relative, cursor, events)
        if stat is not None:
            state['files'][relative] = self._enroll(state, relative, stat, False)

    def _gap(self, state, relative, offset, reason, size=None):
        state['gaps'] = (state.get('gaps', []) + [{'at': iso(self.clock()), 'file': relative, 'offset': offset,
                                                   'bytes': size, 'reason': reason}])[-10:]

    def _read_fairly(self, work, deadline, budget):
        """Round-robin slices so one busy source cannot starve the others. Returns slices taken."""
        taken = 0
        while work and budget[0] > 0 and self.clock() < deadline:
            profile, source, state, relative = work.popleft()
            taken += 1
            cursor = state['files'].get(relative)
            if cursor is None:
                continue
            length = min(self.SLICE_BYTES, budget[0], cursor['size'] - cursor['offset'])
            if length <= 0:
                continue
            key = ('source', profile['id'], source['id'])
            path = Path(profile['root']) / relative
            try:
                data = self.io(logs.read_range, path, cursor['offset'], length, key=key)
            except logs.LockedError as error:
                state.update(condition='locked', detail=self._describe(error))
                continue
            except OSError as error:
                state.update(condition='unavailable', detail=self._describe(error))
                continue
            budget[0] -= len(data)
            previous = base64.b64decode(cursor['tail_bytes']) if cursor.get('tail_bytes') else b''
            events = logs.consume(cursor, data, profile['format'])
            # The anchor hash lets the next scan prove the file was appended to,
            # not replaced. Raw tail bytes stay in memory only.
            tail = (previous + data)[-logs.ANCHOR:]
            complete = len(tail) == min(logs.ANCHOR, cursor['offset'])
            cursor['tail_bytes'] = base64.b64encode(tail).decode('ascii') if complete else ''
            cursor['tail'] = hashlib.sha256(tail).hexdigest() if complete else None
            cursor['last_read'] = iso(self.clock())
            if not data:
                continue
            self._emit(profile, source, state, relative, cursor, events)
            if cursor['size'] > cursor['offset']:
                work.append((profile, source, state, relative))
        return taken

    def _finish(self, profile):
        """Flush quiet entries, retire old files and summarise the service."""
        service = self._service_state(profile['id'])
        now = self.clock()
        unread = 0
        for source_id, state in service['sources'].items():
            source = {'id': source_id, 'label': state['label']}
            source_unread = 0
            for relative, cursor in list(state['files'].items()):
                remaining = cursor['size'] - cursor['offset']
                source_unread += max(0, remaining)
                quiet = now - cursor.get('last_growth', now) >= self.FLUSH_SECONDS
                retire = (cursor.get('retired_candidate') and relative != state.get('active') and remaining <= 0
                          and now - cursor['mtime'] / 1e9 > self.LATE_WRITE_HOURS * 3600)
                if retire:
                    events = logs.consume(cursor, b'', profile['format'], final=True)
                    self._emit(profile, source, state, relative, cursor, events)
                    del state['files'][relative]
                elif quiet and remaining <= 0 and cursor.get('pending'):
                    self._emit(profile, source, state, relative, cursor, logs.flush_pending(cursor))
            state['unread_bytes'] = source_unread
            if source_unread and state['condition'] == 'readable':
                state.update(condition='catching_up', detail=f'{source_unread:,} bytes still to read')
            unread += source_unread
            active = state['files'].get(state.get('active') or '')
            if active:
                state['coverage'] = {'file': active['path'], 'start_offset': active['coverage_start'],
                                     'start_time': active.get('coverage_time'), 'partial': active['coverage_start'] > 0,
                                     'reason': active.get('coverage_reason'), 'since': active.get('enrolled_at')}
        service['unread_bytes'] = unread
        if service['condition'] == 'unavailable' and not service['sources']:
            return
        conditions = [state['condition'] for state in service['sources'].values()] or ['readable']
        worst = min(conditions, key=CONDITION_ORDER.index)
        counted = sum(item == worst for item in conditions)
        detail = next((state['detail'] for state in service['sources'].values() if state['condition'] == worst and state['detail']), '')
        if len(conditions) > 1 and worst != 'readable':
            detail = f'{counted} of {len(conditions)} sources · {detail}'.strip(' ·')
        if not service['sources']:
            worst, detail = 'readable', 'No matching log files were found.'
        service.update(condition=worst, detail=detail)
        if worst in ('readable', 'catching_up') or any(item in ('readable', 'catching_up') for item in conditions):
            service['last_success_at'] = iso(now)

    # ---- assessment and findings ----------------------------------------

    def assess(self, event, profile):
        """Explicit rules win; an Ignore rule silences level-based findings for that entry."""
        text = logs.event_text(event)
        message = logs.entry_message(event['lines'][0], profile['format'])
        results = []
        if profile['rules']:
            reviewed = review_lines([text], profile['rules'])['findings']
            matched = {}
            for item in reviewed:
                if item['alert']:
                    matched.setdefault(item['rule_number'], item)
            for number, item in matched.items():
                rule = profile['rules'][number - 1]
                results.append({'severity': rule['severity'], 'rule': 'rule:' + hashlib.sha1(f'{rule["match"]}\x1f{rule["severity"]}'.encode()).hexdigest()[:12],
                                'match': rule['match'], 'message': rule['message'] or message,
                                'grouping': rule['message'] or message, 'notes': rule.get('notes', ''),
                                'threshold': rule.get('threshold')})
            if results or any(item['severity'] == 'Ignore' for item in reviewed):
                return results
        if profile['level_rules'] and event['level'] in ('ERROR', 'FATAL'):
            results.append({'severity': 'Critical', 'rule': 'level:ERROR', 'match': None, 'message': message,
                            'grouping': message, 'notes': '', 'threshold': None})
        elif profile['level_rules'] and event['level'] == 'WARN':
            results.append({'severity': 'Warning', 'rule': 'level:WARN', 'match': None, 'message': message,
                            'grouping': message, 'notes': '', 'threshold': None})
        return results

    def _emit(self, profile, source, state, relative, cursor, events):
        now = self.clock()
        run_start = (profile.get('run_start') or '').casefold()
        service_state = self._ws['services'][profile['id']]
        for event in events:
            if run_start and run_start in event['lines'][0].casefold():
                # A new run: earlier runs no longer decide the colour.
                service_state['run'] = {'started': event['time'] or iso(now), 'findings': []}
            if cursor.get('assess_from') and event['time'] and event['time'] < cursor['assess_from']:
                continue
            for result in self.assess(event, profile):
                grouping = logs.signature(result['grouping'])
                key = hashlib.sha1('\x1f'.join((profile['id'], source['id'], result['rule'], grouping)).encode()).hexdigest()[:24]
                finding = self._ws['findings'].get(key)
                file_key = cursor['identity']
                if finding and finding['last_ref'].get(file_key, -1) >= event['start']:
                    continue  # These bytes were already counted (for example after a restart).
                when = event['time'] or iso(now)
                if finding is None:
                    finding = self._ws['findings'][key] = {
                        'id': key, 'service_id': profile['id'], 'source_id': source['id'], 'source': source['label'],
                        'severity': 'Error' if result['severity'] == 'Critical' else 'Warning', 'rule': result['rule'],
                        'match': result['match'], 'signature': grouping, 'count': 0, 'first_seen': when,
                        'first_detected': iso(now), 'status': 'Active', 'open': False, 'history': [],
                        'last_ref': {}, 'window': [], 'days': {}}
                finding['message'] = logs.redact(result['message'])[:300]
                finding['notes'] = result['notes']
                finding['count'] += 1
                finding['last_seen'], finding['last_detected'] = when, iso(now)
                finding['last_ref'][file_key] = event['start']
                finding['last_ref'] = dict(list(finding['last_ref'].items())[-20:])
                # Affected items (job files, order numbers): the identifiers grouping masks out.
                refs = finding.setdefault('refs', [])
                for ref in REFERENCE.findall(logs.entry_message(event['lines'][0], profile['format'])):
                    if ref not in refs:
                        refs.append(ref)
                        finding['ref_total'] = finding.get('ref_total', 0) + 1
                finding['refs'] = refs[-20:]
                finding['occurrence'] = {'file': relative, 'file_key': file_key, 'offset': event['start'],
                                         'end': event['end'], 'time': event['time'],
                                         'excerpt': logs.redact(logs.event_text(event))[:4000]}
                day = when[:10]
                finding['days'][day] = finding['days'].get(day, 0) + 1
                finding['days'] = dict(sorted(finding['days'].items())[-3:])
                threshold = result['threshold']
                if threshold:
                    stamp = epoch_of(event['time'], now)
                    window = [item for item in finding['window'] + [stamp] if item > stamp - threshold['minutes'] * 60]
                    finding['window'] = window[-threshold['count'] * 2:]
                    reached = len(window) >= threshold['count']
                else:
                    reached = True
                finding['threshold'] = threshold
                if not reached:
                    continue
                window = self._ws['services'][profile['id']].setdefault('window', {'errors': 0, 'warnings': 0})
                window['errors' if finding['severity'] == 'Error' else 'warnings'] += 1
                run = service_state.get('run')
                if run_start and run is not None and key not in run['findings']:
                    run['findings'].append(key)
                if not finding['open']:
                    finding['open'] = True
                    finding['history'].append({'at': iso(now), 'status': 'Active', 'note': 'Detected'})
                elif finding['status'] == 'Resolved':
                    finding['status'] = 'Active'
                    finding['history'].append({'at': iso(now), 'status': 'Active', 'note': 'Reopened by a new occurrence'})
                finding['history'] = finding['history'][-30:]

    def _prune_findings(self):
        by_service = {}
        for key, finding in self._ws['findings'].items():
            by_service.setdefault(finding['service_id'], []).append((finding['status'] != 'Resolved', finding.get('last_detected', ''), key))
        for items in by_service.values():
            for _, _, key in sorted(items, reverse=True)[self.MAX_FINDINGS:]:
                del self._ws['findings'][key]

    def set_finding_status(self, payload):
        status = payload.get('status')
        if status not in STATUSES:
            raise ValueError('Choose Active, Investigating, or Resolved.')
        with self.lock:
            finding = self.state['findings'].get(payload.get('id'))
            if finding is None:
                raise ValueError('That finding was not found. Refresh the page.')
            if finding['status'] != status:
                entry = {'at': iso(self.clock()), 'status': status, 'note': 'Changed in GiroWatch'}
                finding['status'] = status
                finding['history'] = (finding['history'] + [entry])[-30:]
                if status == 'Resolved':
                    finding['window'] = []  # A threshold must be reached again to reopen.
                if self._ws is not None:
                    self.status_changes.append((finding['id'], status, entry))
                self._save()
            return self.public_finding(finding)

    # ---- WEBMONITOR availability ----------------------------------------

    def _refresh_webmonitor(self):
        path = self.settings.get('webmonitor_path')
        if not path:
            self.webmonitor.update(reports={}, error='WEBMONITOR folder is not configured.', read_at=iso(self.clock()))
            return
        try:
            self.check_path(path)
            reports = self.workers.call(read_webmonitor, path, timeout=self.IO_TIMEOUT * 2)
            self.webmonitor.update(reports=reports, error=None, read_at=iso(self.clock()))
        except (OSError, ValueError) as error:
            self.webmonitor.update(error=f'WEBMONITOR could not be read: {self._describe(error)}', read_at=iso(self.clock()))

    def availability(self, profile):
        name = profile.get('webmonitor', '').strip()
        if not name:
            return {'state': 'not_checked', 'label': 'Not checked', 'detail': 'No WEBMONITOR name is mapped to this service.'}
        if self.webmonitor['error'] and not self.webmonitor['reports']:
            return {'state': 'not_checked', 'label': 'Not checked', 'detail': self.webmonitor['error']}
        report = self.webmonitor['reports'].get(name.casefold())
        if report is None:
            return {'state': 'not_checked', 'label': 'Not checked',
                    'detail': f'No WEBMONITOR report for "{name}" in its last seven daily logs.'}
        reported = report['time'].isoformat(timespec='seconds')
        hours = self.settings['webmonitor_fresh_hours']
        if self.clock() - report['time'].timestamp() > hours * 3600:
            return {'state': 'stale', 'label': 'Stale', 'status': report['status'], 'reported_at': reported,
                    'detail': f'Last WEBMONITOR report was {report["status"]}. WEBMONITOR writes only status changes, '
                              f'so a report older than {hours} hours is not treated as current.'}
        return {'state': report['status'].lower(), 'label': f'WEBMONITOR reports {report["status"]}', 'status': report['status'],
                'reported_at': reported, 'detail': 'Latest status change written by WEBMONITOR. It reports changes only.'}

    # ---- API views ------------------------------------------------------

    @staticmethod
    def _describe(error):
        if isinstance(error, FileNotFoundError):
            return f'Not found: {error.filename or error}'
        return logs.redact(str(error))[:300]

    def public_finding(self, finding):
        today = datetime.fromtimestamp(self.clock()).date().isoformat()
        frequent = finding['days'].get(today, 0) >= self.FREQUENT_PER_DAY
        return {key: deepcopy(finding.get(key)) for key in ('id', 'service_id', 'source_id', 'source', 'severity', 'status', 'message',
                                                            'notes', 'count', 'first_seen', 'last_seen', 'first_detected',
                                                            'last_detected', 'history', 'match', 'threshold', 'open')} | {
            'excerpt': finding.get('occurrence', {}).get('excerpt', ''),
            'refs': list(finding.get('refs', [])), 'ref_total': finding.get('ref_total', 0),
            'file': finding.get('occurrence', {}).get('file'),
            'today': finding['days'].get(today, 0),
            'suggestion': (f'Seen {finding["days"].get(today, 0):,} times today. If this is expected, consider an Ignore '
                           'or Warning rule for it.') if frequent else None}

    def _today(self):
        return datetime.fromtimestamp(self.clock()).date().isoformat()

    def _summary(self, profile):
        service = self.state['services'].get(profile['id'], {})
        today = self._today()
        # Counts cover today only, matching the findings shown in the quick view.
        open_findings = [item for item in self.state['findings'].values()
                         if item['service_id'] == profile['id'] and item['open'] and item['status'] != 'Resolved'
                         and item['days'].get(today)]
        errors = sum(item['severity'] == 'Error' for item in open_findings)
        warnings = len(open_findings) - errors
        last_write = max((state.get('last_write') or '' for state in service.get('sources', {}).values()), default='') or None
        quiet = bool(profile['quiet_minutes'] and last_write
                     and self.clock() - epoch_of(last_write, self.clock()) > profile['quiet_minutes'] * 60)
        condition = service.get('condition', 'not_scanned') if profile['enabled'] else 'not_scanned'
        # Without rules a level-less log can never raise a finding, so "No matching errors" would mislead.
        rules_needed = not profile['rules'] and (not profile['level_rules'] or profile['format'] in LEVELLESS)
        return {'id': profile['id'], 'name': profile['name'], 'enabled': profile['enabled'],
                'category': profile.get('category', 'systems'), 'group': profile.get('group', 'Service'),
                'findings': {'errors': errors, 'warnings': warnings,
                             'investigating': sum(item['status'] == 'Investigating' for item in open_findings),
                             'rules_needed': rules_needed,
                             'label': (f'{errors} error{"s" * (errors != 1)}' if errors else '') +
                                      (' · ' if errors and warnings else '') +
                                      (f'{warnings} warning{"s" * (warnings != 1)}' if warnings else '') or
                                      ('Rules needed' if rules_needed else
                                       'No matching errors in scanned entries' if service.get('last_success_at') else '—')},
                'condition': {'state': condition, 'label': CONDITION_LABELS[condition] if profile['enabled'] else 'Monitoring off',
                              'detail': service.get('detail', '')},
                'availability': self.availability(profile),
                'activity': {'last_write': last_write, 'quiet': quiet, 'quiet_minutes': profile['quiet_minutes']},
                'last_window': deepcopy(service.get('window')),
                'alert': self._alert(profile, service),
                'last_scan_at': service.get('last_scan_at'), 'last_success_at': service.get('last_success_at'),
                'sources': len(service.get('sources', {})),
                'scanning': self.current == profile['id'], 'queued': self.queue_all or profile['id'] in self.queue}

    def _run_counts(self, profile, service):
        """Unresolved errors and warnings in the newest run, for profiles with a run start line."""
        run = service.get('run') or {'started': None, 'findings': []}
        found = [self.state['findings'][key] for key in run['findings'] if key in self.state['findings']]
        found = [item for item in found if item['status'] != 'Resolved']
        errors = sum(item['severity'] == 'Error' for item in found)
        return {'started': run['started'], 'errors': errors, 'warnings': len(found) - errors}

    def _alert(self, profile, service):
        """Errors that decide the strip colour: the newest run, the latest scan, or a per-source look-back window."""
        if profile.get('run_start'):
            run = self._run_counts(profile, service)
            return {'errors': run['errors'], 'warnings': run['warnings'], 'window': 'newest run', 'run_started': run['started']}
        minutes = profile.get('alert_minutes', 0)
        if not minutes:
            return {'errors': (service.get('window') or {}).get('errors', 0), 'window': 'latest scan'}
        if minutes == ALERT_TODAY:
            midnight = datetime.fromtimestamp(self.clock()).replace(hour=0, minute=0, second=0, microsecond=0)
            since, label = midnight.isoformat(timespec='seconds'), 'day so far (since 12:00 AM)'
        else:
            since = iso(self.clock() - minutes * 60)
            label = f'last {minutes // 60} hours' if minutes % 60 == 0 else f'last {minutes} minutes'
        # A finding the team marked Resolved no longer keeps the strip red; a new occurrence reopens it.
        errors = sum(item['severity'] == 'Error' and item['status'] != 'Resolved' and (item.get('last_seen') or '') >= since
                     for item in self.state['findings'].values() if item['service_id'] == profile['id'])
        return {'errors': errors, 'window': label}

    def status(self):
        profiles = self.profiles()
        with self.lock:
            rows = [self._summary(profile) for profile in profiles]
            return {'services': rows, 'settings': deepcopy(self.settings), 'scanning': self.scanning,
                    'webmonitor': {'read_at': self.webmonitor['read_at'], 'error': self.webmonitor['error']},
                    'poll_choices': list(POLL_CHOICES), 'error': self.last_error,
                    'local_test_mode': self.allowed_roots is not None,
                    'discover_root': str(self.allowed_roots[0]) if self.allowed_roots else str(Path(DEFAULT_WEBMONITOR).parent)}

    def details(self, service_id):
        profile = self.profile(service_id)
        with self.lock:
            service = deepcopy(self.state['services'].get(service_id, {}))
            today = self._today()
            # The quick view lists only what was seen today; older findings stay stored and reopen on a new occurrence.
            findings = [self.public_finding(item) for item in self.state['findings'].values()
                        if item['service_id'] == service_id and item['open'] and item['days'].get(today)]
        order = {'Active': 0, 'Investigating': 1, 'Resolved': 2}
        findings.sort(key=lambda item: item['last_detected'] or '', reverse=True)
        findings.sort(key=lambda item: (order[item['status']], item['severity'] != 'Error'))
        sources = []
        for source_id, state in sorted(service.get('sources', {}).items(), key=lambda item: item[1]['label'].casefold()):
            sources.append({'id': source_id, 'label': state['label'], 'active_file': state.get('active'),
                            'active_path': str(Path(profile['root']) / state['active']) if state.get('active') else None,
                            'condition': {'state': state['condition'], 'label': CONDITION_LABELS[state['condition']], 'detail': state['detail']},
                            'last_write': state.get('last_write'), 'coverage': state.get('coverage'),
                            'unread_bytes': state.get('unread_bytes', 0), 'gaps': state.get('gaps', []),
                            'files': [{'path': cursor['path'], 'offset': cursor['offset'], 'size': cursor['size']}
                                      for cursor in state['files'].values()]})
        return {'service': self._summary(profile), 'profile': deepcopy(profile), 'sources': sources, 'findings': findings,
                'presets': {key: value['label'] for key, value in logs.PRESETS.items()}}

    def log_context(self, service_id, finding_id='', source_id='', lines=40):
        """Bounded, redacted context around a finding, or the end of a source's current log."""
        profile = self.profile(service_id)
        with self.lock:
            if finding_id:
                finding = self.state['findings'].get(finding_id)
                if finding is None or finding['service_id'] != service_id:
                    raise ValueError('That finding was not found. Refresh the page.')
                occurrence = deepcopy(finding['occurrence'])
            else:
                state = self.state['services'].get(service_id, {}).get('sources', {}).get(source_id)
                if state is None:
                    raise ValueError('Scan this service before opening its logs.')
                occurrence = {'file': state.get('active'), 'offset': None}
        if not occurrence.get('file'):
            return {'available': False, 'note': 'No current log file was found for this source.', 'lines': []}
        path = Path(profile['root']) / occurrence['file']
        self.check_path(path)
        try:
            window = self.workers.call(self._read_context, path, occurrence, timeout=self.IO_TIMEOUT)
        except FileNotFoundError:
            return {'available': False, 'file': occurrence['file'], 'lines': [],
                    'note': 'The log has rotated or been removed since this was recorded, and its renamed copy was not found.'}
        except logs.LockedError:
            return {'available': False, 'file': occurrence['file'], 'lines': [], 'note': 'The log is temporarily locked by its writer. Try again shortly.'}
        except OSError as error:
            return {'available': False, 'file': occurrence['file'], 'lines': [], 'note': f'Context is unavailable: {self._describe(error)}'}
        found, start, data, size, moved = window
        decoded, position = [], start
        for raw in data.split(b'\n'):
            decoded.append((position, logs.decode_line(raw)))
            position += len(raw) + 1
        cut_before = start > 0
        if cut_before:
            decoded = decoded[1:]
        cut_after = start + len(data) < size
        if cut_after and decoded:
            decoded = decoded[:-1]
        if occurrence.get('offset') is None:
            target = None
            # A trailing newline leaves one empty entry at the end.
            chosen = decoded[:-1] if decoded and not decoded[-1][1] else decoded
            truncated_before, truncated_after = cut_before, False
        else:
            target = max((index for index, (offset, _) in enumerate(decoded) if offset <= occurrence['offset']), default=0)
            chosen = decoded[:-1] if decoded and not decoded[-1][1] and not cut_after else decoded
            truncated_before, truncated_after = cut_before, cut_after
        rows = [{'text': logs.redact(text)[:2000] + (' … [line shortened]' if len(text) > 2000 else ''),
                 'target': target is not None and index == target} for index, (_, text) in enumerate(chosen)]
        return {'available': True, 'file': found, 'lines': rows, 'truncated_before': truncated_before,
                'truncated_after': truncated_after,
                'note': 'This log was renamed by rotation; showing it at its new name.' if moved else ''}

    def _read_context(self, path, occurrence):
        found, moved = path, False
        if occurrence.get('file_key'):
            try:
                stat = path.stat()
                matches = logs.file_key(stat) == occurrence['file_key']
            except FileNotFoundError:
                matches, stat = False, None
            if not matches:
                for item in rotation_candidates(path.parent, path.name, now=self.clock(), hours=24 * 14):
                    candidate = path.parent / item['name']
                    if logs.file_key(candidate.stat()) == occurrence['file_key']:
                        found, moved = candidate, True
                        break
                else:
                    raise FileNotFoundError(str(path))
        size = found.stat().st_size
        if occurrence.get('offset') is None:
            start = max(0, size - self.FULL_LOG_BYTES)
            length = size - start
        else:
            # A finding opens the whole file with the finding marked. Only a file over FULL_LOG_BYTES is cut,
            # to the newest part, or around the finding when the finding is older than that part.
            start = max(0, min(size - self.FULL_LOG_BYTES, occurrence['offset'] - self.FULL_LOG_BYTES // 2))
            length = min(size - start, self.FULL_LOG_BYTES)
        data = logs.read_range(found, start, max(0, length))
        relative = str(Path(occurrence['file']).parent / found.name) if moved else occurrence['file']
        return relative, start, data, size, moved
