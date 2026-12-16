import base64
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from storage import Diagram, RenderCache, atomic_write


PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR42mNgAAIAAAUA'
                       'AaXvzTUAAAAASUVORK5CYII=')


class MermaidStorageTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_attachment_pair_does_not_replace_an_existing_source(self):
        (self.folder / 'mermaid-diagram.mmd').write_text('legacy', encoding='utf-8')
        diagram = Diagram.new(self.folder)
        diagram.save('flowchart LR\nA --> B', PNG, new=True)
        self.assertEqual(diagram.source.name, 'mermaid-diagram-001.mmd')
        self.assertEqual(diagram.preview.read_bytes(), PNG)
        self.assertEqual((self.folder / 'mermaid-diagram.mmd').read_text(encoding='utf-8'), 'legacy')

    def test_failed_preview_write_keeps_previous_attachments(self):
        diagram = Diagram.new(self.folder)
        diagram.save('original', PNG, new=True)

        def fail_preview(path, data):
            if path == diagram.preview:
                raise PermissionError('Could not write preview')
            atomic_write(path, data)

        with patch('storage.atomic_write', side_effect=fail_preview):
            with self.assertRaises(PermissionError):
                diagram.save('replacement', PNG)
        self.assertEqual(diagram.source.read_text(encoding='utf-8'), 'original')
        self.assertEqual(diagram.preview.read_bytes(), PNG)

    def test_cache_key_depends_on_source_and_renderer_bundle(self):
        cache = RenderCache(self.folder, b'first version')
        cache.put('source', PNG)
        self.assertEqual(cache.get('source'), PNG)
        self.assertIsNone(cache.get('different source'))
        self.assertIsNone(RenderCache(self.folder, b'second version').get('source'))

    def test_cache_evicts_old_entries_to_stay_under_byte_budget(self):
        cache = RenderCache(self.folder, b'bundle', max_bytes=2 * len(PNG))
        cache.put('old', PNG)
        old, = self.folder.iterdir()
        os.utime(old, (10, 10))
        cache.put('recent', PNG)
        cache.put('newest', PNG)
        self.assertIsNone(cache.get('old'))
        self.assertEqual(cache.get('recent'), PNG)
        self.assertEqual(cache.get('newest'), PNG)
