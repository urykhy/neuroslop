import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from document import Bitmap, Document, Frame, Mark, load, pixbuf, save, thumbnail
from editor import Editor, Gdk, Gtk
from preview import FilePreview
from settings import Settings
from toolbar import TOOLS


class ImageTests(unittest.TestCase):
    def test_brush_texture_falloff_and_opacity_survive_rendering(self):
        base = Bitmap(Image.new('RGBA', (80, 40)))
        for brush in ('Pen', 'Pencil', 'Soft brush', 'Marker'):
            with self.subTest(brush=brush):
                mark = Mark('Pen', ((20, 20), (60, 20)), width=20, brush=brush, opacity=50)
                frame = Frame(base, (mark,))
                alpha = frame.render().getchannel('A')
                self.assertEqual(frame.render().getchannel('A').tobytes(), alpha.tobytes())
                self.assertEqual(alpha.getpixel((40, 5)), 0)
                if brush == 'Pencil':
                    line = [alpha.getpixel((x, 20)) for x in range(20, 60)]
                    self.assertGreater(len(set(line)), 5)
                    self.assertLessEqual(max(line), 128)
                elif brush == 'Soft brush':
                    self.assertGreater(alpha.getpixel((40, 20)), alpha.getpixel((40, 12)))
                    self.assertGreater(alpha.getpixel((40, 12)), 0)
                else:
                    self.assertEqual(alpha.getpixel((40, 20)), 128)
                    self.assertEqual(alpha.getpixel((11, 11)), 128 if brush == 'Marker' else 0)

    def test_preview_scales_and_reports_oriented_dimensions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'portrait.jpg')
            exif = Image.Exif()
            exif[274] = 6
            Image.new('RGB', (600, 300), 'blue').save(path, exif=exif)
            image, caption = thumbnail(path, 120)
            self.assertEqual(image.size, (60, 120))
            self.assertEqual(caption, '300 × 600 px · JPEG')

    def test_crop_keeps_editable_shapes_and_undo_restores_original(self):
        doc = Document(Image.new('RGBA', (30, 20)))
        mark = Mark('Rectangle', ((6, 6), (12, 14)), (255, 0, 0), filled=True)
        doc.commit(doc.frame.edit(None, mark))
        doc.saved = doc.frame
        doc.commit(doc.frame.crop((5, 5, 15, 15)))
        self.assertEqual(doc.frame.size, (10, 10))
        self.assertEqual(doc.frame.marks[0].box, (1, 1, 7, 9))
        self.assertEqual(doc.frame.render().getpixel((4, 4)), (255, 0, 0, 255))
        doc.undo()
        self.assertIs(doc.frame, doc.saved)
        doc.undo(True)
        self.assertEqual(doc.frame.size, (10, 10))
        doc.undo()
        doc.commit(doc.frame.edit(0, None))
        self.assertFalse(doc.future)
        self.assertEqual(doc.frame.render().getpixel((8, 8)), (0, 0, 0, 0))

    def test_eraser_clears_annotation_and_base_only_under_stroke(self):
        frame = Frame(Bitmap(Image.new('RGBA', (20, 20), 'red')))
        frame = frame.edit(None, Mark('Line', ((0, 10), (20, 10))))
        erased = frame.edit(None, Mark('Eraser', ((10, 0), (10, 20)), width=6)).render()
        self.assertEqual(erased.getpixel((10, 10))[3], 0)
        self.assertEqual(erased.getpixel((10, 3))[3], 0)
        self.assertEqual(erased.getpixel((2, 2)), (255, 0, 0, 255))

    def test_effects_resample_the_objects_below_them_in_order(self):
        base = Bitmap(Image.new('RGBA', (20, 10), 'white'))
        shape = Mark('Rectangle', ((0, 0), (5, 10)), (255, 0, 0), filled=True)
        effect = Mark('Pixelate', ((0, 0), (10, 10)), width=10)
        frame = Frame(base, (shape, effect))
        blended = frame.render().getpixel((7, 5))
        self.assertIn(blended[1], (127, 128))  # Pillow versions round half values differently.
        self.assertEqual(blended, (255, blended[1], blended[1], 255))
        moved = frame.edit(0, shape.moved(10, 0))
        self.assertEqual(moved.render().getpixel((7, 5)), (255, 255, 255, 255))
        self.assertEqual(moved.render().getpixel((12, 5)), (255, 0, 0, 255))
        top = frame.edit(None, Mark('Grayscale', ((0, 0), frame.size))).edit(None, shape)
        self.assertEqual(top.render().getpixel((2, 5)), (255, 0, 0, 255))
        gray = top.render().getpixel((7, 5))
        self.assertEqual(gray[0], gray[1])

    def test_lifting_pixels_keeps_source_objects_and_a_removable_hole(self):
        base = Bitmap(Image.new('RGBA', (20, 10), 'white'))
        shape = Mark('Rectangle', ((0, 0), (5, 10)), (255, 0, 0), filled=True)
        frame = Frame(base, (shape,)).lift((0, 0, 5, 10))
        self.assertIs(frame.base, base)
        self.assertIs(frame.marks[0], shape)
        moved = frame.edit(2, frame.marks[2].moved(10, 0))
        self.assertEqual(moved.render().getpixel((3, 5))[3], 0)
        self.assertEqual(moved.render().getpixel((13, 5)), (255, 0, 0, 255))
        self.assertEqual(moved.edit(1, None).render().getpixel((3, 5)), (255, 0, 0, 255))

    def test_standard_formats_and_opaque_background(self):
        image = Image.new('RGBA', (16, 8))
        with tempfile.TemporaryDirectory() as folder:
            for ext in ('png', 'jpg', 'jpeg', 'webp', 'bmp'):
                with self.subTest(ext=ext):
                    path = Path(folder, 'test.' + ext)
                    save(image, path)
                    result = load(path)
                    self.assertEqual(result.size, image.size)
                    expected = (0, 0, 0, 0) if ext in ('png', 'webp') else (255, 255, 255, 255)
                    self.assertEqual(result.getpixel((4, 3)), expected)

    def test_failed_write_preserves_previous_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'test.png')
            path.write_bytes(b'original')
            with patch.object(Image.Image, 'save', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    save(Image.new('RGBA', (5, 5)), path)
            self.assertEqual(list(path.parent.iterdir()), [path])
            self.assertEqual(path.read_bytes(), b'original')


class SettingsTests(unittest.TestCase):
    def test_home_on_first_launch_and_fallback_for_missing_folders(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = Settings(root)
            self.assertEqual(settings.folder(), Path.home())
            self.assertEqual(settings.recent(), [])
            other = root / 'other'
            other.mkdir()
            settings.remember(other / 'image.png')
            self.assertEqual(Settings(root).folder(), other)
            self.assertEqual(settings.folder(root / 'current.png'), root)
            other.rmdir()
            self.assertEqual(settings.folder(), Path.home())
            self.assertEqual(settings.folder(other / 'current.png'), Path.home())

    def test_recent_files_are_bounded_deduplicated_and_persistent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = Settings(root)
            for i in range(23):
                settings.remember(root / f'{i}.png')
            settings.remember(root / 'folder' / '..' / '8.png')
            recent = Settings(root).recent()
            self.assertEqual(len(recent), 20)
            self.assertEqual(len(set(recent)), 20)
            self.assertEqual(recent[:2], [root/'8.png', root/'22.png'])
            self.assertNotIn(root/'2.png', recent)
            settings.forget(recent[0])
            self.assertEqual(settings.recent(), recent[1:])
            settings.forget()
            self.assertEqual(settings.recent(), [])
            self.assertEqual(settings.folder(), root)


class EditorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.editor = Editor(Settings(Path(directory.name)))
        self.addCleanup(self.editor.destroy)
        self.canvas = self.editor.canvas
        self.editor.replace_image(Image.new('RGBA', (100, 80), 'white'))

    def drag(self, start, end, state=0):
        c = self.canvas
        def event(point):
            x, y = c.origin
            return SimpleNamespace(x=x+point[0]*c.zoom, y=y+point[1]*c.zoom,
                                   button=1, type=Gdk.EventType.BUTTON_PRESS, state=state)
        c.press(c, event(start))
        c.motion(c, event(end))
        c.release(c, event(end))

    def wait(self):
        deadline = time.monotonic()+3
        while self.editor.busy and time.monotonic() < deadline:
            Gtk.main_iteration_do(False)
            time.sleep(.002)
        self.assertFalse(self.editor.busy)

    def test_file_preview_ignores_stale_results_and_close(self):
        dialog = Gtk.FileChooserDialog(action=Gtk.FileChooserAction.OPEN)
        preview = FilePreview(dialog, 160)
        with patch.object(preview, 'start') as start:
            preview.filename = 'new.png'
            preview.display('old.png', Image.new('RGBA', (2, 2)), 'old')
            start.assert_called_once()
            self.assertIsNone(preview.image.get_pixbuf())
            dialog.destroy()
            preview.display('new.png', Image.new('RGBA', (2, 2)), 'new')
            self.assertTrue(preview.closed)

    def test_recent_popup_and_failed_open(self):
        e = self.editor
        folder = e.settings.preferences.parent
        path = folder / 'image.png'
        Image.new('RGBA', (42, 18), 'blue').save(path)
        e.open(path)
        self.wait()
        self.assertEqual(e.settings.recent(), [path])
        with patch.object(e, 'error') as error:
            e.open(folder / 'missing.png')
            self.wait()
            error.assert_called_once()
        self.assertEqual(e.settings.recent(), [path])
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_o, state=Gdk.ModifierType.CONTROL_MASK |
                                Gdk.ModifierType.SHIFT_MASK))
        popup = e.recent_popup
        self.assertIn(path, popup.rows)
        popup.forget(path)
        self.assertTrue(popup.empty.get_visible())
        self.assertTrue(path.is_file())
        self.assertFalse(e.settings.recent())
        popup.destroy()

    def test_selection_export_remembers_directory_but_not_recent_image(self):
        e, c = self.editor, self.canvas
        directory = e.settings.preferences.parent
        export = directory / 'exports'
        export.mkdir()
        e.path = directory / 'original.png'
        e.choose('Area')
        self.drag((10, 10), (40, 30))
        with patch.object(e, 'save_target', return_value=(export/'selection.png', 92)):
            e.save_selection()
            self.wait()
        self.assertEqual(e.settings.folder(e.path), directory)
        self.assertEqual(e.settings.folder(), export)
        self.assertEqual(e.settings.recent(), [])

    def test_move_pixels_resize_and_undo(self):
        e, c = self.editor, self.canvas
        e.choose('Area')
        self.drag((0, 0), (20, 20))
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Return, state=0))
        self.drag((10, 10), (50, 50))
        self.assertEqual(c.selected.box, (40, 40, 60, 60))
        self.assertEqual(c.frame.render().getpixel((8, 8))[3], 0)
        self.drag((60, 60), (70, 65))
        self.assertEqual(c.selected.box, (40, 40, 70, 65))
        e.history()
        e.history()
        self.assertIs(c.frame, e.doc.saved)
        self.assertEqual(c.frame.render().getpixel((8, 8))[3], 255)

    def test_attachment_uses_topmost_image_and_eraser_reveals_layer_below(self):
        e, c = self.editor, self.canvas
        for color in ('red', 'blue'):
            e.clipboard.set_image(pixbuf(Image.new('RGBA', (40, 30), color)))
            e.paste()
        e.choose('Eraser')
        self.drag((40, 40), (90, 40))
        self.assertEqual(len(c.frame.marks), 2)
        self.assertFalse(c.frame.marks[0].effects)
        self.assertEqual(c.frame.marks[1].effects[0].tool, 'Eraser')
        image = c.frame.render()
        self.assertEqual(image.getpixel((50, 40)), (255, 0, 0, 255))
        self.assertEqual(image.getpixel((80, 40)), (255, 255, 255, 255))
        e.choose('Select')
        self.drag((44, 40), (54, 40))
        self.assertEqual(c.selected.tool, 'Pixels')
        self.assertEqual(c.selected.world_effect(0).box, (50, 40, 100, 40))
        self.drag((80, 55), (100, 70))
        self.assertEqual(c.selected.world_effect(0).box, (55, 47.5, 130, 47.5))
        with patch.object(e, 'ask', return_value=True):
            e.rotate_selection()
        self.assertEqual(c.selected.world_effect(0).box, (70, 32.5, 70, 107.5))
        e.copy()
        e.paste()
        self.assertEqual(c.selected.world_effect(0).box, (82, 44.5, 82, 119.5))
        e.delete()
        e.select_member(1, 0)
        e.detach()
        self.assertEqual(c.selected.tool, 'Eraser')
        self.assertFalse(c.frame.marks[1].effects)
        e.history()
        self.assertEqual(len(c.frame.marks[1].effects), 1)

    def test_arrow_prefers_tip_then_tail_and_ignores_crossings(self):
        e, c = self.editor, self.canvas
        bitmap = Bitmap(Image.new('RGBA', (20, 20), 'blue'))
        for x in (10, 70):
            e.commit(c.frame.edit(None, Mark('Pixels', ((x, 30), (x+20, 50)), bitmap=bitmap)))
        e.choose('Arrow')
        self.drag((20, 40), (80, 40))
        self.assertFalse(c.frame.marks[0].effects)
        self.assertEqual(c.frame.marks[1].world_effect(0).box, (20, 40, 80, 40))
        self.assertEqual(c.frame.render().getpixel((45, 40)), (*c.color, 255))
        self.drag((20, 45), (50, 70))
        self.assertEqual(c.frame.marks[0].effects[0].tool, 'Arrow')
        self.drag((5, 35), (95, 35))
        self.assertEqual(c.frame.marks[-1].tool, 'Arrow')

    def test_attached_arrow_selectable_outside_image_and_survives_effects(self):
        e, c = self.editor, self.canvas
        e.clipboard.set_image(pixbuf(Image.new('RGBA', (40, 40), 'blue')))
        e.paste()
        e.choose('Arrow')
        self.drag((4, 40), (60, 40))
        e.choose('Eraser')
        self.drag((45, 25), (45, 55))
        image = c.frame.render()
        self.assertEqual(image.getpixel((14, 40)), (*c.color, 255))
        self.assertEqual(image.getpixel((45, 40)), (255, 255, 255, 255))
        e.choose('Select')
        self.drag((14, 40), (19, 40))
        self.assertEqual(c.selected.tool, 'Pixels')
        self.assertEqual(c.selected.world_effect(0).box, (9, 40, 65, 40))
        x, y = c.origin
        c.press(c, SimpleNamespace(type=Gdk.EventType.DOUBLE_BUTTON_PRESS, button=1, x=x+19, y=y+40))
        self.assertEqual(c.selected.tool, 'Arrow')
        e.style(color=(255, 0, 0))
        self.assertEqual(c.frame.render().getpixel((19, 40)), (255, 0, 0, 255))
        e.detach()
        self.assertEqual(c.selected.box, (9, 40, 65, 40))
        self.assertEqual(len(c.frame.marks[0].effects), 1)

    def test_new_drawings_follow_start_point_and_link_toggle(self):
        e, c = self.editor, self.canvas
        e.clipboard.set_image(pixbuf(Image.new('RGBA', (40, 40), 'blue')))
        e.paste()
        for tool in ('Pen', 'Line', 'Rectangle', 'Ellipse', 'Highlight'):
            with self.subTest(tool=tool):
                e.choose(tool)
                self.drag((40, 30), (95, 70))
                self.assertEqual(c.frame.marks[0].effects[-1].tool, tool)
                self.drag((95, 70), (40, 30))
                self.assertEqual(c.frame.marks[-1].tool, tool)
        e.choose('Arrow')
        e.link.set_active(False)
        self.drag((40, 40), (60, 40))
        self.assertEqual(c.frame.marks[-1].tool, 'Arrow')
        e.select_objects([len(c.frame.marks)-1])
        e.attach(0)
        self.assertEqual(c.selected.tool, 'Arrow')
        self.assertEqual(c.selected.box, (40, 40, 60, 40))
        self.assertIsNotNone(c.child)
        e.history()
        self.assertEqual(c.frame.marks[-1].tool, 'Arrow')

    def test_attached_fill_clips_and_text_edit_preserves_parent(self):
        e, c = self.editor, self.canvas
        e.clipboard.set_image(pixbuf(Image.new('RGBA', (40, 40), 'white')))
        e.paste()
        e.choose('Fill')
        self.drag((40, 40), (40, 40))
        self.wait()
        image = c.frame.render()
        self.assertEqual(image.getpixel((40, 40)), (*c.color, 255))
        self.assertEqual(image.getpixel((15, 40)), (255, 255, 255, 255))
        e.choose('Text')
        self.drag((35, 25), (95, 65))
        e.text_edit[3].get_buffer().set_text('One')
        e.finish_text()
        self.assertEqual(c.child, 1)
        self.assertEqual(c.selected.text, 'One')
        e.text(c.selected, c.index)
        e.text_edit[3].get_buffer().set_text('Two')
        e.finish_text()
        self.assertEqual(c.frame.marks[0].effects[1].text, 'Two')
        e.text(c.selected, c.index)
        e.text_edit[3].get_buffer().set_text('')
        e.finish_text()
        self.assertEqual([m.tool for m in c.frame.marks], ['Pixels'])
        self.assertEqual([m.tool for m in c.frame.marks[0].effects], ['Fill'])

    def test_attached_effect_history_edits_original_after_duplication(self):
        e, c = self.editor, self.canvas
        image = Image.new('RGBA', (60, 40), 'black')
        image.paste('white', (30, 0, 60, 40))
        e.clipboard.set_image(pixbuf(image))
        e.paste()
        e.choose('Blur')
        self.drag((35, 40), (65, 40))
        self.assertEqual(len(c.frame.marks), 1)
        self.assertGreater(c.frame.render().getpixel((49, 40))[0], 0)
        e.select_objects([0])
        e.duplicate()
        e.arrange(-1)
        current = c.frame
        self.assertEqual(list(e.doc.timeline())[2][1], ((1, 0),))
        e.show_history()
        e.history_list.get_row_at_index(2).activate()
        self.assertIs(current, c.frame)
        self.assertEqual(c.selected.tool, 'Blur')
        e.style(width=15)
        self.assertEqual(c.frame.marks[1].effects[0].width, 15)
        self.assertEqual(c.frame.marks[0].effects[0].width, 6)
        e.toggle_visible(1, 0)
        self.assertEqual(c.frame.render().getpixel((49, 40))[0], 0)
        e.select_objects([1])
        e.delete()
        self.assertEqual(list(e.doc.timeline())[2][1], ())
        e.doc.jump(2)
        self.assertEqual(c.frame.marks[0].effects[0].width, 6)
        self.assertTrue(e.doc.future)
        e.doc.jump(4)
        self.assertIs(c.frame, current)

    def test_rectangle_pixelation_attaches_and_stays_inside_pasted_image(self):
        e, c = self.editor, self.canvas
        image = Image.new('RGBA', (40, 40), 'black')
        image.paste('red', (22, 0, 40, 40))
        e.clipboard.set_image(pixbuf(image))
        e.paste()
        e.choose('Pixelate')
        e.mode.set_active(1)
        self.drag((35, 30), (90, 70))
        self.assertEqual(c.frame.marks[0].effects[0].tool, 'Pixelate')
        self.assertGreater(c.frame.render().getpixel((50, 40))[0], 0)
        self.assertEqual(c.frame.render().getpixel((71, 40)), (255, 255, 255, 255))
        self.drag((5, 5), (55, 55))
        self.assertEqual(c.frame.marks[-1].tool, 'Pixelate')

    def test_persistent_group_copy_ungroup_and_rasterize(self):
        e, c = self.editor, self.canvas
        e.choose('Rectangle')
        e.style(filled=True)
        self.drag((10, 10), (30, 30))
        self.drag((50, 10), (70, 30))
        e.select_all()
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_g, state=Gdk.ModifierType.CONTROL_MASK))
        e.choose('Select')
        self.drag((20, 20), (20, 40))
        self.assertEqual(c.indices, {0, 1})
        self.assertEqual(c.frame.marks[1].box, (50, 30, 70, 50))
        e.duplicate()
        self.assertEqual(c.frame.members(2), {2, 3})
        self.assertEqual(c.frame.members(0), {0, 1})
        e.group_selection(True)
        self.assertEqual(c.frame.members(2), {2})
        e.delete()
        e.select_objects([0, 1])
        original = c.frame
        e.rasterize()
        self.assertEqual(len(c.frame.marks), 1)
        self.assertEqual(c.selected.tool, 'Pixels')
        self.assertEqual(c.selected.bitmap.image.getpixel((30, 10))[3], 0)
        self.assertEqual(c.frame.render().tobytes(), original.render().tobytes())
        e.history()
        self.assertIs(c.frame, original)

    def test_history_visibility_and_jump_preserve_redo_until_new_edit(self):
        e, c = self.editor, self.canvas
        e.choose('Rectangle')
        self.drag((10, 10), (40, 35))
        first = c.frame
        e.choose('Arrow')
        self.drag((10, 55), (60, 55))
        both = c.frame
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_h, state=Gdk.ModifierType.CONTROL_MASK))
        def eye(index):
            return e.history_list.get_row_at_index(index).get_child().get_children()[-1]
        self.assertFalse(eye(0).get_sensitive())
        e.history_list.get_row_at_index(2).activate()
        self.assertEqual(c.selected.tool, 'Arrow')
        eye(1).clicked()
        self.assertEqual(c.selected.tool, 'Arrow')
        self.assertFalse(c.frame.marks[0].visible)
        self.assertTrue(c.frame.marks[1].visible)
        self.assertFalse(c.frame.marks[0].hit((10, 20), 0))
        self.assertEqual(c.frame.render().getpixel((10, 20)), (255, 255, 255, 255))
        self.assertTrue(eye(1).get_tooltip_text().startswith('Show '))
        e.history_list.select_row(e.history_list.get_row_at_index(1))
        e.jump.clicked()
        self.assertIs(c.frame, first)
        e.history(True)
        self.assertIs(c.frame, both)
        e.choose('Line')
        self.drag((5, 5), (95, 70))
        self.assertFalse(e.doc.future)
        e.history_window.close()

    def test_history_eye_keeps_scroll_position_and_selected_step(self):
        e, c = self.editor, self.canvas
        for i in range(25):
            e.commit(c.frame.edit(None, Mark('Line', ((0, i), (30, i)))))
        e.show_history()
        listing = e.history_list
        scroll = listing.get_ancestor(Gtk.ScrolledWindow).get_vadjustment()

        def settle():
            deadline = time.monotonic() + .10
            while time.monotonic() < deadline:
                Gtk.main_iteration_do(False)
                time.sleep(.002)

        settle()
        listing.select_row(listing.get_row_at_index(9))
        scroll.set_value(217)
        settle()
        self.assertEqual(scroll.get_value(), 217)
        for visible in (False, True):
            eye = listing.get_row_at_index(8).get_child().get_children()[-1]
            eye.clicked()
            settle()
            self.assertEqual(c.frame.marks[7].visible, visible)
            self.assertEqual(scroll.get_value(), 217)
            self.assertEqual(listing.get_selected_row().get_index(), 9)
            self.assertEqual(len(listing.get_children()), len(e.doc.past)+1)

    def test_group_resize_and_single_member_edit(self):
        e, c = self.editor, self.canvas
        e.choose('Rectangle')
        e.style(filled=True)
        self.drag((10, 10), (20, 20))
        self.drag((30, 20), (40, 30))
        e.select_all()
        e.group_selection()
        self.drag((40, 30), (70, 50))
        self.assertEqual(c.frame.marks[1].box, (50, 30, 70, 50))
        x, y = c.origin
        c.press(c, SimpleNamespace(type=Gdk.EventType.DOUBLE_BUTTON_PRESS, button=1, x=x+20, y=y+20))
        self.assertEqual(c.indices, {0})
        e.style(opacity=32)
        self.assertEqual([m.opacity for m in c.frame.marks], [32, 100])
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Escape, state=0))
        self.assertEqual(c.indices, {0, 1})

    def test_area_adjustments_do_not_edit_pixels(self):
        e, c = self.editor, self.canvas
        e.choose('Area')
        self.drag((10, 10), (50, 40))
        self.drag((20, 20), (30, 30))
        self.assertEqual(c.region, (20, 20, 60, 50))
        self.drag((20, 35), (5, 37))
        self.assertEqual(c.region, (5, 20, 60, 50))
        self.drag((60, 50), (112, 90))
        self.assertEqual(c.region, (5, 20, 100, 80))
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Left, state=0))
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Up, state=Gdk.ModifierType.SHIFT_MASK))
        self.assertEqual(c.region, (4, 20, 99, 79))
        c.arm_move()
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Escape, state=0))
        self.assertFalse(c.ready)
        self.assertEqual(c.region, (4, 20, 99, 79))
        self.assertIs(e.doc.saved, c.frame)
        self.assertFalse(e.doc.past)

    def test_rotate_area_in_place_snaps_and_undo_restores_pixels(self):
        e, c = self.editor, self.canvas
        image = Image.new('RGBA', (100, 80), 'white')
        image.paste('red', (20, 20, 40, 40))
        e.replace_image(image)
        e.choose('Area')
        self.drag((20, 20), (60, 40))
        self.drag(c.rotation_handle()[1], (76, 33), Gdk.ModifierType.SHIFT_MASK)
        self.assertEqual(c.selected.angle, 90)
        self.assertEqual(c.selected.box, (30, 10, 50, 50))
        result = c.frame.render()
        self.assertEqual(result.getpixel((40, 15)), (255, 0, 0, 255))
        self.assertEqual(result.getpixel((22, 30))[3], 0)
        self.assertEqual(result.getpixel((80, 60)), (255, 255, 255, 255))
        self.assertEqual(len(e.doc.past), 1)
        e.history()
        self.assertEqual(c.frame.render().tobytes(), image.tobytes())

    def test_escape_during_rotation_keeps_area_and_original_image(self):
        e, c = self.editor, self.canvas
        e.choose('Area')
        self.drag((20, 20), (60, 40))
        ox, oy = c.origin
        x, y = c.rotation_handle()[1]
        event = SimpleNamespace(button=1, type=Gdk.EventType.BUTTON_PRESS, x=ox+x, y=oy+y, state=0)
        c.press(c, event)
        event.x, event.y = ox+72, oy+33
        c.motion(c, event)
        self.assertIsNotNone(c.preview)
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Shift_L, state=0))
        self.assertEqual(c.selected.angle, 90)
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Escape, state=0))
        c.release(c, event)
        self.assertEqual(c.region, (20, 20, 60, 40))
        self.assertIsNone(c.preview)
        self.assertIs(c.frame, e.doc.saved)

    def test_paste_rotation_and_resize_follow_local_axes(self):
        e, c = self.editor, self.canvas
        e.clipboard.set_image(pixbuf(Image.new('RGBA', (40, 20), 'red')))
        e.paste()
        source = c.selected.bitmap
        with patch.object(e, 'ask', return_value=True):
            e.rotate_selection()
        self.assertEqual(c.selected.box, (40, 20, 60, 60))
        self.assertTrue(c.selected.hit((50, 25), 0))
        self.assertFalse(c.selected.hit((35, 40), 0))
        self.drag((40, 60), (40, 70), Gdk.ModifierType.SHIFT_MASK)
        self.assertEqual(c.selected.box, (35, 20, 60, 70))
        self.assertIs(c.selected.bitmap, source)
        self.assertEqual(c.selected.angle, 90)

    def test_first_paste_is_an_editable_image(self):
        e, c = self.editor, self.canvas
        e.initial_blank = True
        e.clipboard.set_image(pixbuf(Image.new('RGBA', (50, 40), 'red')))
        e.paste()
        self.assertTrue(c.can_rotate)
        self.assertEqual(c.frame.size, (50, 40))
        self.assertEqual(c.frame.render().getpixel((25, 20)), (255, 0, 0, 255))

    def test_locked_area_preserves_proportions_at_edges_and_corners(self):
        e, c = self.editor, self.canvas
        e.choose('Area')
        self.drag((20, 20), (60, 40))
        e.lock_ratio.set_active(True)
        self.drag((60, 30), (80, 30))
        self.assertEqual(c.region, (20, 15, 80, 45))
        self.drag((80, 45), (140, 70))
        self.assertEqual(c.region, (20, 15, 100, 55))
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Up, state=Gdk.ModifierType.SHIFT_MASK))
        self.assertEqual(c.region, (20, 15, 98, 54))
        self.assertFalse(e.doc.past)
        c.arm_move()
        self.drag((40, 30), (30, 30))
        self.assertTrue(e.lock_ratio.get_active())
        self.drag((88, 54), (68, 54))
        self.assertEqual(c.selected.box, (10, 15, 68, 44))

    def test_shift_locks_ratio_for_one_drag_only(self):
        e, c = self.editor, self.canvas
        e.choose('Area')
        self.drag((20, 20), (60, 40))
        self.drag((20, 20), (10, 20), Gdk.ModifierType.SHIFT_MASK)
        self.assertEqual(c.region, (10, 15, 60, 40))
        self.drag((10, 15), (10, 20))
        self.assertEqual(c.region, (10, 20, 60, 40))

    def test_shortcut_window_search_and_lifetime(self):
        e = self.editor
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_F1, state=0))
        window = e.help_window
        self.assertFalse(window.get_modal())
        e.help_button.clicked()
        self.assertIs(e.help_window, window)

        def matches(query):
            window.search.set_text(query)
            return [label for heading, rows in window.groups if heading.get_visible()
                    for row, label, _ in rows if row.get_visible()]

        self.assertEqual(matches('CTRL+Shift+S'), ['save as'])
        self.assertEqual(matches('ctrl+s'), ['save'])
        self.assertEqual(matches('ctrl++'), ['zoom in'])
        self.assertIn('pan canvas', matches('space'))
        self.assertEqual(matches('drawing tools'), [name.lower() for name in TOOLS])
        self.assertEqual(matches('unknown command'), [])
        self.assertTrue(window.empty.get_visible())
        self.assertIn('undo', matches(''))
        self.assertFalse(window.empty.get_visible())
        window.key(window, SimpleNamespace(keyval=Gdk.KEY_Escape))
        self.assertIsNone(e.help_window)
        e.help_button.clicked()
        self.assertIsNotNone(e.help_window)

    def test_tooltips_explain_each_tool_and_its_shortcut(self):
        for name, (key, _) in TOOLS.items():
            with self.subTest(tool=name):
                tip = self.editor.tools[name].get_tooltip_text()
                title, usage = tip.split('\n', 1)
                self.assertEqual(title, f'{name} ({key})')
                self.assertTrue(usage.strip())

    def test_wheel_zoom_keeps_image_point_under_cursor_after_pan(self):
        c = self.canvas
        c.pan = (25, -10)
        ox, oy = c.origin
        event = SimpleNamespace(x=ox+12.5*c.zoom, y=oy+59.75*c.zoom)
        for direction in [Gdk.ScrollDirection.UP]*10 + [Gdk.ScrollDirection.DOWN]*10:
            event.direction = direction
            c.scroll(c, event)
            x, y = c.origin
            self.assertAlmostEqual(x+12.5*c.zoom, event.x)
            self.assertAlmostEqual(y+59.75*c.zoom, event.y)

    def test_live_adjustment_cancel_and_apply_as_one_edit(self):
        e, c = self.editor, self.canvas
        e.replace_image(Image.new('RGBA', (42, 30), (100, 120, 140, 180)))
        original = c.frame

        def drag_sliders(dialog):
            light = dialog.get_focus()
            grid = light.get_parent()
            light.set_value(30)
            light.set_value(50)
            grid.get_child_at(1, 1).set_value(0)
            deadline = time.monotonic()+2
            while c.adjustment is None and time.monotonic() < deadline:
                Gtk.main_iteration_do(False)
                time.sleep(.002)
            self.assertIsNotNone(c.adjustment)
            self.assertEqual(c.adjustment.image.getpixel((0, 0)), (58, 58, 58, 180))
            self.assertIs(c.frame, original)
            self.assertFalse(e.doc.past)
            return response

        for response in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.OK):
            with patch.object(Gtk.Dialog, 'run', drag_sliders):
                e.adjust()
            self.wait()
            self.assertIsNone(c.adjustment)
            if response == Gtk.ResponseType.CANCEL:
                self.assertIs(c.frame, original)
        self.assertEqual(c.frame.render().getpixel((0, 0)), (58, 58, 58, 180))
        self.assertEqual(len(e.doc.past), 1)
        e.history()
        self.assertIs(c.frame, original)

    def test_keyboard_zoom_uses_pointer_and_respects_zoom_limit(self):
        c = self.canvas
        ox, oy = c.origin
        anchor = ox+20*c.zoom, oy+15*c.zoom
        with patch.object(c, 'pointer_anchor', return_value=anchor):
            self.editor.key(self.editor, SimpleNamespace(keyval=Gdk.KEY_plus, state=Gdk.ModifierType.CONTROL_MASK))
            self.assertAlmostEqual(c.zoom, 1.2)
            c.scale(100)
        self.assertEqual(c.zoom, 64)
        self.assertAlmostEqual(c.origin[0]+20*c.zoom, anchor[0])
        self.assertAlmostEqual(c.origin[1]+15*c.zoom, anchor[1])

    def test_tab_preserves_selection_and_view(self):
        e, c = self.editor, self.canvas
        e.choose('Area')
        self.drag((10, 10), (20, 30))
        original = c.origin, c.zoom, c.region
        for visible in (False, True):
            e.key(e, SimpleNamespace(keyval=Gdk.KEY_Tab, state=0))
            self.assertTrue(all(control.get_visible() == visible for control in e.controls))
            self.assertEqual((c.origin, c.zoom, c.region), original)

    def test_selection_export_includes_annotations_without_saving_document(self):
        e, c = self.editor, self.canvas
        e.choose('Line')
        self.drag((5, 20), (65, 20))
        e.choose('Area')
        self.drag((10, 15), (50, 35))
        original = c.frame, e.doc.saved, c.region, list(e.doc.past)
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, 'original.png')
            e.path = source
            path = Path(folder, 'selection.png')
            with patch.object(e, 'save_target', return_value=(path, 92)):
                e.key(e, SimpleNamespace(keyval=Gdk.KEY_s, state=Gdk.ModifierType.CONTROL_MASK |
                                         Gdk.ModifierType.MOD1_MASK))
                self.wait()
            result = load(path)
            self.assertEqual(result.size, (40, 20))
            self.assertEqual(result.getpixel((8, 5)), (*c.color, 255))
            self.assertEqual(result.getpixel((0, 0)), (255, 255, 255, 255))
            self.assertEqual(e.path, source)
            self.assertEqual((c.frame, e.doc.saved, c.region, e.doc.past), original)
            with patch.object(e, 'save_target', return_value=(source, 92)), patch.object(e, 'error') as error:
                e.save_selection()
                error.assert_called_once()
            self.assertFalse(source.exists())

    def test_cut_and_paste_selected_pixels(self):
        e, c = self.editor, self.canvas
        e.choose('Area')
        self.drag((7, 8), (28, 33))
        e.copy(True)
        self.assertEqual(c.frame.render().getpixel((8, 9))[3], 0)
        e.paste()
        self.assertEqual(c.selected.bitmap.image.size, (21, 25))
        self.assertEqual(c.selected.bitmap.image.getpixel((0, 0)), (255, 255, 255, 255))

    def test_select_and_edit_eraser_blur_and_pixelate(self):
        e, c = self.editor, self.canvas
        e.choose('Rectangle')
        e.style(filled=True, color=(255, 0, 0))
        self.drag((5, 5), (40, 70))
        source = c.frame
        for tool in ('Eraser', 'Blur', 'Pixelate'):
            with self.subTest(tool=tool):
                e.choose(tool)
                self.drag((20, 15), (60, 55))
                self.assertIs(c.frame.marks[0], source.marks[0])
                self.assertIs(c.frame.base, source.base)
                e.choose('Select')
                self.drag((40, 35), (45, 40))
                self.assertEqual(c.selected.tool, tool)
                self.assertEqual(c.selected.box, (25, 20, 65, 60))
                e.style(width=10, opacity=50)
                self.assertEqual(c.selected.width, 10)
                self.assertEqual(c.selected.opacity, 50)
                self.assertNotEqual(c.frame.render().tobytes(), source.render().tobytes())
                e.delete()
                self.assertEqual(c.frame, source)

    def test_brush_effects_follow_stroke_and_rectangle_is_still_available(self):
        e, c = self.editor, self.canvas
        image = Image.new('RGBA', (100, 80), 'white')
        image.paste('black', (0, 0, 50, 80))
        for tool in ('Blur', 'Pixelate'):
            with self.subTest(tool=tool):
                e.replace_image(image)
                e.choose(tool)
                self.assertEqual(e.mode.get_active_text(), 'Brush')
                e.diameter.set_value(12)
                e.size.set_value(14)
                self.drag((20, 10), (80, 70))
                mark = c.frame.marks[0]
                self.assertEqual((mark.diameter, mark.width), (12, 14))
                self.assertTrue(mark.hit((50, 40), 0))
                self.assertFalse(mark.hit((50, 15), 0))
                result = c.frame.render()
                self.assertNotEqual(result.getpixel((50, 40)), image.getpixel((50, 40)))
                self.assertEqual(result.getpixel((50, 15)), image.getpixel((50, 15)))
                e.choose('Select')
                self.drag((50, 40), (50, 40))
                e.key(e, SimpleNamespace(keyval=Gdk.KEY_bracketright, state=0))
                self.assertEqual((c.selected.diameter, c.selected.width), (13, 14))
                e.delete()
                e.choose(tool)
                e.mode.set_active(1)
                self.drag((20, 10), (80, 70))
                self.assertEqual(c.frame.marks[0].diameter, 0)
                self.assertTrue(c.frame.marks[0].hit((50, 15), 0))

    def test_blur_brush_soft_edge_and_shift(self):
        e, c = self.editor, self.canvas
        image = Image.new('RGBA', (100, 80), 'white')
        image.paste('black', (0, 0, 50, 80))
        e.replace_image(image)
        e.choose('Blur')
        e.soft.set_active(True)
        self.drag((10, 40), (90, 43), Gdk.ModifierType.SHIFT_MASK)
        self.assertEqual(c.frame.marks[0].points, ((10, 40), (90, 40)))
        soft = c.frame.render().getpixel((49, 21))[0]
        e.select_all()
        e.soft.set_active(False)
        self.assertGreater(c.frame.render().getpixel((49, 21))[0], soft)
        self.assertGreater(soft, 0)

    def test_clipboard_copies_editable_group_and_external_png(self):
        e, c = self.editor, self.canvas
        e.choose('Rectangle')
        e.style(filled=True, color=(255, 0, 0))
        self.drag((10, 10), (30, 30))
        e.choose('Arrow')
        self.drag((10, 45), (50, 45))
        e.select_all()
        before = c.frame
        def shortcut(key):
            e.key(e, SimpleNamespace(keyval=key, state=Gdk.ModifierType.CONTROL_MASK))
        shortcut(Gdk.KEY_c)
        buf = e.clipboard.wait_for_image()
        self.assertTrue(buf.get_has_alpha())
        self.assertLess(buf.get_width(), c.frame.size[0])
        shortcut(Gdk.KEY_v)
        self.assertEqual(c.indices, {2, 3})
        self.assertEqual(c.frame.marks[2:], tuple(m.moved(12, 12) for m in before.marks))
        e.style(opacity=50)
        self.assertEqual([m.opacity for m in c.frame.marks], [100, 100, 50, 50])
        shortcut(Gdk.KEY_x)
        self.assertEqual(c.frame, before)
        shortcut(Gdk.KEY_v)
        self.assertEqual(c.frame.marks[2].opacity, 50)
        self.assertEqual(c.frame.marks[3].tool, 'Arrow')
        e.clipboard.set_image(pixbuf(Image.new('RGBA', (5, 6), 'green')))
        shortcut(Gdk.KEY_v)
        self.assertEqual(c.selected.tool, 'Pixels')
        self.assertEqual(c.selected.bitmap.image.size, (5, 6))

    def test_copy_without_selection_replaces_object_clipboard(self):
        e, c = self.editor, self.canvas
        e.choose('Blur')
        self.drag((5, 10), (60, 30))
        e.select_all()
        e.copy()
        e.paste()
        self.assertEqual(c.selected.tool, 'Blur')
        self.assertEqual(c.selected.diameter, 40)
        e.choose('Select')
        e.copy()
        e.paste()
        self.assertEqual(c.selected.tool, 'Pixels')
        self.assertEqual(c.selected.bitmap.image.size, c.frame.size)

    def test_fill_is_a_recolorable_mask_with_hit_testing(self):
        e, c = self.editor, self.canvas
        e.choose('Line')
        self.drag((50, 0), (50, 80))
        e.choose('Fill')
        e.style(color=(255, 0, 0))
        self.drag((10, 10), (10, 10))
        self.wait()
        self.assertEqual([m.tool for m in c.frame.marks], ['Line', 'Fill'])
        self.assertFalse(c.frame.marks[1].hit((60, 10), 0))
        e.choose('Select')
        self.drag((20, 20), (20, 20))
        e.style(color=(0, 0, 255))
        image = c.frame.render()
        self.assertEqual(image.getpixel((10, 10)), (0, 0, 255, 255))
        self.assertEqual(image.getpixel((60, 10)), (255, 255, 255, 255))

    def test_group_duplicate_nudge_order_and_delete_are_atomic(self):
        e, c = self.editor, self.canvas
        e.choose('Line')
        for y in (10, 30, 50):
            self.drag((10, y), (65, y))
        original = c.frame
        e.choose('Select')
        self.drag((25, 10), (25, 10))
        self.drag((25, 30), (25, 30), Gdk.ModifierType.SHIFT_MASK)
        self.assertEqual(c.indices, {0, 1})
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Page_Up, state=0))
        self.assertEqual(c.indices, {1, 2})
        self.assertEqual(c.frame.marks, (original.marks[2], *original.marks[:2]))
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_d, state=Gdk.ModifierType.CONTROL_MASK))
        self.assertEqual(c.indices, {3, 4})
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Right, state=0))
        self.assertEqual(c.frame.marks[3:], tuple(m.moved(13, 12) for m in original.marks[:2]))
        e.style(opacity=50)
        self.assertEqual([m.opacity for m in c.frame.marks], [100, 100, 100, 50, 50])
        before = c.frame
        e.delete()
        self.assertEqual(len(c.frame.marks), 3)
        e.history()
        self.assertIs(c.frame, before)

    def test_transform_chain_keeps_object_selectable_under_adjustment(self):
        e, c = self.editor, self.canvas
        e.choose('Rectangle')
        e.style(filled=True, color=(255, 0, 0))
        self.drag((10, 20), (30, 40))
        e.rotate(90)
        self.wait()
        self.assertEqual(c.frame.size, (80, 100))
        self.assertEqual(c.frame.render().getpixel((50, 20)), (255, 0, 0, 255))
        e.flip(True)
        self.wait()
        with patch.object(e, 'dimensions', return_value=((160, 200), False)):
            e.resize_image()
            self.wait()
        e.gray()
        e.choose('Select')
        self.drag((60, 40), (60, 40))
        self.assertEqual(c.selected.tool, 'Rectangle')
        self.assertEqual(c.frame.render().getpixel((60, 40)), (76, 76, 76, 255))
        e.style(color=(0, 255, 0))
        self.assertEqual(c.frame.render().getpixel((60, 40)), (150, 150, 150, 255))

    def test_select_and_resize_horizontal_arrow(self):
        e, c = self.editor, self.canvas
        e.choose('Arrow')
        self.drag((10, 10), (70, 10))
        e.choose('Select')
        self.drag((40, 10), (40, 10))
        self.drag((70, 10), (80, 30))
        self.assertEqual(c.selected.points, ((10, 10), (80, 30)))
        e.style(width=8)
        self.assertEqual(c.selected.width, 8)
        self.assertEqual(c.width, 4)

    def test_shift_draws_aligned_strokes_and_regular_shapes(self):
        e, c = self.editor, self.canvas
        for tool, end, expected in [('Line', (60, 14), (60, 10)),
                                    ('Arrow', (12, 45), (10, 45)),
                                    ('Pen', (50, 40), (45, 45)),
                                    ('Highlight', (45, 7), (45, 10)),
                                    ('Rectangle', (50, 30), (50, 50)),
                                    ('Ellipse', (30, 60), (60, 60))]:
            with self.subTest(tool=tool):
                e.choose(tool)
                self.drag((10, 10), end, Gdk.ModifierType.SHIFT_MASK)
                self.assertEqual(c.frame.marks[-1].points, ((10, 10), expected))
        e.choose('Line')
        self.drag((10, 10), (60, 14))
        self.assertEqual(c.frame.marks[-1].points[-1], (60, 14))

    def test_brush_presets_and_selected_stroke_have_independent_settings(self):
        e, c = self.editor, self.canvas
        e.choose('Pen')
        e.choose_brush('Pencil')
        e.size.set_value(7)
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_bracketright, state=0))
        e.opacity.set_value(73)
        e.choose_brush('Marker')
        e.choose_brush('Pencil')
        self.drag((20, 20), (60, 20))
        stroke = c.frame.marks[0]
        self.assertEqual((stroke.brush, stroke.width, stroke.opacity), ('Pencil', 8, 73))
        e.choose('Select')
        self.drag((40, 20), (50, 30))
        self.assertEqual(c.selected.box, (30, 30, 70, 30))
        self.drag((79, 39), (89, 39))
        self.assertEqual(c.selected.box, (30, 30, 80, 30))
        e.choose_brush('Soft brush')
        e.opacity.set_value(22)
        self.assertEqual((c.selected.brush, c.selected.opacity), ('Soft brush', 22))
        self.assertEqual(c.brush_settings['Pencil'], (8, 73))
        self.assertEqual(c.brush_settings['Soft brush'], (40, 65))
        e.history()
        e.history()
        self.assertEqual(c.frame.marks[0].brush, 'Pencil')
        self.assertEqual(c.frame.marks[0].opacity, 73)

    def test_shift_moves_object_on_one_axis_and_aligns_endpoint(self):
        e, c = self.editor, self.canvas
        e.choose('Arrow')
        self.drag((10, 10), (60, 10))
        e.choose('Select')
        self.drag((30, 10), (35, 40), Gdk.ModifierType.SHIFT_MASK)
        self.assertEqual(c.selected.points, ((10, 40), (60, 40)))
        self.drag((60, 40), (64, 44), Gdk.ModifierType.SHIFT_MASK)
        self.assertEqual(c.selected.points, ((10, 40), (64, 40)))

    def test_inline_text_apply_cancel_and_delete(self):
        e, c = self.editor, self.canvas
        e.choose('Text')
        e.style(font='Serif Bold', width=16)
        self.drag((5, 5), (95, 70))
        view = e.text_edit[3]
        self.assertIs(e.get_focus(), view)
        view.get_buffer().set_text('First\nSecond')
        self.assertFalse(e.key(e, SimpleNamespace(keyval=Gdk.KEY_c, state=Gdk.ModifierType.CONTROL_MASK)))
        self.assertIs(e.doc.saved, c.frame)
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Return, state=Gdk.ModifierType.CONTROL_MASK))
        self.assertIsNone(e.text_edit)
        self.assertEqual(c.selected.text, 'First\nSecond')
        self.assertEqual(c.selected.font, 'Serif Bold')
        saved = c.frame
        e.text(c.selected, c.index)
        e.text_edit[3].get_buffer().set_text('Cancel me')
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Escape, state=0))
        self.assertIs(c.frame, saved)
        e.text(c.selected, c.index)
        e.text_edit[3].get_buffer().set_text('')
        e.finish_text()
        self.assertFalse(c.frame.marks)
        e.history()
        self.assertIs(c.frame, saved)

    def test_text_restyle_changes_rendering_and_is_undoable(self):
        e, c = self.editor, self.canvas
        e.choose('Text')
        self.drag((4, 4), (96, 76))
        e.text_edit[3].get_buffer().set_text('ABC')
        ox, oy = c.origin
        c.press(c, SimpleNamespace(button=1, type=Gdk.EventType.BUTTON_PRESS, x=ox, y=oy))
        self.assertIsNone(e.text_edit)
        before = c.frame.render().tobytes()
        e.style(font='Monospace Bold')
        self.assertNotEqual(c.frame.render().tobytes(), before)
        self.assertEqual(c.font, 'Sans')
        e.history()
        self.assertEqual(c.frame.render().tobytes(), before)

    def test_cancel_save_as_does_not_replace_dirty_document(self):
        e, c = self.editor, self.canvas
        e.choose('Pen')
        self.drag((20, 20), (60, 60))
        frame = c.frame
        with patch.object(Gtk.MessageDialog, 'run', return_value=Gtk.ResponseType.ACCEPT), \
             patch.object(Gtk.FileChooserDialog, 'run', return_value=Gtk.ResponseType.CANCEL):
            e.after_confirm(lambda: e.replace_image(Image.new('RGBA', (1, 1))))
        self.assertIs(c.frame, frame)
        self.assertIsNot(c.frame, e.doc.saved)

    def test_crop_requires_confirmation_and_can_be_cancelled(self):
        e, c = self.editor, self.canvas
        e.choose('Crop')
        self.drag((80, 60), (20, 10))
        self.assertEqual(c.region, (20, 10, 80, 60))
        e.key(e, SimpleNamespace(keyval=Gdk.KEY_Escape, state=0))
        self.assertIsNone(c.region)
        self.assertIs(c.frame, e.doc.saved)
        self.drag((10, 10), (50, 40))
        e.crop()
        self.assertEqual(c.frame.size, (40, 30))

    def test_save_failure_then_retry_keeps_editable_marks(self):
        e, c = self.editor, self.canvas
        e.choose('Line')
        self.drag((10, 20), (70, 20))
        done = []
        with tempfile.TemporaryDirectory() as folder, patch.object(e, 'error') as error:
            e.write(Path(folder, 'bad.xyz'), lambda: done.append(True))
            self.wait()
            error.assert_called_once()
            self.assertIsNot(c.frame, e.doc.saved)
            self.assertFalse(done)
            path = Path(folder, 'good.png')
            e.write(path, lambda: done.append(True))
            self.wait()
            self.assertEqual(load(path).getpixel((30, 20)), (*c.color, 255))
            self.assertEqual(done, [True])
            self.assertIs(c.frame, e.doc.saved)
            self.assertEqual(c.frame.marks[0].tool, 'Line')
