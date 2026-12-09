"""Exercise the real local HTTP routes, rather than mocking the API."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer

from accounts import Accounts
from web_app import make_handler
from web_service import WatchStore


class WebHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = WatchStore(Path(self.temp.name))
        _, self.cookie = Accounts(self.store.root).action({'action':'create','name':'HTTP Tester','email':'http@example.test','password':'test-password-123'})
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.store))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def open(self, request):
        request = Request(request) if isinstance(request, str) else request
        request.add_header('Cookie', self.cookie)
        return urlopen(request)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def post(self, route, payload, **headers):
        request = Request(self.url + route, data=json.dumps(payload).encode(),
                          headers={'Content-Type': 'application/json', **headers})
        with self.open(request) as response:
            return json.load(response)

    def test_external_origin_cannot_change_the_payer_list(self):
        with self.assertRaises(HTTPError) as caught:
            self.post('/api/payers', {'action': 'import', 'text': 'Main Payer\nX\n'}, Origin='https://unrelated.example')
        self.assertEqual(caught.exception.code, 403)
        self.assertEqual(self.store.payers()['payers'], [])

    def test_payer_list_and_search_routes(self):
        root = Path(self.temp.name)
        logs = root / 'logs'
        logs.mkdir()
        from datetime import datetime
        (logs / datetime.now().strftime('%Y%m%d.log')).write_text('sending order ORD777 for 4410\n', encoding='utf-8')
        self.post('/api/configure', {'application': 'Browser Test', 'section': 'folders', 'action': 'save',
                                     'profile': {'path': str(logs), 'recursive': False}})
        saved = self.post('/api/payers', {'action': 'import', 'text': 'Main Payer\tPy Code\tInterface Name\nPAYER A\t4410\tBrowser Test\n'})
        self.assertEqual(saved['payers'][0]['py_code'], '4410')
        with self.open(self.url + '/api/payers') as response:
            self.assertEqual(len(json.load(response)['payers']), 1)
        with self.open(self.url + '/api/search?q=ord777') as response:
            found = json.load(response)
        self.assertEqual(found['total'], 1)
        self.assertEqual(found['results'][0]['payers'][0]['main_payer'], 'PAYER A')
        with self.assertRaises(HTTPError) as caught:
            self.open(self.url + '/api/search?q=ab')
        self.assertEqual(caught.exception.code, 400)

    def test_monitoring_status_and_manual_scan_request(self):
        with self.open(self.url + '/api/monitoring') as response:
            status = json.load(response)
        self.assertEqual(status['interval_seconds'], 60)
        self.assertTrue(all(app['color'] is None for app in status['applications']))
        request = Request(self.url + '/api/monitoring-scan', data=b'{}',
                          headers={'Content-Type': 'application/json'})
        with self.open(request) as response:
            self.assertTrue(json.load(response)['scheduled'])
        self.assertTrue(self.store.monitor.wake.is_set())

    def test_monitoring_settings_can_pause_and_resume(self):
        for action,mode in [('pause','paused'),('resume','changes'),('pause','paused')]:
            request=Request(self.url+'/api/monitoring-settings',data=json.dumps({'action':action}).encode(),headers={'Content-Type':'application/json'})
            with self.open(request) as response:
                result=json.load(response)
            self.assertEqual(result['automatic_mode'],mode)
            self.assertEqual(result['quiet_seconds'],1)
        with self.open(self.url+'/api/monitoring') as response:
            self.assertEqual(json.load(response)['automatic_mode'],'paused')

    def test_profile_files_cannot_be_downloaded_as_static_assets(self):
        with self.assertRaises(HTTPError) as caught:
            self.open(self.url + '/error_profiles.json')
        self.assertEqual(caught.exception.code, 404)
        with self.open(self.url + '/') as response:
            self.assertIn(b'GiroWatch', response.read())

    def test_original_design_icon_is_served_but_asset_traversal_is_rejected(self):
        with self.open(self.url + '/assets/logo.png') as response:
            self.assertEqual(response.headers['Content-Type'], 'image/png')
            self.assertTrue(response.read().startswith(b'\x89PNG'))
        with self.assertRaises(HTTPError) as caught:
            self.open(self.url + '/assets/../error_profiles.json')
        self.assertEqual(caught.exception.code, 404)

    def test_error_rules_are_returned_for_the_selected_profile_only(self):
        root = Path(self.temp.name)
        rules = [{'match': 'E100', 'severity': 'Warning', 'message': 'Review request'}, {'match': 'E200', 'severity': 'Ignore', 'case_sensitive': True, 'message': 'Expected'}]
        path = root / 'error_profiles.json'
        path.write_text(json.dumps({'Alpha': {'rules': rules}, 'Beta': {'rules': rules[:1]}}))
        original = path.read_bytes()
        with self.open(self.url + '/api/profile?section=errors&application=alpha') as response:
            self.assertEqual(json.load(response)['profile']['rules'], rules)
        with self.open(self.url + '/api/profile?section=errors&application=Missing') as response:
            self.assertEqual(json.load(response)['profile'], None)
        with self.assertRaises(HTTPError):
            self.open(self.url + '/api/profile?section=order&application=Alpha')
        self.assertEqual(path.read_bytes(), original)

if __name__ == '__main__':
    unittest.main()


class NoSignInTests(unittest.TestCase):
    """The desktop copy: no accounts, but still only its own page on this PC can change anything."""

    def setUp(self):
        from accounts import NoSignIn
        self.temp = tempfile.TemporaryDirectory()
        self.store = WatchStore(Path(self.temp.name))
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.store, NoSignIn(self.store.root, name='Tester')))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def post(self, route, payload, **headers):
        request = Request(self.url + route, data=json.dumps(payload).encode(),
                          headers={'Content-Type': 'application/json', **headers})
        with urlopen(request) as response:
            return json.load(response)

    def test_opens_without_signing_in(self):
        with urlopen(self.url + '/api/account') as response:
            account = json.load(response)
        self.assertEqual((account['user']['name'], account['user']['local'], account['needsSetup']), ('Tester', True, False))
        with urlopen(self.url + '/api/contacts') as response:
            self.assertIn('applications', json.load(response))
        self.assertIn('applications', self.post('/api/contacts', {'application': 'Cam', 'contacts': [{'payer': 'X'}]}))
        # Main payer groups are kept, each with its own country and Py codes.
        groups = [{'main': '0014600', 'country': 'Mexico', 'codes': [{'code': '0014601', 'distribution': 'Interface'}]},
                  {'main': '0014800', 'country': 'Ecuador', 'codes': []}]
        saved = self.post('/api/contacts', {'application': '24XORO', 'contacts': [{'payer': '24XORO', 'groups': groups}]})
        self.assertEqual(saved['applications']['24XORO'][0]['groups'], groups)

    def test_other_websites_and_account_actions_are_still_refused(self):
        for route, payload, headers, status in (
                ('/api/contacts', {'application': 'Cam', 'contacts': []}, {'Origin': 'https://unrelated.example'}, 403),
                ('/api/account', {'action': 'logout'}, {}, 400)):
            with self.assertRaises(HTTPError) as caught:
                self.post(route, payload, **headers)
            self.assertEqual(caught.exception.code, status)

    def test_without_sign_in_it_only_listens_on_this_pc(self):
        import os
        from unittest.mock import patch
        from web_app import account_handler
        with patch.dict(os.environ, {'GIROWATCH_SIGN_IN': '0'}):
            self.assertTrue(account_handler('127.0.0.1').current_user()['local'])
            with self.assertRaises(SystemExit):
                account_handler('0.0.0.0')

    def test_first_and_last_name_are_kept_for_the_greeting_and_initials(self):
        from accounts import NoSignIn
        saved = self.post('/api/account', {'action': 'name', 'first_name': 'Salvador', 'last_name': 'Alarcon'})['user']
        self.assertEqual((saved['name'], saved['name_set']), ('Salvador Alarcon', True))
        self.assertEqual(NoSignIn(self.store.root).current_user()['name'], 'Salvador Alarcon')  # survives a restart
        with self.assertRaises(HTTPError):
            self.post('/api/account', {'action': 'name', 'first_name': ''})
