"""Payer directory: one row per payer, pasted from Excel, used by Search.

Stored in web_data/payers.json (business data, never committed). Rows are
matched to a log by the payer app's interface name, and to individual lines by
the payer's Py Code or Main Payer name appearing in them.
"""
import csv
from datetime import datetime, timezone
import io
import re
import threading

FIELDS = {
    'main_payer': 'Main Payer', 'py_code': 'Py Code', 'destin_country': 'Destin Country',
    'currency': 'Currency', 'delivery': 'Delivery', 'name': 'Name',
    'order_distribution': 'Order Distribution', 'interface_name': 'Interface Name',
    'interface_type': 'Interface Type', 'partner_name': 'Partner Name',
    'partner_distribution': 'Partner Distribution', 'phone': 'Phone Number', 'email': 'Email',
}
# Spreadsheet headings, compared without spaces, punctuation or case.
ALIASES = {
    'mainpayer': 'main_payer', 'payer': 'main_payer', 'payername': 'main_payer',
    'pycode': 'py_code', 'payercode': 'py_code', 'code': 'py_code',
    'destincountry': 'destin_country', 'destinationcountry': 'destin_country', 'country': 'destin_country',
    'currency': 'currency', 'delivery': 'delivery', 'deliverytype': 'delivery', 'name': 'name',
    'orderdistribution': 'order_distribution', 'interfacename': 'interface_name', 'interface': 'interface_name',
    'interfacetype': 'interface_type', 'partnername': 'partner_name', 'partner': 'partner_name',
    'partnerdistribution': 'partner_distribution',
    'phone': 'phone', 'phonenumber': 'phone', 'phonenumbers': 'phone', 'email': 'email', 'emails': 'email',
}
MAX_ROWS = 5000
MAX_CELL = 1000
_lock = threading.Lock()


def norm(text):
    return re.sub(r'[^a-z0-9]', '', str(text or '').casefold())


def row_key(row):
    return norm(row.get('py_code')) or norm(row.get('main_payer'))


def parse_pasted(text):
    """Parse cells copied from Excel (tab separated, first row = headings)."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('Paste the payer rows from Excel, including the heading row.')
    if len(text) > 5 * 1024 * 1024:
        raise ValueError('Paste up to 5 MB at a time.')
    table = [row for row in csv.reader(io.StringIO(text.strip('\r\n')), delimiter='\t') if any(cell.strip() for cell in row)]
    header, *body = table
    columns = {}
    for index, heading in enumerate(header):
        field = ALIASES.get(norm(heading))
        if field and field not in columns.values():
            columns[index] = field
    if 'main_payer' not in columns.values() and 'py_code' not in columns.values():
        raise ValueError('The first row must hold the headings, including Main Payer or Py Code.')
    if len(body) > MAX_ROWS:
        raise ValueError(f'Paste up to {MAX_ROWS} payers at a time.')
    rows = []
    for cells in body:
        row = {field: cells[index].strip()[:MAX_CELL] if index < len(cells) else '' for index, field in columns.items()}
        if row_key(row):
            rows.append(row)
    if not rows:
        raise ValueError('No payer rows found under the headings.')
    return rows, sorted(set(columns.values()), key=list(FIELDS).index)


class PayerDirectory:
    def __init__(self, root):
        self.path = root / 'web_data' / 'payers.json'

    def load(self):
        from web_service import read_json
        return read_json(self.path, {'payers': [], 'updated_at': None})

    def handle(self, payload=None):
        from web_service import write_json
        if payload is None:
            return {**self.load(), 'fields': FIELDS}
        action = payload.get('action')
        with _lock:
            data = self.load()
            if action == 'import':
                rows, columns = parse_pasted(payload.get('text'))
                if payload.get('mode') == 'replace':
                    payers, added, updated = [], len(rows), 0
                    for row in rows:
                        payers.append({field: row.get(field, '') for field in FIELDS})
                else:
                    payers, added, updated = data['payers'], 0, 0
                    index = {row_key(item): item for item in payers}
                    for row in rows:
                        existing = index.get(row_key(row))
                        if existing is None:
                            existing = {field: '' for field in FIELDS}
                            payers.append(existing)
                            index[row_key(row)] = existing
                            added += 1
                        else:
                            updated += 1
                        existing.update({field: value for field, value in row.items() if value})
                message = f'{added} added, {updated} updated from columns: ' + ', '.join(FIELDS[c] for c in columns)
            elif action == 'clear':
                payers, message = [], 'Payer list cleared.'
            else:
                raise ValueError('Choose import or clear.')
            payers.sort(key=lambda item: (item['main_payer'].casefold(), item['py_code'].casefold()))
            data = {'payers': payers, 'updated_at': datetime.now(timezone.utc).isoformat()}
            write_json(self.path, data)
        return {**data, 'fields': FIELDS, 'message': message}


def interface_matches(application, interface):
    """'UNITELLER' matches 'Uniteller' or 'UNITELLER Interface'; very short names never match loosely."""
    a, b = norm(application), norm(interface)
    if not a or not b:
        return False
    return a == b or (min(len(a), len(b)) >= 4 and (a in b or b in a))


class PayerMatcher:
    """Find which payer(s) a log block belongs to."""

    def __init__(self, payers):
        self.payers = payers
        self.patterns = []
        for payer in payers:
            terms = []
            code = payer.get('py_code', '').strip()
            if len(norm(code)) >= 3:
                terms.append(('Py Code', code, re.compile(r'(?<![A-Za-z0-9])' + re.escape(code) + r'(?![A-Za-z0-9])', re.I)))
            name = payer.get('main_payer', '').strip()
            if len(norm(name)) >= 5:
                terms.append(('payer name', name, re.compile(r'(?<![A-Za-z0-9])' + re.escape(name) + r'(?![A-Za-z0-9])', re.I)))
            self.patterns.append(terms)

    def for_application(self, application):
        return [payer for payer in self.payers if interface_matches(application, payer.get('interface_name'))]

    def match(self, application, lines):
        """Payers named in the lines win; otherwise every payer of the log's interface."""
        found = []
        text = '\n'.join(lines)
        for payer, terms in zip(self.payers, self.patterns):
            for label, value, pattern in terms:
                if pattern.search(text):
                    found.append({**payer, 'reason': f'{label} {value} appears in the log'})
                    break
        if found:
            return found
        if application:
            return [{**payer, 'reason': f'{application} log ({payer.get("interface_name")})'}
                    for payer in self.for_application(application)]
        return []
