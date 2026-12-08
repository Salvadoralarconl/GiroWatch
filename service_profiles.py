"""Service log profiles: validation, source enumeration, file selection and discovery.

A profile names one service and says which files are its logs. A file rule
either reads the root folder or treats each subfolder as its own source (for
example one source per payer endpoint), so one service can have many sources.
Everything here only lists folders and reads small samples; nothing is written.
"""
from datetime import datetime, date
import fnmatch
import os
from pathlib import Path, PureWindowsPath
import re
import secrets
import time

from error_review import SEVERITIES
from service_logs import PRESETS, read_range, entry_start, decode_line

SELECTIONS = {'fixed': 'Fixed file name', 'dated': 'Newest dated file', 'newest': 'Newest matching file'}
# Monitoring view boxes. A source is placed by its purpose and owner, not its file name;
# Systems sources carry an Office or Service label.
CATEGORIES = ('operations', 'agencies', 'customers', 'systems', 'webservices')
SYSTEM_GROUPS = ('Service', 'Office')
ALERT_TODAY = -1
DEFAULT_INCLUDE = ['*.log', '*.txt']
DEFAULT_EXCLUDE = ['*.gz', '*.zip', '*.bak', '*bkp*', '*old*', '*.tmp', '*.btr', '*.mkd', '.ds_store']
MAX_LISTING = 5000
INACTIVE_DAYS = 30
# The first set agreed for review; discovery tags these but never enables them.
RECOMMENDED = ['AgentService', 'CustomerRestServices', 'PayerRest', 'Sales', 'Signature', 'Update', 'WebAuthn',
               'WebServ', 'Epayer', 'FAXJOBPROCESS', 'IncomingJobDistProcess', 'OutgoingJobProcess', 'EnvDist',
               'ACCTING', 'CCDEBUG', 'Pyins', 'PasswordGenerator']
DATE = r'(?P<date>\d{4}-?\d{2}-?\d{2})'


def _text(value, label, limit, required=True):
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise ValueError(f'{label} must be text of up to {limit} characters.')
    return value.strip()


def _globs(value, label):
    if not isinstance(value, list) or len(value) > 30 or not all(isinstance(item, str) and 0 < len(item.strip()) <= 120 for item in value):
        raise ValueError(f'{label} must be a list of up to 30 file patterns.')
    return [item.strip() for item in value]


def validate_rules(rules):
    """Existing Warning/Critical/Ignore rules, plus an optional count-in-window threshold."""
    if not isinstance(rules, list) or len(rules) > 200:
        raise ValueError('Use up to 200 error rules.')
    cleaned = []
    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get('match'), str) or not rule['match'].strip():
            raise ValueError('Every rule needs nonempty match text.')
        if rule.get('severity') not in SEVERITIES:
            raise ValueError('Each rule needs Ignore, Warning, or Critical.')
        item = {'match': rule['match'].strip()[:500], 'severity': rule['severity'],
                'message': _text(rule.get('message', ''), 'A rule message', 300, required=False),
                'notes': _text(rule.get('notes', ''), 'Rule notes', 4000, required=False),
                'case_sensitive': rule.get('case_sensitive', False)}
        if not isinstance(item['case_sensitive'], bool):
            raise ValueError('case_sensitive must be true or false.')
        threshold = rule.get('threshold')
        if threshold:
            count, minutes = threshold.get('count'), threshold.get('minutes')
            if type(count) is not int or type(minutes) is not int or not 2 <= count <= 100000 or not 1 <= minutes <= 10080:
                raise ValueError('A threshold needs 2 to 100,000 matches within 1 to 10,080 minutes.')
            item['threshold'] = {'count': count, 'minutes': minutes}
        cleaned.append(item)
    return cleaned


def validate_service_profile(payload, existing_ids=()):
    if not isinstance(payload, dict):
        raise ValueError('A service profile must be an object.')
    service_id = payload.get('id') or ('svc-' + secrets.token_hex(5))
    if not isinstance(service_id, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{2,63}', service_id):
        raise ValueError('The service id is invalid.')
    root = _text(payload.get('root', ''), 'The log folder', 400)
    if not (Path(root).is_absolute() or PureWindowsPath(root).is_absolute()):
        raise ValueError('Enter an absolute log folder path.')
    files = payload.get('files')
    if not isinstance(files, list) or not 1 <= len(files) <= 10:
        raise ValueError('Add one to ten file rules.')
    rules = []
    for item in files:
        if not isinstance(item, dict):
            raise ValueError('Each file rule must be an object.')
        folder = _text(item.get('folder', ''), 'A file rule folder', 200, required=False).strip('\\/')
        if folder != '*' and ('..' in Path(folder).parts or Path(folder).is_absolute() or ':' in folder):
            raise ValueError('A file rule folder must be inside the log folder.')
        selection = item.get('selection')
        if selection not in SELECTIONS:
            raise ValueError('Choose fixed, dated, or newest for each file rule.')
        name = _text(item.get('name', ''), 'A file name or pattern', 200)
        if '/' in name or '\\' in name:
            raise ValueError('A file name or pattern cannot contain folders.')
        if selection == 'dated' and '{date}' not in name:
            raise ValueError('A dated file pattern needs {date}, for example customer-{date}.log.')
        if '{folder}' in name and folder != '*':
            raise ValueError('{folder} can only be used when each subfolder is a source.')
        rules.append({'folder': folder, 'selection': selection, 'name': name})
    profile = {
        'id': service_id,
        'name': _text(payload.get('name', ''), 'The service name', 120),
        'root': root,
        'files': rules,
        'recursive': payload.get('recursive', False),
        'include': _globs(payload.get('include', DEFAULT_INCLUDE), 'Include filters'),
        'exclude': _globs(payload.get('exclude', DEFAULT_EXCLUDE), 'Exclude filters'),
        'format': payload.get('format', 'log4j'),
        'level_rules': payload.get('level_rules', True),
        'rules': validate_rules(payload.get('rules', [])),
        'quiet_minutes': payload.get('quiet_minutes', 0),
        # 0: red only when the latest scan found an error; ALERT_TODAY (-1): red for errors since 12:00 AM local;
        # otherwise red for errors seen within this many minutes.
        'alert_minutes': payload.get('alert_minutes', 0),
        'webmonitor': _text(payload.get('webmonitor', ''), 'The WEBMONITOR name', 120, required=False),
        'enabled': payload.get('enabled', True),
        'category': payload.get('category', 'systems'),
        'group': payload.get('group', 'Service'),
        # A line that starts a new run (web services log in every 10 minutes). When set, the row colour
        # comes only from the newest run, like the interfaces' BEGIN PROCESS.
        'run_start': _text(payload.get('run_start', ''), 'The run start text', 120, required=False),
    }
    if profile['category'] == 'webservices' and not profile['run_start']:
        profile['run_start'] = 'Executing Login'
    if profile['category'] not in CATEGORIES:
        raise ValueError('Choose Operations, Agents, Web services, Agencies, or Systems.')
    if profile['category'] != 'systems':
        profile['group'] = ''
    elif profile['group'] not in SYSTEM_GROUPS:
        raise ValueError('Label a Systems source as Service or Office.')
    if not isinstance(profile['recursive'], bool) or not isinstance(profile['level_rules'], bool) or not isinstance(profile['enabled'], bool):
        raise ValueError('Subfolders, level rules and enabled must be true or false.')
    if profile['format'] not in PRESETS:
        raise ValueError('Choose a parser preset.')
    if type(profile['quiet_minutes']) is not int or not 0 <= profile['quiet_minutes'] <= 10080:
        raise ValueError('The quiet threshold must be 0 to 10,080 minutes.')
    if type(profile['alert_minutes']) is not int or not (profile['alert_minutes'] == ALERT_TODAY or 0 <= profile['alert_minutes'] <= 10080):
        raise ValueError('The red window must be 0 to 10,080 minutes.')
    return profile


def matches(name, patterns):
    lowered = name.casefold()
    return any(fnmatch.fnmatchcase(lowered, pattern.casefold()) for pattern in patterns)


def list_folder(folder):
    """Files and subfolders of one folder, without following links."""
    files, folders = [], []
    with os.scandir(folder) as entries:
        for count, entry in enumerate(entries):
            if count >= MAX_LISTING:
                break
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    folders.append(entry.name)
                elif entry.is_file(follow_symlinks=False):
                    stat = entry.stat(follow_symlinks=False)
                    files.append({'name': entry.name, 'size': stat.st_size, 'mtime': stat.st_mtime})
            except OSError:
                continue
    return files, sorted(folders, key=str.casefold)


def enumerate_sources(profile, lister=list_folder):
    """Expand file rules into stable sources. Source ids survive renames of the profile."""
    root = Path(profile['root'])
    if not root.is_dir():
        raise FileNotFoundError(f'The log folder is unavailable: {profile["root"]}')
    sources = []
    root_listing = None
    for index, rule in enumerate(profile['files']):
        if rule['folder'] == '*':
            if root_listing is None:
                root_listing = lister(root)
            for folder in root_listing[1]:
                if matches(folder, profile['exclude']):
                    continue
                sources.append({'id': f'{folder}|{rule["name"]}', 'folder': folder, 'rule': index,
                                'label': folder, 'pattern': rule['name'].replace('{folder}', folder)})
        else:
            sources.append({'id': f'{rule["folder"] or "."}|{rule["name"]}', 'folder': rule['folder'], 'rule': index,
                            'label': rule['folder'] or rule['name'].replace('{date}', '…'), 'pattern': rule['name']})
    return sources


def dated_regex(pattern):
    escaped = re.escape(pattern).replace(re.escape('{date}'), DATE)
    return re.compile(escaped + r'$', re.I)


def file_date(match):
    digits = match.group('date').replace('-', '')
    try:
        return datetime.strptime(digits, '%Y%m%d').date()
    except ValueError:
        return None


def select_files(profile, source, lister=list_folder, now=None):
    """Return the active file plus recent same-family files that may still be written to.

    The second list supports date handoffs and late writes; it is bounded by
    the caller's late-write window.
    """
    now = now or time.time()
    rule = profile['files'][source['rule']]
    folder = Path(profile['root']) / source['folder']
    if rule['selection'] == 'fixed':
        name = source['pattern']
        try:
            stat = (folder / name).stat()
            return {'active': str(Path(source['folder']) / name) if source['folder'] else name,
                    'active_mtime': stat.st_mtime, 'previous': []}
        except FileNotFoundError:
            return {'active': None, 'active_mtime': None, 'previous': []}
    files = _walk(folder, profile['recursive'] and rule['selection'] == 'newest', lister)
    candidates = []
    if rule['selection'] == 'dated':
        regex = dated_regex(source['pattern'])
        for relative, info in files:
            match = regex.fullmatch(Path(relative).name)
            if match and not matches(Path(relative).name, profile['exclude']) and (day := file_date(match)):
                candidates.append((day, info['mtime'], relative))
    else:
        for relative, info in files:
            name = Path(relative).name
            if fnmatch.fnmatchcase(name.casefold(), source['pattern'].casefold()) and matches(name, profile['include']) \
                    and not matches(name, profile['exclude']):
                candidates.append((date.min, info['mtime'], relative))
    candidates.sort(reverse=True)
    if not candidates:
        return {'active': None, 'active_mtime': None, 'previous': []}
    prefix = Path(source['folder'])
    joined = [(str(prefix / rel) if source['folder'] else rel, mtime) for _, mtime, rel in candidates]
    return {'active': joined[0][0], 'active_mtime': joined[0][1], 'previous': joined[1:4]}


def _walk(folder, recursive, lister):
    found, pending = [], [(folder, '')]
    while pending and len(found) < MAX_LISTING:
        current, relative = pending.pop()
        files, folders = lister(current)
        found.extend((str(Path(relative) / item['name']) if relative else item['name'], item) for item in files)
        if recursive and relative.count(os.sep) < 2:
            pending.extend((current / name, str(Path(relative) / name) if relative else name) for name in folders)
    return found


def rotation_candidates(folder, active_name, lister=list_folder, now=None, hours=48):
    """Recently modified siblings that a rotated or renamed log may now be called."""
    now = now or time.time()
    files, _ = lister(folder)
    recent = [item for item in files if item['name'] != active_name and now - item['mtime'] <= hours * 3600
              and not item['name'].lower().endswith(('.gz', '.zip'))]
    return sorted(recent, key=lambda item: -item['mtime'])[:10]


# ---- Discovery --------------------------------------------------------------

def sample_format(path):
    """Guess a parser preset from the last few KB of a file (read-only)."""
    try:
        size = path.stat().st_size
        data = read_range(path, max(0, size - 8192), 8192)
    except OSError:
        return 'plain'
    # A tail read starts mid-line, so its first line is skipped.
    lines = [decode_line(raw) for raw in data.split(b'\n')[1 if size > 8192 else 0:] if raw.strip()][-40:]
    best, score = 'plain', 0
    for preset in ('log4j', 'errstop', 'dotted', 'us_time', 'us_24h_errors', 'quoted'):
        hits = sum(entry_start(line, preset) is not None for line in lines)
        if hits > score:
            best, score = preset, hits
    return best if score >= max(1, len(lines) // 4) else 'plain'


def _family(name):
    stem = re.sub(r'(\.\d+)$', '', name)
    return re.sub(r'(?i)(bkp|backup|old\d*|\.bak)$', '', Path(stem).stem).strip('_ -.') or name


def discover(root, lister=list_folder, now=None):
    """Suggest one candidate per active subfolder and per root log family. Nothing is saved."""
    now = now or time.time()
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f'The folder is unavailable: {root}')
    files, folders = lister(root)
    candidates = []
    recommended = {name.casefold() for name in RECOMMENDED}
    for folder in folders:
        if folder.casefold() == 'webmonitor':
            continue
        try:
            candidate = _folder_candidate(root, folder, lister, now)
        except OSError:
            continue
        if candidate:
            candidate['recommended'] = folder.casefold() in recommended
            candidates.append(candidate)
    families = {}
    for item in files:
        name = item['name']
        if matches(name, DEFAULT_EXCLUDE) or not (matches(name, DEFAULT_INCLUDE) or re.search(r'\.(log|txt)\.\d+$', name, re.I)):
            continue
        family = _family(name)
        current = families.get(family.casefold())
        rotated = bool(re.search(r'\.\d+$', name))
        if not rotated and (current is None or item['mtime'] > current['mtime']):
            families[family.casefold()] = {**item, 'family': family, 'rotated': (current or {}).get('rotated', False)}
        elif rotated and current is not None:
            current['rotated'] = True
        elif rotated:
            families.setdefault(family.casefold() + '#rotated', {**item, 'family': family, 'only_rotated': True})
    for key, item in sorted(families.items()):
        if item.get('only_rotated'):
            continue
        rotated = item.get('rotated') or any(other['name'].casefold().startswith(item['name'].casefold() + '.') for other in files)
        inactive = now - item['mtime'] > INACTIVE_DAYS * 86400
        candidates.append({
            'profile': {'name': item['family'], 'root': str(root), 'files': [{'folder': '', 'selection': 'fixed', 'name': item['name']}],
                        'recursive': False, 'include': DEFAULT_INCLUDE, 'exclude': DEFAULT_EXCLUDE,
                        'format': sample_format(root / item['name']), 'level_rules': True, 'rules': [],
                        'quiet_minutes': 0, 'webmonitor': '', 'enabled': True},
            'kind': 'root file', 'last_write': datetime.fromtimestamp(item['mtime']).isoformat(timespec='seconds'),
            'inactive': inactive, 'recommended': item['family'].casefold() in recommended,
            # Root files come from desktop and batch programs; whether each is Office or Service needs review.
            'notes': (['Rotates to .1 files'] if rotated else []) + ['Office or Service label to confirm']})
    candidates.sort(key=lambda item: (not item['recommended'], item['inactive'], item['profile']['name'].casefold()))
    return candidates


def _folder_candidate(root, folder, lister, now):
    path = root / folder
    files, subfolders = lister(path)
    logs = [item for item in files if matches(item['name'], DEFAULT_INCLUDE) and not matches(item['name'], DEFAULT_EXCLUDE)]
    rules, notes, newest = [], [], max([item['mtime'] for item in logs], default=0)
    per_source = []
    for sub in subfolders:
        if matches(sub, DEFAULT_EXCLUDE):
            continue
        try:
            sub_files, _ = lister(path / sub)
        except OSError:
            continue
        named = [item for item in sub_files if item['name'].casefold().startswith(sub.casefold())
                 and matches(item['name'], DEFAULT_INCLUDE)]
        if named:
            per_source.append((sub, named))
    if len(per_source) >= 2:
        sample = max((item for _, named in per_source for item in named), key=lambda item: item['mtime'])
        sub = next(sub for sub, named in per_source if sample in named)
        pattern = _date_pattern(sample['name'], sub)
        if pattern:
            rules.append({'folder': '*', 'selection': 'dated', 'name': pattern})
        else:
            rules.append({'folder': '*', 'selection': 'fixed', 'name': sample['name'].replace(sub, '{folder}', 1)})
        notes.append(f'{len(per_source)} subfolders become separate sources')
        newest = max(newest, sample['mtime'])
    if logs:
        # The live file, not yesterday's app-YYYYMMDD.log roll-over copy.
        latest = max(logs, key=lambda item: (not re.match(r'(?i)app-\d{8}\.log$', item['name']), item['mtime']))
        pattern = _date_pattern(latest['name'])
        if pattern:
            rules.insert(0, {'folder': '', 'selection': 'dated', 'name': pattern})
        else:
            rules.insert(0, {'folder': '', 'selection': 'fixed', 'name': latest['name']})
            if any(re.match(r'(?i)app-\d{8}\.log$', item['name']) for item in logs):
                notes.append('Rolls over to app-YYYYMMDD.log')
        sample_path = path / latest['name']
    elif rules:
        sample_path = path / per_source[0][0] / per_source[0][1][0]['name']
    elif subfolders:
        # Nested layouts (for example APPLOG\Month.log) use the newest matching file.
        for sub in subfolders:
            try:
                nested, _ = lister(path / sub)
            except OSError:
                continue
            nested_logs = [item for item in nested if matches(item['name'], DEFAULT_INCLUDE)]
            if nested_logs:
                latest = max(nested_logs, key=lambda item: item['mtime'])
                rules.append({'folder': sub, 'selection': 'newest', 'name': '*.log'})
                newest, sample_path = latest['mtime'], path / sub / latest['name']
                break
        if not rules:
            return None
    else:
        return None
    gz = sum(item['name'].lower().endswith('.gz') for item in files)
    if gz:
        notes.append(f'{gz} compressed archives are not read')
    return {'profile': {'name': folder, 'root': str(path), 'files': rules, 'recursive': False,
                        'include': DEFAULT_INCLUDE, 'exclude': DEFAULT_EXCLUDE, 'format': sample_format(sample_path),
                        'level_rules': True, 'rules': [], 'quiet_minutes': 0,
                        'webmonitor': _exact_webmonitor(folder), 'enabled': True},
            'kind': 'folder', 'last_write': datetime.fromtimestamp(newest).isoformat(timespec='seconds') if newest else None,
            'inactive': not newest or now - newest > INACTIVE_DAYS * 86400, 'notes': notes}


def _date_pattern(name, folder=None):
    match = re.search(r'(\d{4}-\d{2}-\d{2}|\d{8})', name)
    if not match or (folder and not name.casefold().startswith(folder.casefold())):
        return None
    pattern = name[:match.start()] + '{date}' + name[match.end():]
    if re.fullmatch(r'(?i)app-\{date\}\.log', pattern):
        return None
    return pattern.replace(folder, '{folder}', 1) if folder else pattern


# Only names that are spelled the same in WEBMONITOR are pre-filled.
WEBMONITOR_EXACT = {'signature': 'Signature', 'update': 'Update', 'sales': 'Sales', 'epayer': 'EPayer'}


def _exact_webmonitor(folder):
    return WEBMONITOR_EXACT.get(folder.casefold(), '')
