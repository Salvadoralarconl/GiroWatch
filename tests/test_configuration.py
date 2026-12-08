"""Saved payer app configuration: error rules, log folders and application controls."""
from pathlib import Path
import tempfile
import unittest

from demo_data import demo_fixture
from web_service import WatchStore


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = WatchStore(self.root)
        self.rules = demo_fixture()['rules']

    def tearDown(self):
        self.temp.cleanup()

    def save(self, section, profile, application='Sandbox'):
        return self.store.configure({'action': 'save', 'section': section,
                                     'application': application, 'profile': profile})

    def test_save_reload_copy_delete_and_restore_error_rules(self):
        self.save('errors', {'rules': self.rules})
        self.assertEqual(WatchStore(self.root).profile('errors', 'sandbox')['profile']['rules'], self.rules)
        self.store.configure({'action': 'copy', 'section': 'errors', 'application': 'Sandbox', 'target': 'Second'})
        self.assertTrue(self.store.profile('errors', 'Second')['exists'])
        self.store.configure({'action': 'delete', 'section': 'errors', 'application': 'Second'})
        self.assertFalse(WatchStore(self.root).profile('errors', 'Second')['exists'])
        self.store.configure({'action': 'restore', 'section': 'errors', 'application': 'Second'})
        self.assertTrue(self.store.profile('errors', 'Second')['exists'])

    def test_invalid_rules_do_not_replace_saved_profile(self):
        self.save('errors', {'rules': self.rules})
        original = (self.root / 'error_profiles.json').read_bytes()
        with self.assertRaises(ValueError):
            self.save('errors', {'rules': [{'match': '', 'severity': 'Critical'}]})
        self.assertEqual((self.root / 'error_profiles.json').read_bytes(), original)

    def test_removed_model_sections_are_rejected(self):
        for section in ('run', 'order'):
            with self.assertRaises(ValueError):
                self.save(section, {'messages': ['a'], 'labels': ['Other']})

    def test_state_lists_each_application_once_across_sections(self):
        self.save('errors', {'rules': self.rules}, 'Cam')
        self.save('folders', {'path': str(self.root), 'recursive': True}, 'cam')
        state = self.store.state()
        self.assertEqual([app['name'] for app in state['applications']], ['Cam'])
        self.assertEqual(state['applications'][0], {'name': 'Cam', 'control_profile': False,
                                                    'folder_profile': True, 'error_profile': True})


if __name__ == '__main__':
    unittest.main()
