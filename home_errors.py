"""Today's incidents for payer apps: every line of the latest run that matches an error rule.

Every payer log starts each run with a "BEGIN PROCESS" line, so a scan reads the
log backwards from the end to the last one and checks only that run. A Warning
or Critical match becomes an incident and stays Active until someone marks it
Resolved or a newer run replaces it.
"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import re
import threading
from error_review import review_lines
from folder_profiles import source_date

STAMP = re.compile(r'^\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2} [AP]M')
CONTEXT = 20
RUN_START = b'BEGIN PROCESS'
BLOCK = 64 * 1024


def complete_lines(data):
    """Hold the final unterminated line, including any split UTF-8 sequence."""
    end = data.rfind(b'\n') + 1
    return data[:end].decode('utf-8-sig', errors='replace').splitlines(), data[end:]


def latest_run_offset(file, size):
    """Byte offset of the line holding the last BEGIN PROCESS, reading backwards; 0 when there is none."""
    data, position = b'', size
    while position > 0:
        step = min(BLOCK, position)
        position -= step
        file.seek(position)
        data = file.read(step) + data
        found = data.rfind(RUN_START)
        if found >= 0:
            line = data.rfind(b'\n', 0, found)
            if line >= 0 or position == 0:
                return position + line + 1
    return 0


def build_incidents(application, filename, lines, findings, run_offset=0):
    """One row per Warning/Critical match, with the surrounding lines as context."""
    rows, timestamp = [], ''
    for index, (line, matched) in enumerate(zip(lines, findings)):
        stamp = STAMP.match(line)
        if stamp:
            timestamp = datetime.strptime(stamp.group(), '%m/%d/%Y %I:%M:%S %p').isoformat()
        for number, finding in enumerate(item for item in matched if item['alert']):
            # The run's byte offset keeps a Resolved status from carrying over to the same line number in a later run.
            key = f'{application}:{filename}:{index}:{number}' if not run_offset else f'{application}:{filename}@{run_offset}:{index}:{number}'
            rows.append({'id': hashlib.sha256(key.encode()).hexdigest()[:24],
                         'application': application, 'filename': filename, 'line_number': index + 1,
                         'time': timestamp, 'severity': 'Error' if finding['severity'] == 'Critical' else 'Warning',
                         'message': finding['message'], 'match': finding.get('match', ''),
                         'status': 'Active', 'line': line,
                         'context': lines[max(0, index - CONTEXT):index + CONTEXT + 1]})
    return rows


def merge_incidents(rows):
    """Merge the same application's same error within a bounded 60-second window."""
    groups, latest = [], {}
    for row in sorted(rows, key=lambda item: (item['time'], item['line_number'])):
        key = (row['application'].casefold(), row['filename'], row['severity'],
               row.get('match', '').casefold(), row['message'])
        stamp = datetime.fromisoformat(row['time']) if row['time'] else None
        group = latest.get(key)
        if not stamp or group is None or not group['first_time'] or (stamp - datetime.fromisoformat(group['first_time'])).total_seconds() > 60:
            group = deepcopy(row)
            group.update(first_time=row['time'], occurrences=[], occurrence_count=0)
            groups.append(group)
            latest[key] = group
        group['occurrences'].append(deepcopy(row))
        group['occurrence_count'] += 1
        group['time'] = row['time']
        group['line_number'] = row['line_number']
        group['status'] = 'Active' if any(item['status'] == 'Active' for item in group['occurrences']) else 'Resolved'
    for group in groups:
        contexts, seen = [], set()
        for occurrence in group['occurrences']:
            context = tuple(occurrence['context'])
            if context not in seen:
                if contexts:
                    contexts.append('\n--- Additional occurrence context ---\n')
                contexts.extend(context)
                seen.add(context)
        group['context'] = contexts
    return groups


class HomeErrors:
    def __init__(self, store):
        from web_service import read_json
        self.store = store
        self.path = store.root / 'web_data' / 'home_errors.json'
        self.data = read_json(self.path, {})
        # Saved by an older version: run labels and partial-line buffers are no longer used.
        for saved in self.data.values():
            saved.pop('labels', None)
            saved.pop('buffer', None)
            saved.pop('anchor', None)
        self.status_path = store.root / 'web_data' / 'incident_statuses.json'
        self.statuses = read_json(self.status_path, {})
        self.lock = threading.RLock()

    def set_status(self, payload):
        from web_service import write_json
        identifier, status = payload.get('id'), payload.get('status')
        if status not in ('Active', 'Resolved', 'Investigating'):
            raise ValueError('Choose Active, Resolved, or Investigating.')
        with self.lock:
            self.results(identifier)
            self.statuses[identifier] = {'status': status}
            write_json(self.status_path, self.statuses)
        return self.results(identifier)

    def update(self, application, path, filename, rules):
        from web_service import write_json
        today = datetime.now().astimezone().date()
        if source_date(filename) != today:
            return
        fingerprint = hashlib.sha256(json.dumps(rules, sort_keys=True).encode()).hexdigest()
        with self.lock:
            previous = self.data.get(application, {})
            stat = path.stat()
            if (previous.get('filename') == filename and previous.get('profile') == fingerprint
                    and previous.get('identity') == [stat.st_dev, stat.st_ino]
                    and previous.get('offset') == stat.st_size and previous.get('mtime') == stat.st_mtime_ns):
                return
            # Only the latest run is read; the source handle closes before any rule matching.
            with path.open('rb') as file:
                start = latest_run_offset(file, stat.st_size)
                file.seek(start)
                raw = file.read(stat.st_size - start)
            # A line still being written is left for the next scan.
            lines, _ = complete_lines(raw)
            per_line = [[] for _ in lines]
            for finding in review_lines(lines, rules)['findings']:
                per_line[finding['line_number'] - 1].append(finding)
            self.data[application] = {'lines': lines, 'findings': per_line, 'filename': filename, 'profile': fingerprint,
                                      'identity': [stat.st_dev, stat.st_ino], 'offset': stat.st_size,
                                      'mtime': stat.st_mtime_ns, 'run_offset': start}
            write_json(self.path, self.data)

    def results(self, identifier=''):
        from web_service import read_json, find_profile
        profiles = read_json(self.store.root / 'error_profiles.json', {})
        today = datetime.now().astimezone().date()
        active = {item['name'].casefold() for item in self.store.state()['applications']}
        with self.lock:
            rows = []
            for application, saved in self.data.items():
                if application.casefold() not in active or source_date(saved['filename']) != today:
                    continue
                rows.extend(build_incidents(application, saved['filename'], saved['lines'], saved['findings'],
                                            saved.get('run_offset', 0)))
        rows = merge_incidents(rows)
        for row in rows:
            rules = (find_profile(profiles, row['application']) or {}).get('rules', [])
            rule = next((rule for rule in rules if rule.get('match') == row.get('match')), None)
            row['notes'] = rule.get('notes', '') if rule else ''
            override = self.statuses.get(row['id'])
            if override:
                row['status'] = override['status']
        rows.sort(key=lambda item: (item['time'], item['line_number']), reverse=True)
        if identifier:
            match = next((row for row in rows if row['id'] == identifier), None)
            if match is None:
                raise ValueError('This error is no longer available in today’s logs.')
            return {'incident': match}
        return {'date': today.isoformat(), 'incidents': [{key: value for key, value in row.items() if key not in ('context', 'occurrences')} for row in rows]}
