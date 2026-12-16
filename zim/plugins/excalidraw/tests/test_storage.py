import base64
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from storage import Drawing, preview_path


SCENE = '{"type":"excalidraw","elements":[],"appState":{"viewBackgroundColor":"#ffffff"}}'
OTHER_SCENE = SCENE.replace('#ffffff', '#cccccc')
PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR42mNgAAIAAAUA'
    'AaXvzTUAAAAASUVORK5CYII=')
PNG_URL = 'data:image/png;base64,' + base64.b64encode(PNG).decode()


class DrawingStorageTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_new_drawing_picks_name_unused_by_either_attachment(self):
        (self.folder / 'drawing.excalidraw').touch()
        (self.folder / 'drawing002.png').touch()
        drawing = Drawing.new(self.folder)
        self.assertEqual(drawing.preview.name, 'drawing003.png')
        self.assertFalse(drawing.scene.exists())
        self.assertFalse(drawing.preview.exists())

    def test_save_and_reopen(self):
        drawing = Drawing.new(self.folder / 'Page')
        drawing.save(SCENE, PNG_URL, new=True)
        reopened = Drawing(drawing.preview)
        self.assertEqual(reopened.read_scene(), SCENE)
        self.assertEqual(reopened.preview.read_bytes(), PNG)

    def test_invalid_export_does_not_change_existing_attachments(self):
        drawing = Drawing.new(self.folder)
        drawing.save(SCENE, PNG_URL, new=True)
        for bad_scene, bad_png in (
            ('{}', PNG_URL),
            (OTHER_SCENE, 'data:image/jpeg;base64,AAAA'),
            (OTHER_SCENE, 'data:image/png;base64,AAAA'),
        ):
            with self.subTest(scene=bad_scene, png_prefix=bad_png[:22]):
                with self.assertRaises(ValueError):
                    drawing.save(bad_scene, bad_png)
                self.assertEqual(drawing.read_scene(), SCENE)
                self.assertEqual(drawing.preview.read_bytes(), PNG)

    def test_failed_preview_replacement_restores_original_scene(self):
        drawing = Drawing.new(self.folder)
        drawing.save(SCENE, PNG_URL, new=True)
        import os
        replace = os.replace

        def fail_preview(source, destination):
            if destination == drawing.preview:
                raise PermissionError('Preview cannot be replaced')
            replace(source, destination)

        with patch('storage.os.replace', side_effect=fail_preview):
            with self.assertRaises(PermissionError):
                drawing.save(OTHER_SCENE, PNG_URL)
        self.assertEqual(drawing.read_scene(), SCENE)
        self.assertEqual(drawing.preview.read_bytes(), PNG)

    def test_only_direct_png_attachments_are_editable(self):
        self.assertEqual(preview_path(self.folder, './drawing.png'), self.folder / 'drawing.png')
        for src in ('', '../drawing.png', '/drawing.png', './sub/drawing.png', 'drawing.svg'):
            with self.subTest(src=src):
                self.assertIsNone(preview_path(self.folder, src))
