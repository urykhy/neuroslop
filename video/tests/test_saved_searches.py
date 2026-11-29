import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from videolib.config import Config
from videolib.saved_searches import SavedSearches


class SavedSearchTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.filename = Path(temporary.name) / 'library.yaml'

    def test_save_update_and_delete_preserve_unrelated_yaml(self):
        self.filename.write_text("# Media roots kept by the operator\nmedia_roots: [./movies]\n"
                                 "saved_searches:\n  Older: '720p'\n\n# Network\nport: 8091 # local\n", encoding='utf-8')
        self.filename.chmod(0o640)
        service = SavedSearches(Config.load(self.filename).filename)
        query = 'Научная фантастика -transcoding'
        service.change('save', 'Кино: HD', query)
        service.change('save', 'Older', 'X.265/Films')
        self.assertEqual(SavedSearches(self.filename).get()['entries'], [
            {'name': 'Older', 'query': 'X.265/Films'}, {'name': 'Кино: HD', 'query': query},
        ])
        remaining = service.change('delete', 'Older')['entries']
        self.assertEqual(remaining, [{'name': 'Кино: HD', 'query': query}])
        updated = self.filename.read_text(encoding='utf-8')
        self.assertIn('# Media roots kept by the operator\nmedia_roots: [./movies]', updated)
        self.assertIn('# Network\nport: 8091 # local', updated)
        self.assertEqual(yaml.safe_load(updated)['saved_searches'], {'Кино: HD': query})
        self.assertEqual(Config.load(self.filename).port, 8091)
        self.assertEqual(stat.S_IMODE(self.filename.stat().st_mode), 0o640)
        self.assertEqual(list(self.filename.parent.glob('.saved-searches-*')), [])

    def test_add_section_to_supported_yaml_layouts(self):
        for text in ('media_roots: [./movies]', 'media_roots: [./movies]\n# tail\n...\n',
                     'media_roots: [./movies]\r\nsaved_searches: # unset\r\n', '{media_roots: [./movies],}\n'):
            with self.subTest(text=text):
                self.filename.write_text(text, encoding='utf-8', newline='')
                service = SavedSearches(self.filename)
                service.change('save', 'yes', '123')
                new_text = self.filename.read_text(encoding='utf-8', newline='')
                self.assertEqual(yaml.safe_load(new_text), {'media_roots': ['./movies'], 'saved_searches': {'yes': '123'}})
                if '\r\n' in text:
                    self.assertEqual(new_text.count('\r\n'), text.count('\r\n'))
                if '...' in text:
                    self.assertTrue(new_text.endswith('...\n'))

    def test_reject_invalid_input_without_writing(self):
        original = 'media_roots: [./movies]\n'
        self.filename.write_text(original, encoding='utf-8')
        service = SavedSearches(self.filename)
        for name, query in [('', '1080p'), ('Bad', 'x\ny'), ('Long', 'a' * 301)]:
            with self.assertRaises(ValueError):
                service.change('save', name, query)
        self.assertEqual(self.filename.read_text(encoding='utf-8'), original)
