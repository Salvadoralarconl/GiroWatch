"""Search every log and link each match to its payer."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest

from payers import PayerDirectory, PayerMatcher, parse_pasted
from web_service import WatchStore

# The heading row as copied from the payer spreadsheet, blank columns included.
HEADINGS = 'Main Payer\tPy Code\tDestin Country\tCurrency\tDelivery\t\t\tName\tOrder Distribution\tInterface Name\t\t\t\tInterface Type\tPartner Name\tPartner Distribution'


def row(*cells):
    """Cells in HEADINGS order; blank columns stay blank."""
    main, code, country, currency, delivery, name, distribution, interface, kind, partner, partner_distribution = cells
    return '\t'.join([main, code, country, currency, delivery, '', '', name, distribution, interface, '', '', '', kind,
                      partner, partner_distribution])


class PayerListTests(unittest.TestCase):
    def test_excel_paste_maps_headings_and_skips_blank_columns(self):
        text = '\n'.join([HEADINGS, row('BANCO UNO', '12203', 'Guatemala', 'GTQ', 'Deposit', 'Banco Uno SA', 'Auto', 'UNITELLER', 'REST', 'Uniteller', 'Direct'), ''])
        rows, columns = parse_pasted(text)
        self.assertEqual(rows[0]['main_payer'], 'BANCO UNO')
        self.assertEqual(rows[0]['interface_type'], 'REST')
        self.assertEqual(rows[0]['partner_distribution'], 'Direct')
        self.assertNotIn('phone', columns)

    def test_contacts_table_headings_are_understood_too(self):
        rows, _ = parse_pasted('COUNTRY\tCODE\tPAYER\tPHONE NUMBER\tEMAIL \nPeru\t8130\tCAM TRANSFERS\t+51 1 555\tops@cam.test\n')
        self.assertEqual(rows[0], {'destin_country': 'Peru', 'py_code': '8130', 'main_payer': 'CAM TRANSFERS',
                                   'phone': '+51 1 555', 'email': 'ops@cam.test'})

    def test_headings_are_required(self):
        with self.assertRaises(ValueError):
            parse_pasted('BANCO UNO\t12203\n')

    def test_import_merges_by_py_code_and_replace_starts_over(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = PayerDirectory(Path(temp))
            directory.handle({'action': 'import', 'text': HEADINGS + '\n' + row('BANCO UNO', '12203', 'Guatemala', 'GTQ', '', '', '', 'UNITELLER', '', '', '')})
            result = directory.handle({'action': 'import', 'text': 'Py Code\tEmail\n12203\tpay@bancouno.test\n'})
            self.assertEqual(len(result['payers']), 1)
            self.assertEqual((result['payers'][0]['destin_country'], result['payers'][0]['email']), ('Guatemala', 'pay@bancouno.test'))
            result = directory.handle({'action': 'import', 'mode': 'replace', 'text': 'Main Payer\tPy Code\nOTHER\t999\n'})
            self.assertEqual([p['main_payer'] for p in result['payers']], ['OTHER'])
            self.assertEqual(directory.handle({'action': 'clear'})['payers'], [])

    def test_matcher_prefers_codes_named_in_the_lines(self):
        payers = [{'main_payer': 'BANCO UNO', 'py_code': '12203', 'interface_name': 'UNITELLER'},
                  {'main_payer': 'BANCO DOS', 'py_code': '12204', 'interface_name': 'Uniteller'},
                  {'main_payer': 'CAM TRANSFERS', 'py_code': '8130', 'interface_name': 'CAM'}]
        matcher = PayerMatcher(payers)
        self.assertEqual([p['py_code'] for p in matcher.match('UNITELLER', ['order sent'])], ['12203', '12204'])
        self.assertEqual([p['py_code'] for p in matcher.match('UNITELLER', ['payer 12204 accepted'])], ['12204'])
        self.assertEqual([p['py_code'] for p in matcher.match('', ['payer 122030 accepted'])], [])
        self.assertEqual(matcher.match('Cam', ['x'])[0]['main_payer'], 'CAM TRANSFERS')


class OrderNumberQueryTests(unittest.TestCase):
    """2000 + agent code (7) + order number (6) + C00; logs also write it without 2000 or with a hyphen."""
    WRITTEN = ['Working on order #: 20000505003011195C00', 'order: 0505003011195C00 | payer: 0010700',
               'getOrderInfoByOrderNumberExt4 20000505003-011195C00', 'Reference Number: 20000505003011195C00 ']

    def test_every_way_of_typing_an_order_finds_every_written_form(self):
        from log_search import query_pattern
        for typed in ('20000505003011195C00', '0505003011195C00', '505003 011195', '505003-011195', '505003/11195', '20000505003011195c00'):
            pattern, source, order = query_pattern(typed, 'order')
            self.assertEqual((order['agent'], order['number']), ('505003', '011195'), typed)
            self.assertTrue(all(pattern.search(line) for line in self.WRITTEN), typed)
            # A different order, or the same digits inside a longer number, is not a match.
            for other in ('20000505003011196C00', '20000505003011195C001', 'X0505003011195C00', '120000505003011195C00'):
                self.assertIsNone(pattern.search(other), (typed, other))

    def test_a_typed_version_finds_only_that_version(self):
        from log_search import query_pattern
        exact = query_pattern('20000722400021060C01', 'order')[0]
        self.assertTrue(exact.search('order 20000722400021060C01 sent') and exact.search('payment to order: 0722400021060C01'))
        self.assertIsNone(exact.search('order 20000722400021060C00 sent'))
        every = query_pattern('722400 021060', 'order')[0]
        self.assertTrue(every.search('20000722400021060C00') and every.search('20000722400021060C01'))

    def test_order_number_and_agent_number_modes(self):
        from log_search import query_pattern
        number, _, parts = query_pattern('11195', 'number')
        self.assertEqual(parts, {'number': '011195'})
        self.assertTrue(number.search('20000505003011195C00') and number.search('order: 0999999011195C01'))
        self.assertIsNone(number.search('20000505003011196C00'))
        agent, _, parts = query_pattern('505003', 'agent')
        self.assertEqual(parts, {'agent': '505003'})
        self.assertTrue(agent.search('20000505003011195C00') and agent.search('20000505003-000001C02'))
        self.assertIsNone(agent.search('20000505004011195C00'))
        for mode, typed in (('number', '1234567'), ('agent', '12345678'), ('agent', 'abc'), ('order', 'ORDER PENDING')):
            with self.assertRaises(ValueError):
                query_pattern(typed, mode)

    def test_text_mode_is_plain_text(self):
        from log_search import query_pattern
        for typed in ('12/08', 'ORDER PENDING', '8130', '2026-12-09', '20000505003011195C00'):
            self.assertIsNone(query_pattern(typed, 'text')[2], typed)


class SearchAllLogsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.today = datetime.now()
        payer_logs = self.root / 'PYINT' / 'UNITELLER' / 'APPLOG' / 'MONDAY'
        payer_logs.mkdir(parents=True)
        lines = [f'line {n}' for n in range(30)]
        lines[15] = '10/16/2026 09:00:00 AM Working on order #: ABC123 payer 12204'
        (payer_logs / self.today.strftime('%Y%m%d.log')).write_text('\n'.join(lines) + '\n', encoding='utf-8')
        old = payer_logs / (self.today - timedelta(days=10)).strftime('%Y%m%d.log')
        old.write_text('ABC123 last week\n', encoding='utf-8')
        services = self.root / 'ERRORLOG'
        services.mkdir()
        (services / 'IncomingJobDistProcess.log').write_text('2026.10.16 09:00:01 job for ABC123 password=hunter2\nABC1234 is another order\n', encoding='utf-8')
        library = self.root / 'ERRORLOG' / 'Epayer'
        library.mkdir()
        (library / 'epayer.txt').write_text('nothing here\n', encoding='utf-8')
        (self.root / 'folder_profiles.json').write_text(json.dumps({'UNITELLER': {'path': str(payer_logs.parent), 'recursive': True, 'extension': '.log'}}))
        (self.root / 'service_profiles.json').write_text(json.dumps({'services': [{
            'id': 'svc-1', 'name': 'IncomingJobDistProcess', 'root': str(services), 'recursive': False,
            'files': [{'folder': '', 'selection': 'fixed', 'name': 'IncomingJobDistProcess.log'}],
            'include': ['*.log'], 'exclude': ['*old*'], 'category': 'operations', 'rules': []}]}))
        (self.root / 'log_library.json').write_text(json.dumps({'categories': [{'id': 'c', 'name': 'Payers', 'color': '#2f7de1'}],
                                                               'logs': [{'id': 'l', 'name': 'Epayer', 'path': str(library), 'category': 'c'}]}))
        (self.root / 'web_data').mkdir()
        (self.root / 'web_data' / 'contacts.json').write_text(json.dumps({'Uniteller': [{'payer': 'Support', 'phone': '555'}]}))
        self.store = WatchStore(self.root)
        self.store.payers({'action': 'import', 'text': HEADINGS + '\n' + '\n'.join([
            row('BANCO UNO', '12203', 'Guatemala', 'GTQ', 'Deposit', '', '', 'UNITELLER', 'REST', '', ''),
            row('BANCO DOS', '12204', 'Honduras', 'HNL', 'Cash', '', '', 'UNITELLER', 'REST', '', '')])})

    def tearDown(self):
        self.temp.cleanup()

    def test_payer_comes_from_contacts_then_the_payers_own_log(self):
        self.store.payers({'action': 'clear'})
        contacts = self.root / 'web_data' / 'contacts.json'
        contacts.write_text(json.dumps({'Uniteller': [{'payer': 'BANCO UNO', 'main': '0012200', 'country': 'Guatemala',
                                                       'codes': [{'code': '12203', 'distribution': 'Web Service'}]}]}))
        by_source = {item['source']: item for item in self.store.search('abc123')['results']}
        payer = by_source['UNITELLER']['payers'][0]
        self.assertEqual((payer['title'], payer['main_payer'], payer['py_code'], payer['partner_distribution']),
                         ('BANCO UNO', '0012200', '12203', 'Web Service'))
        self.assertEqual(by_source['IncomingJobDistProcess']['payers'], [])  # Operations logs are not a payer's
        contacts.write_text('{}')
        payer = {item['source']: item for item in self.store.search('abc123')['results']}['UNITELLER']['payers'][0]
        self.assertEqual(payer['title'], 'UNITELLER')

    def test_main_payer_groups_pick_the_group_named_in_the_log(self):
        from log_search import contact_groups, contact_payers
        record = {'payer': '24XORO', 'groups': [
            {'main': '0014600', 'country': 'Mexico', 'codes': [{'code': '0014601', 'distribution': 'Web Service/Interface'}]},
            {'main': '0014800', 'country': 'Ecuador', 'codes': [{'code': '0014803', 'distribution': 'Web Service/Interface'}]}]}
        payers = contact_payers('24XORO', record, ['Order 20000505003011195C00 paid at 0014803'])
        self.assertEqual([(p['main_payer'], p['destin_country'], p['py_code']) for p in payers], [('0014800', 'Ecuador', '0014803')])
        # Nothing in the log names a group: both are given.
        self.assertEqual([p['destin_country'] for p in contact_payers('24XORO', record, ['no codes here'])], ['Mexico', 'Ecuador'])
        # A contact saved before groups is one group.
        old = {'payer': 'BANCO UNO', 'main': '0012200', 'country': 'Guatemala', 'code': '12203 12204'}
        self.assertEqual(contact_groups(old), [{'main': '0012200', 'country': 'Guatemala',
                                                'codes': [{'code': '12203', 'distribution': ''}, {'code': '12204', 'distribution': ''}]}])

    def test_full_log_view_opens_only_searched_files_and_keeps_line_numbers(self):
        import log_search
        result = self.store.search('abc123')
        payer = next(item for item in result['results'] if item['source'] == 'UNITELLER')
        whole = self.store.search_log(payer['file'])
        self.assertEqual((whole['first_line'], len(whole['lines']), whole['truncated_before']), (1, 30, False))
        # The result's line number points at the same line in the whole file.
        self.assertEqual(whole['lines'][payer['start_line'] + payer['hits'][0] - whole['first_line']], payer['lines'][payer['hits'][0]])
        service = next(item for item in result['results'] if item['source'] == 'IncomingJobDistProcess')
        self.assertNotIn('hunter2', '\n'.join(self.store.search_log(service['file'])['lines']))  # masked like search
        for outside in (self.root / 'folder_profiles.json', self.root / 'ERRORLOG' / 'IncomingJobDistProcess_old.log', self.root / 'nope.log', 'relative.log'):
            if isinstance(outside, Path) and outside.suffix == '.log' and 'old' in outside.name:
                outside.write_text('secret\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                self.store.search_log(str(outside))
        # A large file shows its newest part with line numbers that still match.
        original = log_search.FULL_VIEW_BYTES
        try:
            log_search.FULL_VIEW_BYTES = 40
            cut = self.store.search_log(payer['file'])
            self.assertTrue(cut['truncated_before'])
            self.assertEqual(cut['lines'][-1], 'line 29')
            self.assertEqual(cut['first_line'] + len(cut['lines']) - 1, 30)
        finally:
            log_search.FULL_VIEW_BYTES = original

    def test_finds_matches_in_every_kind_of_log_and_links_the_payer(self):
        result = self.store.search('abc123')
        self.assertEqual(result['total'], 2)
        by_source = {item['source']: item for item in result['results']}
        payer = by_source['UNITELLER']
        self.assertEqual([p['main_payer'] for p in payer['payers']], ['BANCO DOS'])
        self.assertIn('Py Code 12204', payer['payers'][0]['reason'])
        self.assertEqual(payer['start_line'], 4)  # 12 lines of context before line 16
        self.assertEqual(payer['lines'][payer['hits'][0]], '10/16/2026 09:00:00 AM Working on order #: ABC123 payer 12204')
        self.assertEqual(payer['contacts'], [{'payer': 'Support', 'phone': '555'}])
        self.assertEqual(payer['time'], '2026-10-16T09:00:00')
        service = by_source['IncomingJobDistProcess']
        self.assertEqual(service['label'], 'Operations')
        self.assertEqual(len(service['hits']), 1)  # ABC1234 is a different order
        self.assertNotIn('hunter2', '\n'.join(service['lines']))
        self.assertEqual(service['payers'], [])
        self.assertEqual([p['main_payer'] for p in result['payers']], ['BANCO DOS'])

    def test_date_range_selects_dated_files(self):
        day = (self.today - timedelta(days=10)).date().isoformat()
        # Old files keep their old modified time only if we set it.
        old = next((self.root / 'PYINT').rglob((self.today - timedelta(days=10)).strftime('%Y%m%d.log')))
        stamp = (self.today - timedelta(days=10)).timestamp()
        os.utime(old, (stamp, stamp))
        result = self.store.search('ABC123', day, day)
        # Today's dated log is skipped; an undated log written since then may hold old entries, so it is read.
        self.assertEqual(sorted(item['filename'] for item in result['results']), [old.name, 'IncomingJobDistProcess.log'])
        with self.assertRaises(ValueError):
            self.store.search('ABC123', '2026-12-08', '2026-01-01')

    def test_short_queries_and_missing_folders(self):
        with self.assertRaises(ValueError):
            self.store.search('ab')
        (self.root / 'folder_profiles.json').write_text(json.dumps({'Gone': {'path': str(self.root / 'missing'), 'recursive': True}}))
        result = self.store.search('ABC123')
        self.assertTrue(any('Gone' in warning for warning in result['warnings']))


if __name__ == '__main__':
    unittest.main()
