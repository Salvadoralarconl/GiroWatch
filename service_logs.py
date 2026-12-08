"""Read-only parsing, redaction and incremental reading for service logs.

Separate from the payer run/order pipeline: service logs are split into
timestamped entries (with stack traces and wrapped lines kept together), not
into runs and orders. Nothing here writes to or renames a source log.
"""
from datetime import datetime
import base64
import errno
import hashlib
import os
import re
import sys
import time

ANCHOR = 256
MAX_LINE_BYTES = 16 * 1024
MAX_EVENT_LINES = 200
MAX_EVENT_CHARS = 32 * 1024
LOCK_RETRY_DELAYS = (0.2, 0.5, 1.0)
LEVELS = r'(TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL|SEVERE)'

# Parser presets describe where an entry starts. Continuation lines (stack
# traces, wrapped quoted messages) attach to the entry before them.
PRESETS = {
    'log4j': {'label': 'Date, time and level (log4j)',
              'start': re.compile(r'^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[,.]\d{1,3})?)\s+' + LEVELS + r'\b')},
    'dotted': {'label': 'yyyy.MM.dd  HH:mm:ss',
               'start': re.compile(r'^(\d{4}\.\d{2}\.\d{2}\s+\d{2}:\d{2}:\d{2})\s')},
    'us_time': {'label': 'MM/dd/yyyy h:mm:ss AM',
                'start': re.compile(r'^(\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}:\d{2}\s*[AP]M)(?:\s+' + LEVELS + r'\b)?', re.I)},
    'errstop': {'label': 'ErrStop - MM/dd/yyyy (every entry is an error)', 'level': 'ERROR',
                'start': re.compile(r'^ErrStop - (\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}:\d{2}\s*[AP]M)', re.I)},
    # Error-only logs such as OdMgrSrv_ERRORS.LOG: "6/24/2026 16:58:09,SOURCE: message".
    'us_24h_errors': {'label': 'M/d/yyyy HH:mm:ss, (every entry is an error)', 'level': 'ERROR',
                      'start': re.compile(r'^(\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}:\d{2})\s*,')},
    'quoted': {'label': '"MM/dd/yyyy  HH:mm:ss message"',
               'start': re.compile(r'^"(\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}:\d{2})')},
    'plain': {'label': 'Plain lines (one entry per line)', 'start': None},
}
TIME_FORMATS = ('%Y-%m-%d %H:%M:%S,%f', '%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S',
                '%Y.%m.%d %H:%M:%S', '%m/%d/%Y %I:%M:%S %p', '%m/%d/%Y %H:%M:%S')
SEPARATOR = re.compile(r'^\s*(?:[_\-=*]{5,})?\s*$')
THREAD = re.compile(r'^\[[^\]]*\]\s*')

# Redaction runs on the backend before text is saved or returned. Patterns
# replace only the value, so the surrounding message stays readable.
REDACTIONS = [
    (re.compile(r'(?i)\b(authorization|proxy-authorization)(\s*[:=]\s*)(bearer|basic|digest|negotiate)?\s*[^\s,;"]+'), r'\1\2[REDACTED]'),
    (re.compile(r'(?i)("?(?:password|passwd|pwd|pass|secret|client_secret|api[_-]?key|apikey|access[_-]?key|private[_-]?key|token|access_token|refresh_token|id_token|auth_token|session(?:_?id)?|jsessionid|sid|cookie|set-cookie|otp|pin|cvv|challenge|signature|clientDataJSON|authenticatorData|userHandle|credential)"?\s*[:=]\s*)("[^"]*"|\'[^\']*\'|[^\s,;&}\]]+)'), r'\1[REDACTED]'),
    (re.compile(r'(?i)\b(token|session|key)(\s*:\s*)([A-Za-z0-9._\-+/=]{8,})'), r'\1\2[REDACTED]'),
    (re.compile(r'(?i)(ByteArray\()[0-9a-f]+(\))'), r'\1[REDACTED]\2'),
    (re.compile(r'(?i)("?(?:phone(?:_number)?|mobile|cell(?:phone)?)"?\s*[:=]?\s*"?)\+?\d[\d\- ]{6,}\d'), r'\1[REDACTED]'),
    (re.compile(r'\beyJ[A-Za-z0-9_\-]{10,}(?:\.[A-Za-z0-9_\-]+)*'), '[REDACTED]'),
    (re.compile(r'(?<![A-Za-z0-9_\-])(?=[A-Za-z0-9_\-+/]*\d)(?=[A-Za-z0-9_\-+/]*[A-Za-z])[A-Za-z0-9_\-+/]{32,}={0,2}(?![A-Za-z0-9_\-])'), '[REDACTED]'),
]
# Signatures group repeated messages: identifiers vary, error codes do not.
SIGNATURE_MASKS = [
    (re.compile(r'\[REDACTED\]'), '*'),
    (re.compile(r'\{[^{}]*"(?:server|IP|agent_code|username)[^{}]*\}'), '{…}'),
    (re.compile(r'(?i)\b(user(?:name)?|agcode|agent(?:_code)?|by|logged in user)([\s:=]+)[^\s,;"]+'), r'\1\2*'),
    (re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b'), '<ip>'),
    (re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+'), '<email>'),
    (re.compile(r'\b\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\b'), '<date>'),
    (re.compile(r'\b\d{1,2}:\d{2}(?::\d{2})?(?:[,.]\d+)?\s*(?:[AP]M)?\b', re.I), '<time>'),
    (re.compile(r'\b(?=[A-Za-z0-9_\-]*\d{5})[A-Za-z0-9_\-]+\b'), '#'),
    (re.compile(r'\b\d+\.\d+\b'), '<n>'),
    (re.compile(r'\s+'), ' '),
]


def redact(text):
    for pattern, replacement in REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def signature(message):
    text = redact(message)
    for pattern, replacement in SIGNATURE_MASKS:
        text = pattern.sub(replacement, text)
    return text.strip()[:400]


def parse_time(text):
    cleaned = re.sub(r'\s+', ' ', text.strip())
    for pattern in TIME_FORMATS:
        try:
            return datetime.strptime(cleaned, pattern).isoformat(timespec='seconds')
        except ValueError:
            continue
    return None


def decode_line(raw):
    raw = raw.rstrip(b'\r')
    if raw.startswith(b'\xef\xbb\xbf'):
        raw = raw[3:]
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('cp1252', errors='replace')


def entry_start(line, preset):
    """Return (time, level) when this line starts an entry, otherwise None."""
    spec = PRESETS[preset]
    if spec['start'] is None:
        return (None, None) if line.strip() else None
    match = spec['start'].match(line)
    if not match:
        return None
    level = spec.get('level') or (match.group(2).upper() if match.lastindex and match.lastindex >= 2 and match.group(2) else None)
    return parse_time(match.group(1)), {'WARNING': 'WARN', 'SEVERE': 'ERROR'}.get(level, level)


def entry_message(line, preset):
    """The first line without its timestamp, level or thread prefix."""
    spec = PRESETS[preset]
    match = spec['start'].match(line) if spec['start'] else None
    message = line[match.end():] if match else line
    message = message.strip().lstrip('-> ').strip()
    if preset == 'log4j':
        message = THREAD.sub('', message, count=1)
    return message.strip('"').strip() or line.strip()


def new_event(offset, line, start):
    return {'start': offset, 'end': offset, 'time': start[0], 'level': start[1], 'lines': [line],
            'chars': len(line), 'truncated': False}


def add_line(event, line):
    if len(event['lines']) >= MAX_EVENT_LINES or event['chars'] + len(line) > MAX_EVENT_CHARS:
        event['truncated'] = True
        return
    event['lines'].append(line)
    event['chars'] += len(line)


def new_cursor(path, stat, start, *, reason):
    """A per-file cursor. `start` > 0 means earlier content was not scanned."""
    return {'path': path, 'identity': file_key(stat), 'offset': start, 'size': stat.st_size,
            'mtime': stat.st_mtime_ns, 'anchor': None, 'buffer': '', 'skip_line': False,
            'align': start > 0, 'pending': None, 'coverage_start': start, 'coverage_time': None,
            'coverage_reason': reason, 'last_growth': time.time()}


def file_key(stat):
    """Identity that survives renames on NTFS/SMB; zero ids fall back to creation time."""
    if getattr(stat, 'st_ino', 0):
        return f'{stat.st_dev}:{stat.st_ino}'
    return f'ctime:{getattr(stat, "st_ctime_ns", 0)}'


def consume(cursor, data, preset, *, final=False):
    """Advance a cursor over newly read bytes and return completed entries.

    Partial lines (including split UTF-8 sequences) stay in the cursor until
    their newline arrives; an entry stays pending until the next one starts,
    so a stack trace split across scans is still assessed as one entry.
    """
    carried = base64.b64decode(cursor['buffer'])
    position = cursor['offset'] - len(carried)
    cursor['offset'] += len(data)
    data = carried + data
    events, index = [], 0
    pending = cursor['pending']
    if cursor['align']:
        # The first read of a bounded tail starts mid-line: skip to the next line.
        newline = data.find(b'\n')
        if newline < 0:
            cursor['buffer'] = ''
            return events
        index = newline + 1
        cursor['align'] = False
        if cursor.get('coverage_time') is None:
            cursor['coverage_start'] = position + index
    while True:
        newline = data.find(b'\n', index)
        if newline < 0:
            break
        raw, line_offset = data[index:newline], position + index
        index = newline + 1
        if cursor['skip_line']:
            cursor['skip_line'] = False
            continue
        pending = _accept(cursor, events, pending, decode_line(raw), line_offset, position + index, preset)
    rest = data[index:]
    if cursor['skip_line']:
        rest = b''
    elif len(rest) > MAX_LINE_BYTES:
        # Oversized line: keep its start as a marked line and drop the remainder.
        pending = _accept(cursor, events, pending, decode_line(rest[:MAX_LINE_BYTES]) + ' … [line truncated]',
                          position + index, position + len(data), preset)
        rest, cursor['skip_line'] = b'', True
    if final and rest:
        pending = _accept(cursor, events, pending, decode_line(rest), position + index, position + len(data), preset)
        rest = b''
    if final and pending:
        events.append(pending)
        pending = None
    cursor['buffer'] = base64.b64encode(rest).decode('ascii')
    cursor['pending'] = pending
    return events


def _accept(cursor, events, pending, line, offset, end, preset):
    if SEPARATOR.match(line):
        if pending:
            pending['end'] = end
        return pending
    start = entry_start(line, preset)
    # Entries are redacted as soon as they are read, so nothing kept, saved or
    # returned (including entries pending across scans) holds the raw secret.
    line = redact(line)
    if start is not None:
        if pending:
            events.append(pending)
        pending = new_event(offset, line, start)
        if cursor.get('coverage_time') is None and start[0]:
            cursor['coverage_time'] = start[0]
    elif pending:
        add_line(pending, line)
    else:
        # Continuation lines before the first entry in scanned coverage.
        pending = new_event(offset, line, (None, None))
    pending['end'] = end
    return pending


def persistable(cursor):
    """A copy safe to write to disk: unfinished raw bytes are re-read after a restart instead of saved."""
    saved = {key: value for key, value in cursor.items() if key != 'tail_bytes'}
    carried = len(base64.b64decode(cursor['buffer']))
    saved['offset'] = cursor['offset'] - carried
    saved['buffer'] = ''
    if carried:
        saved['tail'] = None  # The anchor no longer ends at the saved offset.
    if cursor['skip_line']:
        # Resume after the oversized line rather than mid-way through it.
        saved.update(skip_line=False, align=True)
    return saved


def flush_pending(cursor):
    """Release an entry whose file has gone quiet so it is assessed."""
    pending, cursor['pending'] = cursor['pending'], None
    return [pending] if pending else []


def event_text(event):
    return '\n'.join(event['lines']) + ('\n… [entry truncated]' if event['truncated'] else '')


# ---- Read-only file access -------------------------------------------------

class LockedError(OSError):
    pass


def _windows_open(path):
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel32.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    GENERIC_READ, SHARE_ALL, OPEN_EXISTING = 0x80000000, 0x1 | 0x2 | 0x4, 3
    handle = create(str(path), GENERIC_READ, SHARE_ALL, None, OPEN_EXISTING, 0x80, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        code = ctypes.get_last_error()
        if code in (32, 33):
            raise LockedError(errno.EACCES, 'The file is locked by another program', str(path))
        if code in (2, 3):
            raise FileNotFoundError(errno.ENOENT, 'File not found', str(path))
        raise OSError(errno.EIO, ctypes.FormatError(code).strip(), str(path))
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, 'O_BINARY', 0))
    except OSError:
        kernel32.CloseHandle(handle)
        raise
    return os.fdopen(fd, 'rb')


def open_shared(path):
    """Read-only handle that never blocks the writer from appending, renaming or deleting."""
    if sys.platform == 'win32':
        return _windows_open(path)
    return open(path, 'rb')


def read_range(path, start, length, *, opener=open_shared, sleep=time.sleep):
    """Read bytes with a short, bounded retry when a writer holds an exclusive lock."""
    for attempt, delay in enumerate((0,) + LOCK_RETRY_DELAYS):
        if delay:
            sleep(delay)
        try:
            with opener(path) as handle:
                handle.seek(start)
                return handle.read(length)
        except LockedError:
            if attempt == len(LOCK_RETRY_DELAYS):
                raise
        except PermissionError as error:
            if getattr(error, 'winerror', None) not in (32, 33) or attempt == len(LOCK_RETRY_DELAYS):
                raise LockedError(errno.EACCES, 'The file is locked by another program', str(path)) from error
    raise LockedError(errno.EACCES, 'The file is locked by another program', str(path))


def anchor_of(path, offset, *, opener=open_shared):
    if offset <= 0:
        return ''
    data = read_range(path, max(0, offset - ANCHOR), min(ANCHOR, offset), opener=opener)
    return hashlib.sha256(data).hexdigest()
