"""Server settings stay opt-in, and exported settings point at the container's mount."""
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer

from accounts import Accounts
from web_app import make_handler
from web_service import WatchStore

spec = importlib.util.spec_from_file_location('export_data', Path(__file__).resolve().parents[1] / 'docker' / 'export_data.py')
export_data = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export_data)


class AllowedHostTests(unittest.TestCase):
    def status(self, hosts, host):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {'GIROWATCH_ALLOWED_HOSTS': hosts}):
            server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(WatchStore(Path(folder))))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                request = Request(f'http://127.0.0.1:{server.server_port}/api/account', headers={'Host': host})
                with urlopen(request) as response:
                    return response.status
            except HTTPError as error:
                error.close()
                return error.code
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def test_other_names_stay_blocked_by_default(self):
        self.assertEqual(self.status('', 'gserv4:8765'), 403)

    def test_listed_server_name_is_accepted_on_any_port(self):
        self.assertEqual(self.status('172.21.10.19, GServ4', 'gserv4:9000'), 200)

    def test_unlisted_name_is_blocked_when_a_list_is_set(self):
        self.assertEqual(self.status('gserv4', 'evil.example:8765'), 403)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name) / 'source'
        self.out = Path(self.temp.name) / 'out'
        (self.source / 'web_data').mkdir(parents=True)

    def write(self, name, data):
        (self.source / name).write_text(json.dumps(data), encoding='utf-8')

    def run_export(self):
        return export_data.export(self.source, self.out, r'S:\GIROSOL', '/mnt/girosol')

    def read(self, name):
        return json.loads((self.out / name).read_text(encoding='utf-8'))

    def test_only_path_settings_under_the_share_change(self):
        self.write('folder_profiles.json', {'Cam': {'path': r's:\girosol\PYINT\CAM\APPLOG', 'recursive': True}})
        self.write('service_profiles.json', {'services': [{'root': r'S:\GIROSOL\ERRORLOG', 'note': r'S:\GIROSOL\keep'}]})
        self.write('log_library.json', {'logs': [{'path': r'F:\PUBLIC\other.log'}, {'path': r'S:\GIROSOLX\no.log'}]})
        self.write('web_data/service_settings.json', {'webmonitor_path': r'S:\GIROSOL\ERRORLOG\WEBMONITOR'})
        self.write('order_profiles.json', {'Cam': {'example': r"cannot access 'S:\GIROSOL\a.txt'"}})
        skipped = self.run_export()
        self.assertEqual(self.read('folder_profiles.json')['Cam']['path'], '/mnt/girosol/PYINT/CAM/APPLOG')
        service = self.read('service_profiles.json')['services'][0]
        self.assertEqual(service, {'root': '/mnt/girosol/ERRORLOG', 'note': r'S:\GIROSOL\keep'})
        self.assertEqual(self.read('web_data/service_settings.json')['webmonitor_path'], '/mnt/girosol/ERRORLOG/WEBMONITOR')
        self.assertEqual(self.read('order_profiles.json')['Cam']['example'], r"cannot access 'S:\GIROSOL\a.txt'")
        self.assertEqual(skipped, [r'F:\PUBLIC\other.log', r'S:\GIROSOLX\no.log'])

    def test_accounts_move_without_sign_ins_and_caches_stay_behind(self):
        accounts = Accounts(self.source)
        accounts.action({'action': 'create', 'name': 'Export Tester', 'email': 'export@example.test', 'password': 'test-password-123'})
        self.write('web_data/monitoring.json', {'applications': {}})
        self.run_export()
        db = sqlite3.connect(self.out / 'web_data' / 'accounts.sqlite3')
        try:
            self.assertEqual(db.execute('SELECT count(*) FROM users').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM sessions').fetchone()[0], 0)
        finally:
            db.close()
        self.assertFalse((self.out / 'web_data' / 'monitoring.json').exists())
        with sqlite3.connect(self.source / 'web_data' / 'accounts.sqlite3') as source:
            self.assertEqual(source.execute('SELECT count(*) FROM sessions').fetchone()[0], 1)
        source.close()

    def test_unc_share_keeps_windows_separators(self):
        self.assertEqual(export_data.moved_path(r'S:\GIROSOL\PYINT\CAM', r'S:\GIROSOL', r'\\ghq-db\RAID0\GIROSOL'),
                         r'\\ghq-db\RAID0\GIROSOL\PYINT\CAM')

    def test_refuses_a_folder_that_already_has_files(self):
        self.out.mkdir()
        (self.out / 'keep.txt').write_text('x', encoding='utf-8')
        with self.assertRaises(SystemExit):
            self.run_export()


if __name__ == '__main__':
    unittest.main()
