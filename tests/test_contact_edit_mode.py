import tempfile
import unittest
from pathlib import Path
from local_test_mode import LocalTestStore, allow_test_request


class ContactEditModeTests(unittest.TestCase):
    def test_contact_edits_remain_in_isolated_test_storage(self):
        with tempfile.TemporaryDirectory() as folder:
            store = LocalTestStore(Path(folder))
            try:
                allow_test_request('POST', '/api/contacts')
                store.contacts({'application': 'TEST CAM', 'contacts': [{'payer': 'Test support'}]})
                self.assertTrue((Path(folder) / 'web_data' / 'contacts.json').is_file())
            finally:
                store.close()

    def test_each_py_code_keeps_its_own_partner_distribution(self):
        from web_service import WatchStore
        with tempfile.TemporaryDirectory() as folder:
            store = WatchStore(Path(folder))
            codes = [{'code': ' 0008130 ', 'distribution': 'Web Service'}, {'code': '0008132', 'distribution': 'Interface'}]
            saved = store.contacts({'application': 'Cam', 'contacts': [{'main': '0008100', 'code': '0008130\n0008132', 'codes': codes}]})
            self.assertEqual(saved['applications']['Cam'][0]['codes'],
                             [{'code': '0008130', 'distribution': 'Web Service'}, {'code': '0008132', 'distribution': 'Interface'}])
            # Older records without per-code distributions are still accepted.
            self.assertNotIn('codes', store.contacts({'application': 'Cam', 'contacts': [{'code': '1'}]})['applications']['Cam'][0])
            for bad in ([{'code': ''}], [{'code': 'x' * 41}], [{'code': '1', 'distribution': 5}], 'nope'):
                with self.assertRaises(ValueError):
                    store.contacts({'application': 'Cam', 'contacts': [{'codes': bad}]})
