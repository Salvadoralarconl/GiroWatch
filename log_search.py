"""Search every log GiroWatch knows about and say which payer each match belongs to.

Sources: payer app folders (Configuration › Log Folders), Log sources services
(Operations, Agents) and the Logs library. Files are read with a shared,
read-only handle and never changed. Plain text matching, no models.
"""
from collections import deque
from datetime import date, datetime, timedelta
import fnmatch
import hashlib
import os
from pathlib import Path
import queue
import re
import threading
import time

import service_logs as logs
from payers import PayerMatcher, PayerDirectory, norm

BEFORE = AFTER = 12          # context lines kept around each match
MAX_BLOCK_LINES = 120
MAX_HITS_PER_FILE = 40
MAX_RESULTS = 300
MAX_FILE_BYTES = 256 * 1024 * 1024
MAX_FILES_PER_SOURCE = 400
WORKERS = 6
LIST_SECONDS = 20
SEARCH_SECONDS = 90
CHUNK = 1024 * 1024
NAME_DATE = re.compile(r'(?<!\d)(20\d{2})[-_.]?([01]\d)[-_.]?([0-3]\d)(?!\d)')
CATEGORY_LABELS = {'operations': 'Operations', 'customers': 'Agents', 'agencies': 'Agencies', 'systems': 'Systems',
                   'webservices': 'Web service'}


def date_range(start, end):
    today = datetime.now().astimezone().date()
    try:
        first = date.fromisoformat(start) if start else today
        last = date.fromisoformat(end) if end else (first if start else today)
    except ValueError as error:
        raise ValueError('Choose valid From and To dates.') from error
    if first > last:
        raise ValueError('From must be on or before To.')
    if (last - first).days > 93:
        raise ValueError('Search up to three months at a time.')
    return first, last


def name_date(filename):
    match = NAME_DATE.search(filename)
    if match:
        try:
            return date(int(match[1]), int(match[2]), int(match[3]))
        except ValueError:
            return None
    return None


def entry_time(line):
    for spec in logs.PRESETS.values():
        if spec['start'] is not None and (match := spec['start'].match(line)):
            return logs.parse_time(match.group(1)) or ''
    return ''


def collect_sources(store):
    """Every place a log can be: (owner, kind, label, folder, recursive, patterns, excludes, redact)."""
    from web_service import read_json
    test_mode = getattr(store, 'local_test_mode', False)
    sources = []
    for name, folder in read_json(store.root / 'folder_profiles.json', {}).items():
        sources.append({'name': name, 'kind': 'payer', 'label': 'Payer', 'application': name,
                        'folder': folder['path'], 'recursive': folder.get('recursive', True),
                        'patterns': ['*.log', '*.txt'], 'exclude': [], 'redact': False})
    for profile in store.services.profiles():
        label = CATEGORY_LABELS.get(profile.get('category'), 'Log source')
        for rule in profile.get('files', []):
            pattern = rule['name'].replace('{date}', '*').replace('{folder}', '*') or '*'
            any_folder = rule['folder'] == '*'
            sources.append({'name': profile['name'], 'kind': 'service', 'label': label, 'application': profile['name'],
                            'folder': profile['root'] if any_folder else str(Path(profile['root']) / rule['folder']),
                            'recursive': any_folder or profile.get('recursive', False),
                            'patterns': [pattern], 'exclude': profile.get('exclude', []), 'redact': True,
                            'category': profile.get('category')})
    library = store.log_library.library()
    categories = {item['id']: item['name'] for item in library.get('categories', [])}
    for item in library.get('logs', []):
        sources.append({'name': item['name'], 'kind': 'library', 'label': categories.get(item.get('category'), 'Logs'),
                        'application': item['name'], 'folder': item['path'], 'recursive': False,
                        'patterns': ['*.log', '*.txt'], 'exclude': [], 'redact': True})
    if test_mode:
        allowed = []
        for source in sources:
            try:
                if source['kind'] != 'payer':
                    store.services.check_path(source['folder'])
                allowed.append(source)
            except ValueError:
                pass
        sources = allowed
    return sources


def list_files(source, first, last):
    """Files of one source that can hold entries between first and last."""
    root = Path(source['folder'])
    since = datetime.combine(first, datetime.min.time()).timestamp()
    if root.is_file():
        candidates = [root]
    elif root.is_dir():
        candidates = []
        for directory, children, names in os.walk(root, followlinks=False):
            children[:] = [child for child in children if not Path(directory, child).is_symlink()]
            for name in names:
                if any(fnmatch.fnmatch(name.casefold(), pattern.casefold()) for pattern in source['patterns']) \
                        and not any(fnmatch.fnmatch(name.casefold(), pattern.casefold()) for pattern in source['exclude']):
                    candidates.append(Path(directory, name))
            if not source['recursive']:
                break
    else:
        raise FileNotFoundError(f'{source["name"]}: folder unavailable ({root})')
    chosen = []
    for path in candidates:
        try:
            stat = path.stat()
        except OSError:
            continue
        day = name_date(path.name)
        if day is not None and not first <= day <= last:
            continue
        if stat.st_mtime < since:
            continue  # Not written since the From date.
        chosen.append((stat.st_mtime, path, stat.st_size))
    chosen.sort(reverse=True)
    return chosen[:MAX_FILES_PER_SOURCE], len(chosen) > MAX_FILES_PER_SOURCE


def search_file(path, pattern, size):
    """Return blocks of lines around each match, reading at most MAX_FILE_BYTES from the end."""
    start = max(0, size - MAX_FILE_BYTES)
    blocks, current, previous, number, truncated = [], None, deque(maxlen=BEFORE), 0, False
    with logs.open_shared(path) as handle:
        handle.seek(start)
        remainder = b''
        skip_first = start > 0
        while True:
            chunk = handle.read(CHUNK)
            data = remainder + chunk
            if not chunk:
                parts, remainder = ([data] if data else []), b''
            else:
                parts = data.split(b'\n')
                remainder = parts.pop()
            for raw in parts:
                if skip_first:
                    skip_first = False
                    continue  # A cut line at the start of a tail read.
                number += 1
                text = logs.decode_line(raw)
                matched = pattern.search(text) is not None
                if current is not None and current['remaining'] > 0 and len(current['lines']) < MAX_BLOCK_LINES:
                    current['lines'].append(text)
                    if matched:
                        current['hits'].append(len(current['lines']) - 1)
                        current['remaining'] = AFTER
                    else:
                        current['remaining'] -= 1
                elif matched:
                    if len(blocks) >= MAX_HITS_PER_FILE:
                        truncated = True
                        break
                    current = {'start_line': number - len(previous), 'lines': list(previous) + [text],
                               'hits': [len(previous)], 'remaining': AFTER}
                    blocks.append(current)
                previous.append(text)
            if truncated or not chunk:
                break
    return blocks, truncated, start > 0


def run_parallel(tasks, seconds):
    """Run (key, function) tasks on daemon threads; tasks still waiting on a drive at the deadline are abandoned."""
    work, results, lock, done = queue.Queue(), {}, threading.Lock(), threading.Event()
    for task in tasks:
        work.put(task)
    remaining = [len(tasks)]
    if not tasks:
        return results, []

    def worker():
        while True:
            try:
                key, function = work.get_nowait()
            except queue.Empty:
                return
            try:
                value = ('ok', function())
            except Exception as error:  # Reported to the user as a warning.
                value = ('error', error)
            with lock:
                results[key] = value
                remaining[0] -= 1
                if not remaining[0]:
                    done.set()

    for _ in range(min(WORKERS, len(tasks))):
        threading.Thread(target=worker, name='girowatch-search', daemon=True).start()
    done.wait(seconds)
    with lock:
        return dict(results), [key for key, _ in tasks if key not in results]


FULL_VIEW_BYTES = 8 * 1024 * 1024


def source_for(store, file):
    """The search source a file belongs to, so only files search may read can be opened whole."""
    target = Path(str(file or ''))
    if not target.is_absolute() or not target.is_file():
        raise ValueError('That log file is not available any more.')
    resolved = target.resolve()
    name = target.name.casefold()
    for source in collect_sources(store):
        root = Path(source['folder'])
        try:
            root_resolved = root.resolve()
        except OSError:
            continue
        if resolved == root_resolved:
            return source
        if root_resolved not in resolved.parents:
            continue
        if not source['recursive'] and resolved.parent != root_resolved:
            continue
        included = any(fnmatch.fnmatch(name, pattern.casefold()) for pattern in source['patterns'])
        excluded = any(fnmatch.fnmatch(name, pattern.casefold()) for pattern in source['exclude'])
        if included and not excluded:
            return source
    raise ValueError('That file is not one of the logs GiroWatch searches.')


def read_search_file(store, file):
    """A searched log shown whole (the newest 8 MB of a larger file), with sensitive values masked like search."""
    source = source_for(store, file)
    path = Path(file)
    size = path.stat().st_size
    start = max(0, size - FULL_VIEW_BYTES)
    with logs.open_shared(path) as handle:
        first_line = 1
        if start:
            # Count the lines before the shown part so line numbers match the search results.
            remaining = start
            while remaining:
                chunk = handle.read(min(CHUNK, remaining))
                if not chunk:
                    break
                first_line += chunk.count(b'\n')
                remaining -= len(chunk)
            handle.seek(start)
        data = handle.read(size - start)
    lines = data.split(b'\n')
    if start and lines:
        lines = lines[1:]  # The first line may be cut in half.
        first_line += 1
    if lines and not lines[-1]:
        lines.pop()
    text = [logs.decode_line(raw) for raw in lines]
    if source['redact']:
        text = [logs.redact(line) for line in text]
    return {'file': str(path), 'filename': path.name, 'source': source['name'], 'first_line': first_line,
            'lines': [line[:4000] for line in text], 'truncated_before': start > 0}


# Girosol orders: 2000 + agent code (7 digits) + order number (6 digits) + version (C00, C01 for a re-issue...),
# e.g. 20000505003011195C00. Some logs drop the 2000 (0505003011195C00) or put a hyphen between agent and order
# (20000383601-011913C00); every pattern below accepts all of those written forms.
ORDER_WRITTEN = re.compile(r'^(?:2000)?(\d{7})-?(\d{6})(C\d{2})?$', re.I)
# Or just the agent and order number: "505003 011195", "505003-011195", "505003/11195".
ORDER_PAIR = re.compile(r'^(\d{1,7})\s*[-/ ]\s*(\d{1,6})$')
MODES = ('text', 'order', 'number', 'agent')
EDGE_BEFORE, EDGE_AFTER = r'(?<![A-Za-z0-9])', r'(?![A-Za-z0-9])'


def order_source(agent, number, version=None):
    """Every written form of the orders matching these parts (a part of None matches any digits)."""
    return (EDGE_BEFORE + r'(?:2000)?' + (agent or r'\d{7}') + r'-?' + (number or r'\d{6}')
            + (re.escape(version.upper()) if version else r'(?:C\d{2})?') + EDGE_AFTER)


def query_pattern(query, mode='text'):
    """The search pattern for a query in a search mode, and the order parts it names (else None).
    text: the typed text as is. order: one order, every version unless one is typed (…C01).
    number: that order number from any agent. agent: every order from that agent."""
    if mode not in MODES:
        raise ValueError('Choose Any text, Order, Order number or Agent number.')
    if mode == 'order':
        match = ORDER_WRITTEN.match(query) or ORDER_PAIR.match(query)
        if not match:
            raise ValueError('Type an order as 20000505003011195C00, 0505003011195C00 or agent and order number (505003 011195).')
        agent, number = match[1].zfill(7), match[2].zfill(6)
        version = match[3].upper() if match.re is ORDER_WRITTEN and match[3] else None
        source = order_source(agent, number, version)
        return re.compile(source, re.I), source, {'agent': agent.lstrip('0') or '0', 'number': number, 'version': version}
    if mode in ('number', 'agent'):
        digits = query.replace(' ', '')
        size = 6 if mode == 'number' else 7
        if not digits.isdigit() or len(digits) > size:
            raise ValueError(f'Type the {"order number (up to 6 digits)" if mode == "number" else "agent number (up to 7 digits)"}.')
        part = digits.zfill(size)
        source = order_source(part, None) if mode == 'agent' else order_source(None, part)
        parts = {'agent': part.lstrip('0') or '0'} if mode == 'agent' else {'number': part}
        return re.compile(source, re.I), source, parts
    source = EDGE_BEFORE + re.escape(query) + EDGE_AFTER
    return re.compile(source, re.I), source, None


def contact_groups(record):
    """A Contacts entry's Main payer groups (Main payer, country, Py codes). Older entries are one group."""
    groups = record.get('groups')
    if isinstance(groups, list) and groups:
        return [{'main': str(group.get('main') or '').strip(), 'country': str(group.get('country') or '').strip(),
                 'codes': [item for item in group.get('codes') or [] if isinstance(item, dict) and item.get('code')]}
                for group in groups if isinstance(group, dict)]
    codes = record.get('codes')
    if not isinstance(codes, list):
        codes = [{'code': code, 'distribution': record.get('distribution', '')}
                 for code in re.split(r'[\s,;]+', record.get('code', '')) if code]
    mains = list(dict.fromkeys(item.strip() for item in re.split(r'[\n,;]+', record.get('main') or '') if item.strip()))
    return [{'main': ', '.join(mains), 'country': (record.get('country') or '').strip(), 'codes': codes}]


def contact_payers(application, record, lines=()):
    """Payers from a Contacts entry, one per Main payer group. When the log mentions a group's Main payer or
    one of its Py codes, only those groups are given (24XORO: the Mexico or the Ecuador one)."""
    groups = contact_groups(record)
    text = '\n'.join(lines)
    named = [group for group in groups
             if any(len(code) >= 4 and code in text
                    for code in [group['main']] + [item['code'].strip() for item in group['codes']] if code)]
    return [contact_payer(application, record, group) for group in (named or groups)]


def contact_payer(application, record, group=None):
    """A payer from a Contacts entry (or one of its Main payer groups), in the Payer list's fields, for logs the
    Payer list does not cover."""
    group = group or contact_groups(record)[0]
    codes = group['codes']
    distributions = list(dict.fromkeys(item.get('distribution', '') for item in codes if item.get('distribution')))
    return {'title': (record.get('payer') or '').strip() or application,
            'name': (record.get('payer') or '').strip(), 'main_payer': group['main'],
            'py_code': ', '.join(item['code'] for item in codes),
            'destin_country': group['country'], 'interface_name': application,
            'partner_distribution': ', '.join(distributions),
            'phone': (record.get('phone') or '').strip(), 'email': (record.get('email') or '').strip(),
            'reason': f'Contacts for {application}'}


def search_all_logs(store, query, start='', end='', mode='text'):
    query = str(query or '').strip()
    mode = mode or 'text'
    # Order and agent numbers can be short (a 1-digit agent is valid); text needs 3 characters.
    if not query or len(query) > 120 or (mode == 'text' and len(query) < 3):
        raise ValueError('Type 3 to 120 characters to search.')
    first, last = date_range(start, end)
    pattern, pattern_source, order = query_pattern(query, mode)
    began = time.monotonic()
    warnings = []
    sources = collect_sources(store)
    listed, late = run_parallel([(index, lambda s=source: list_files(s, first, last)) for index, source in enumerate(sources)], LIST_SECONDS)
    for index in late:
        warnings.append(f'{sources[index]["name"]}: the drive did not respond, so it was skipped.')
    files = []
    for index, (status, value) in sorted(listed.items()):
        if status == 'error':
            warnings.append(f'{sources[index]["name"]}: {value}')
            continue
        chosen, cut = value
        if cut:
            warnings.append(f'{sources[index]["name"]}: only the newest {MAX_FILES_PER_SOURCE} files were searched.')
        files.extend((sources[index], mtime, path, size) for mtime, path, size in chosen)
    # The same file can belong to more than one source (e.g. a library entry pointing at a payer folder).
    unique, seen_paths = [], set()
    for item in files:
        key = str(item[2]).casefold()
        if key not in seen_paths:
            seen_paths.add(key)
            unique.append(item)
    files = unique
    found, late = run_parallel([(index, lambda p=path, z=size: search_file(p, pattern, z)) for index, (_, _, path, size) in enumerate(files)],
                               max(5, SEARCH_SECONDS - (time.monotonic() - began)))
    if late:
        warnings.append(f'{len(late)} file(s) took too long to read and were skipped: ' + ', '.join(files[i][2].name for i in late[:5]))
    from web_service import read_json
    matcher = PayerMatcher(PayerDirectory(store.root).load()['payers'])
    contacts = read_json(store.root / 'web_data' / 'contacts.json', {})
    results = []
    for index, (status, value) in sorted(found.items()):
        source, mtime, path, size = files[index]
        if status == 'error':
            warnings.append(f'{path.name}: {value}')
            continue
        blocks, truncated, tail_only = value
        if truncated:
            warnings.append(f'{path.name}: more than {MAX_HITS_PER_FILE} matches; only the first {MAX_HITS_PER_FILE} are shown.')
        if tail_only:
            warnings.append(f'{path.name}: only the last {MAX_FILE_BYTES // (1024 * 1024)} MB were searched.')
        for block in blocks:
            lines = [logs.redact(line) if source['redact'] else line for line in block['lines']]
            hit_lines = [block['lines'][i] for i in block['hits']]
            application = source['application'] if source['kind'] == 'payer' else ''
            payers = matcher.match(application, block['lines'])
            app_contacts = next((value for name, value in contacts.items() if norm(name) == norm(source['application'])), [])
            # Not in the Payer list: the payer saved for this log in Contacts, or, for a payer's own log
            # (an interface or a web service), the log itself.
            if not payers and (source['kind'] == 'payer' or source.get('category') == 'webservices'):
                payers = [payer for record in app_contacts for payer in contact_payers(source['application'], record, block['lines'])] or [
                    {'title': source['application'], 'interface_name': source['application'],
                     'reason': "This is the payer's own log; add its details in Contacts"}]
            results.append({
                'id': hashlib.sha256(f'{path}:{block["start_line"]}'.encode()).hexdigest()[:16],
                'source': source['name'], 'kind': source['kind'], 'label': source['label'],
                'file': str(path), 'filename': path.name, 'modified': datetime.fromtimestamp(mtime).isoformat(timespec='seconds'),
                'start_line': block['start_line'], 'lines': lines, 'hits': block['hits'],
                'time': next((t for line in hit_lines if (t := entry_time(line))), ''),
                'payers': payers, 'contacts': app_contacts})
    results.sort(key=lambda item: (item['time'] or item['modified'], item['modified'], item['start_line']), reverse=True)
    total = len(results)
    summary = {}
    for item in results:
        for payer in item['payers']:
            key = norm(payer.get('py_code')) or norm(payer.get('main_payer')) or norm(payer.get('title'))
            entry = summary.setdefault(key, {**{k: v for k, v in payer.items() if k != 'reason'}, 'matches': 0, 'reasons': []})
            entry['matches'] += 1
            if payer['reason'] not in entry['reasons']:
                entry['reasons'].append(payer['reason'])
    # pattern lets the page highlight every written form of an order number, not just what was typed.
    return {'query': query, 'mode': mode, 'pattern': pattern_source, 'order': order, 'start': first.isoformat(), 'end': last.isoformat(),
            'files_searched': len(found), 'sources': len(sources), 'total': total,
            'results': results[:MAX_RESULTS], 'truncated': total > MAX_RESULTS,
            'payers': sorted(summary.values(), key=lambda item: -item['matches']),
            'warnings': warnings[:20]}
