"""Logs box library with fictional logs in temporary folders."""
import os
from pathlib import Path
import tempfile
import unittest

from log_library import LogLibrary


class LogLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='girowatch-library-')
        self.root = Path(self.temp.name)
        self.logs = self.root / 'logs'
        self.logs.mkdir()
        self.library = LogLibrary(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def add(self, name, path, category='cat-payers'):
        data = self.library.save({'action': 'save', 'log': {'name': name, 'path': str(path), 'category': category}})
        return next(item for item in data['logs'] if item['name'] == name)

    def test_default_categories_and_saved_log(self):
        self.assertEqual([item['name'] for item in self.library.library()['categories']], ['Payers', 'Interfaces'])
        entry = self.add('Cam log', self.logs / 'cam.log')
        self.assertEqual(LogLibrary(self.root).library()['logs'], [entry])
        with self.assertRaisesRegex(ValueError, 'already has that name'):
            self.add('CAM LOG', self.logs / 'other.log')
        with self.assertRaisesRegex(ValueError, 'Choose a category'):
            self.add('Other', self.logs / 'other.log', category='missing')
        with self.assertRaisesRegex(ValueError, 'full path'):
            self.add('Relative', 'cam.log')

    def test_view_reads_tail_read_only_and_redacts(self):
        path = self.logs / 'cam.log'
        path.write_bytes(b''.join(b'line %d\r\n' % number for number in range(5000)) + b'pwd=secret123\n')
        before = path.read_bytes()
        self.library.TAIL_BYTES, self.library.MAX_LINES = 4096, 100
        result = self.library.view(self.add('Cam', path)['id'])
        self.assertTrue(result['available'])
        self.assertTrue(result['truncated_before'])
        self.assertEqual(len(result['lines']), 100)
        self.assertEqual(result['lines'][-2], 'line 4999')
        self.assertNotIn('secret123', result['lines'][-1])
        self.assertEqual(path.read_bytes(), before)  # the log itself is never changed

    def test_folder_shows_its_newest_log_and_missing_path_is_reported(self):
        (self.logs / 'old.log').write_text('old\n')
        (self.logs / 'new.txt').write_text('new\n')
        os.utime(self.logs / 'old.log', (1, 1))
        result = self.library.view(self.add('Folder', self.logs)['id'])
        self.assertTrue(result['file'].endswith('new.txt'))
        self.assertEqual(result['lines'], ['new'])
        missing = self.library.view(self.add('Gone', self.logs / 'gone.log')['id'])
        self.assertFalse(missing['available'])
        self.assertIn('Not found', missing['note'])

    def test_categories_save_colours_and_keep_categories_in_use(self):
        self.add('Cam', self.logs / 'cam.log')
        data = self.library.save({'action': 'categories', 'categories': [
            {'id': 'cat-payers', 'name': 'Payers', 'color': '#FF0000'}, {'name': 'Servers', 'color': '#00aa00'}]})
        self.assertEqual([(item['name'], item['color']) for item in data['categories']], [('Payers', '#ff0000'), ('Servers', '#00aa00')])
        with self.assertRaisesRegex(ValueError, 'still has logs'):
            self.library.save({'action': 'categories', 'categories': [{'name': 'Servers', 'color': '#00aa00'}]})
        with self.assertRaisesRegex(ValueError, 'colour'):
            self.library.save({'action': 'categories', 'categories': [{'id': 'cat-payers', 'name': 'Payers', 'color': 'red'}]})

    def test_open_file_location_selects_the_file_or_newest_in_folder(self):
        launched = []
        self.library.launch = lambda command: launched.append(command) or {'opened': True}
        (self.logs / 'a.log').write_text('a\n')
        self.library.reveal({'id': self.add('File', self.logs / 'a.log')['id']})
        self.library.reveal({'id': self.add('Folder', self.logs)['id']})
        self.assertEqual(launched, [['explorer.exe', '/select,', str(self.logs / 'a.log')]] * 2)
        with self.assertRaisesRegex(ValueError, 'Not found'):
            self.library.reveal({'id': self.add('Gone', self.logs / 'gone.log')['id']})

    def test_delete_and_local_test_roots(self):
        entry = self.add('Cam', self.logs / 'cam.log')
        self.assertEqual(self.library.save({'action': 'delete', 'id': entry['id']})['logs'], [])
        confined = LogLibrary(self.root, allowed_roots=[self.logs])
        with self.assertRaisesRegex(ValueError, 'Local test mode'):
            confined.save({'action': 'save', 'log': {'name': 'Away', 'path': str(self.root / 'x.log'), 'category': 'cat-payers'}})


if __name__ == '__main__':
    unittest.main()
