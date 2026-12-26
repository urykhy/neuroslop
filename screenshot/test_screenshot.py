import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPSHandler

import screenshot as app
from gi.repository import GdkPixbuf


def image():
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 64, 48)
    pixbuf.fill(0x0000FFFF)
    return pixbuf


class EditorTests(unittest.TestCase):
    @unittest.skipUnless(app.Gdk.Display.get_default(), "requires a display")
    def test_close_checks_unsaved_edits_and_save_result(self):
        editor = app.Editor(image())
        editor.show_all()
        response = app.Gtk.ResponseType
        try:
            with patch.object(app.Gtk.MessageDialog, 'run') as prompt:
                self.assertFalse(editor.on_delete())
                editor.doc.change((0, 0, 24, 16), ())
                editor.doc.undo()
                self.assertFalse(editor.on_delete())
                prompt.assert_not_called()
                editor.doc.redo()
                prompt.return_value = response.CANCEL
                self.assertTrue(editor.on_delete())
                editor.new_capture()
                self.assertTrue(editor.get_visible())
                prompt.return_value = response.REJECT
                self.assertFalse(editor.on_delete())
                prompt.return_value = response.ACCEPT
                with patch.object(app.Gtk, 'FileChooserDialog') as chooser, tempfile.TemporaryDirectory() as folder:
                    dialog = chooser.return_value
                    dialog.run.return_value = response.CANCEL
                    self.assertTrue(editor.on_delete())
                    dialog.run.return_value = response.ACCEPT
                    path = Path(folder) / 'crop.png'
                    dialog.get_filename.return_value = str(path)
                    with patch.object(app, 'save_image', side_effect=OSError('full')), patch.object(editor, 'error') as error:
                        self.assertTrue(editor.on_delete())
                        error.assert_called_once()
                    self.assertNotEqual(editor.doc.state, editor.saved_state)
                    self.assertFalse(editor.on_delete())
                    self.assertEqual(editor.doc.state, editor.saved_state)
                    self.assertEqual(GdkPixbuf.Pixbuf.new_from_file(str(path)).get_width(), 24)
        finally:
            with patch.object(app.Gtk, 'main_quit'):
                editor.destroy()

    @unittest.skipUnless(app.Gdk.Display.get_default(), "requires a display")
    def test_ocr_results_icon_actions(self):
        editor = app.Editor(image())
        editor.show_all()

        def respond(dialog):
            self.assertTrue(dialog.get_style_context().has_class("screenshot-editor"))
            content = dialog.get_content_area()
            self.assertEqual(content.get_border_width(), 12)
            self.assertEqual(content.get_spacing(), 12)
            for response, label in ((app.Gtk.ResponseType.CLOSE, "Close"),
                                    (app.Gtk.ResponseType.OK, "Copy text")):
                button = dialog.get_widget_for_response(response)
                if label == "Copy text" and not text:
                    self.assertIsNone(button)
                    continue
                self.assertIsInstance(button.get_image(), app.Gtk.Image)
                self.assertFalse(button.get_label())
                self.assertEqual(button.get_tooltip_text(), label)
                self.assertEqual(button.get_accessible().get_name(), label)
                self.assertEqual(button.get_parent().get_spacing(), 12)
            if text:
                view = dialog.get_focus()
                self.assertIsInstance(view, app.Gtk.TextView)
                self.assertFalse(view.get_editable())
                buffer = view.get_buffer()
                self.assertEqual(buffer.get_text(*buffer.get_bounds(), False), text)
                return app.Gtk.ResponseType.OK
            return app.Gtk.ResponseType.CLOSE

        try:
            for text in ("Recognized text\nSecond line", ""):
                with self.subTest(text=text), patch.object(app.Gtk.Dialog, "run", respond), \
                        patch.object(app.Gtk.Clipboard, "get") as clipboard:
                    editor.ocr_done(editor.doc, text, None)
                    if text:
                        clipboard.return_value.set_text.assert_called_once_with(text, -1)
                        clipboard.return_value.store.assert_called_once()
                    else:
                        clipboard.assert_not_called()
        finally:
            with patch.object(app.Gtk, "main_quit"):
                editor.destroy()

    @unittest.skipUnless(isinstance(app.Gdk.Display.get_default(), app.GdkX11.X11Display), "requires X11")
    def test_ocr_drag_extracts_region_without_changing_cropped_document(self):
        editor = app.Editor(image())
        line = app.Mark("Pen", ((14, 17), (25, 17)), (1, 0, 0), 4)
        editor.doc.change((10, 8, 40, 30), (line,))
        state = editor.doc.state
        history = editor.doc.past[:]
        editor.show_all()
        try:
            self.assertFalse(editor.ocr_properties.get_visible())
            self.assertTrue(editor.key(editor, SimpleNamespace(keyval=app.Gdk.KEY_o, state=0)))
            self.assertEqual(editor.tool, "OCR")
            self.assertTrue(editor.ocr_properties.get_visible())
            self.assertEqual(editor.ocr_language.get_active_id(), "eng+rus")
            self.assertTrue(editor.ocr_language.set_active_id("rus"))
            start = SimpleNamespace(button=1, x=3, y=6, type=app.Gdk.EventType.BUTTON_PRESS)
            end = SimpleNamespace(button=1, x=16, y=14)
            with patch.object(app.threading, "Thread") as thread:
                editor.press(editor.area, start)
                editor.release(editor.area, start)
                thread.assert_not_called()
                editor.press(editor.area, start)
                editor.release(editor.area, end)
                thread.return_value.start.assert_called_once()
                document, png, language = thread.call_args.kwargs["args"]
            self.assertIs(document, editor.doc)
            self.assertEqual(language, "rus")
            surface = app.cairo.ImageSurface.create_from_png(io.BytesIO(png))
            self.assertEqual((surface.get_width(), surface.get_height()), (13, 8))
            region = app.Gdk.pixbuf_get_from_surface(surface, 0, 0, 13, 8)
            self.assertEqual(region.get_pixels()[:3], b"\x00\x00\xff")
            offset = 3 * region.get_rowstride() + 4 * region.get_n_channels()
            self.assertEqual(region.get_pixels()[offset:offset + 3], b"\xff\x00\x00")
            self.assertEqual(editor.doc.state, state)
            self.assertEqual(editor.doc.past, history)
        finally:
            with patch.object(app.Gtk, "main_quit"):
                editor.destroy()

    def test_crop_and_history_keep_marks_in_original_coordinates(self):
        doc = app.Document(image())
        line = app.Mark("Pen", ((0, 20), (30, 20)), (1, 0, 0), 6)
        doc.change(doc.bounds, (line,))
        doc.change((10, 10, 40, 30), doc.marks)
        doc.undo()
        self.assertEqual(doc.bounds, (0, 0, 64, 48))
        self.assertEqual(doc.marks, (line,))
        doc.redo()
        self.assertEqual(doc.bounds, (10, 10, 40, 30))

        with tempfile.TemporaryDirectory() as directory:
            for suffix in (".png", ".jpg", ".jpeg"):
                path = Path(directory) / ("capture" + suffix)
                app.save_image(doc, path)
                result = GdkPixbuf.Pixbuf.new_from_file(str(path))
                self.assertEqual((result.get_width(), result.get_height()), (40, 30))
                if suffix == ".png":
                    pixels = result.get_pixels()
                    offset = 10 * result.get_rowstride() + 10 * result.get_n_channels()
                    self.assertEqual(pixels[offset:offset + 3], b"\xff\x00\x00")
                    self.assertEqual(pixels[:3], b"\x00\x00\xff")
            with self.assertRaises(ValueError):
                app.save_image(doc, Path(directory) / "capture.gif")

    @unittest.skipUnless(isinstance(app.Gdk.Display.get_default(), app.GdkX11.X11Display), "requires X11")
    def test_capture_region_then_crop_in_editor(self):
        failures = []

        def drag(window, start, end):
            window.press(window.area, SimpleNamespace(button=1, x=start[0], y=start[1],
                                                       type=app.Gdk.EventType.BUTTON_PRESS))
            window.release(window.area, SimpleNamespace(button=1, x=end[0], y=end[1]))

        def interact():
            try:
                selector = next(w for w in app.Gtk.Window.list_toplevels() if isinstance(w, app.Selector))
                drag(selector, (90, 75), (20, 15))
                self.assertEqual(selector.pixel_bounds(), (20, 15, 70, 60))
                drag(selector, (40, 35), (70, 55))
                self.assertEqual(selector.pixel_bounds(), (50, 35, 70, 60))
                drag(selector, (70, 55), (-20, -20))
                self.assertEqual(selector.pixel_bounds(), (0, 0, 70, 60))
                # Resize the bottom-right corner, then the left edge only.
                drag(selector, (70, 60), (95, 74))
                self.assertEqual(selector.pixel_bounds(), (0, 0, 95, 74))
                drag(selector, (0, 35), (12, 45))
                self.assertEqual(selector.pixel_bounds(), (12, 0, 83, 74))
                # Don't let an edge cross its opposite edge or leave the screen.
                drag(selector, (95, 35), (0, 35))
                self.assertEqual(selector.pixel_bounds(), (12, 0, 1, 74))
                drag(selector, (13, 35), (125, 35))
                self.assertEqual(selector.pixel_bounds(), (12, 0, 113, 74))
                selector.key(selector, SimpleNamespace(keyval=app.Gdk.KEY_Return))
                editor = next(w for w in app.Gtk.Window.list_toplevels() if isinstance(w, app.Editor))
                self.assertEqual(editor.doc.bounds, (0, 0, 113, 74))
                self.assertEqual(editor.width.get_active_id(), "4")
                editor.tool_buttons["Crop"].set_active(True)
                drag(editor, (4, 8), (34, 28))
                self.assertEqual(editor.doc.bounds, (4, 8, 30, 20))
                editor.destroy()
            except Exception as exc:
                failures.append(exc)
                app.Gtk.main_quit()
            return False

        app.GLib.timeout_add(100, interact)
        self.assertEqual(app.main(), 0)
        if failures:
            raise failures[0]

    @unittest.skipUnless(isinstance(app.Gdk.Display.get_default(), app.GdkX11.X11Display), "requires X11")
    def test_new_capture_hides_editor_and_restores_it_on_cancel(self):
        editor = app.Editor(image())
        editor.show_all()
        original = editor.doc
        self.assertEqual(editor.delay.get_active_id(), "3")
        with patch.object(app.GLib, "timeout_add") as timer:
            editor.new_capture()
            timer.assert_called_once_with(3000, editor.delayed_capture)
        self.assertFalse(editor.get_visible())
        editor.delayed_capture()
        selector = next(w for w in app.Gtk.Window.list_toplevels() if isinstance(w, app.Selector))
        selector.key(selector, SimpleNamespace(keyval=app.Gdk.KEY_Escape))
        self.assertTrue(editor.get_visible())
        self.assertIs(editor.doc, original)

        editor.hide()
        editor.delayed_capture()
        selector = next(w for w in app.Gtk.Window.list_toplevels() if isinstance(w, app.Selector))
        selector.bounds = (15, 10, 25, 30)
        selector.capture()
        self.assertTrue(editor.get_visible())
        self.assertEqual(editor.doc.bounds, (0, 0, 25, 30))
        with patch.object(app.Gtk, "main_quit"):
            editor.destroy()

    @unittest.skipUnless(isinstance(app.Gdk.Display.get_default(), app.GdkX11.X11Display), "requires X11")
    def test_centered_canvas_and_inline_resizable_text(self):
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 320, 240)
        pixbuf.fill(0x0000FFFF)
        editor = app.Editor(pixbuf)
        editor.show_all()
        try:
            viewport = editor.canvas.get_parent()
            x, y = editor.canvas.translate_coordinates(viewport, 0, 0)
            self.assertAlmostEqual(x, (viewport.get_allocated_width() - 320) / 2, delta=1)
            self.assertAlmostEqual(y, (viewport.get_allocated_height() - 240) / 2, delta=1)
            editor.tool_buttons["Text"].set_active(True)

            def drag(x1, y1, x2, y2):
                editor.press(editor.area, SimpleNamespace(button=1, x=x1, y=y1,
                                                             type=app.Gdk.EventType.BUTTON_PRESS))
                editor.release(editor.area, SimpleNamespace(button=1, x=x2, y=y2))

            drag(10, 10, 100, 120)
            _, _, holder, view = editor.text_edit
            self.assertIs(holder.get_parent(), editor.canvas)
            view.get_buffer().set_text("one two three four five")
            editor.press(editor.area, SimpleNamespace(button=1, x=250, y=180,
                                                         type=app.Gdk.EventType.BUTTON_PRESS))
            self.assertIsNone(editor.text_edit)
            self.assertFalse(editor.points)
            mark, = editor.doc.marks
            self.assertEqual(mark.points, ((10, 10), (100, 120)))
            self.assertEqual(mark.text, "one two three four five")
            drag(98, 118, 228, 118)
            resized, = editor.doc.marks
            self.assertEqual(resized.points, ((10, 10), (230, 120)))
            self.assertEqual(resized.text, mark.text)
            editor.history(False)
            self.assertEqual(editor.doc.marks, (mark,))
            editor.start_text(mark, 0)
            editor.text_edit[-1].get_buffer().set_text("discard this")
            editor.finish_text(commit=False)
            self.assertEqual(editor.doc.marks, (mark,))
            narrow = editor.doc.render()
            editor.doc.change(editor.doc.bounds, (resized,))
            wide = editor.doc.render()
            # Narrowing the box puts ink on later lines, not merely behind a clip.
            offset = 60 * narrow.get_stride()
            self.assertNotEqual(bytes(narrow.get_data()[offset:]), bytes(wide.get_data()[offset:]))
        finally:
            with patch.object(app.Gtk, "main_quit"):
                editor.destroy()

    @unittest.skipUnless(isinstance(app.Gdk.Display.get_default(), app.GdkX11.X11Display), "requires X11")
    def test_select_moves_and_resizes_drawings_and_text_with_undo(self):
        editor = app.Editor(image())
        line = app.Mark("Pen", ((9, 12), (16, 16), (22, 12)), (1, 0, 0), 2)
        text = app.Mark("Text", ((30, 12), (60, 33)), (1, 1, 1), 2, "Hi")
        bounds = (5, 6, 59, 42)
        editor.doc.change(bounds, (line, text))
        editor.show_all()
        try:
            editor.key(editor, SimpleNamespace(keyval=app.Gdk.KEY_v, state=0))
            self.assertEqual(editor.tool, "Select")

            def mouse(x, y):
                # The editor's events are relative to the cropped canvas.
                return SimpleNamespace(button=1, x=x - bounds[0], y=y - bounds[1],
                                       type=app.Gdk.EventType.BUTTON_PRESS)

            editor.press(editor.area, mouse(16, 16))
            editor.motion(editor.area, mouse(20, 23))
            self.assertEqual(editor.transformed_object().points, ((13, 19), (20, 23), (26, 19)))
            self.assertEqual(editor.doc.marks, (line, text))  # preview only until release
            editor.release(editor.area, mouse(20, 23))
            moved_line = editor.doc.marks[0]
            self.assertEqual(moved_line.points, ((13, 19), (20, 23), (26, 19)))
            _, (right, bottom) = editor.object_frame(moved_line)
            editor.press(editor.area, mouse(right, bottom))
            editor.release(editor.area, mouse(right + 13, bottom + 4))
            resized_line = editor.doc.marks[0]
            self.assertEqual(resized_line.points, ((13, 19), (27, 27), (39, 19)))
            self.assertEqual(resized_line.width, moved_line.width)
            editor.history(False)

            editor.press(editor.area, mouse(40, 20))
            editor.release(editor.area, mouse(38, 28))
            moved_text = editor.doc.marks[1]
            self.assertEqual(moved_text.points, ((28, 20), (58, 41)))
            self.assertEqual(moved_text.text, "Hi")

            editor.history(False)
            self.assertEqual(editor.doc.marks, (moved_line, text))
            editor.history(True)
            self.assertEqual(editor.doc.marks, (moved_line, moved_text))

            editor.press(editor.area, mouse(45, 28))
            editor.release(editor.area, mouse(45, 28))
            (left, top), _ = editor.object_frame(moved_text)
            editor.press(editor.area, mouse(left, top))
            editor.release(editor.area, mouse(left - 8, top - 4))
            resized_text = editor.doc.marks[1]
            self.assertEqual(resized_text.points, ((20, 16), (58, 41)))
            self.assertEqual(resized_text.text_size, moved_text.text_size)
            self.assertEqual(resized_text.text, "Hi")
            editor.history(False)
            self.assertEqual(editor.doc.marks, (moved_line, moved_text))
        finally:
            with patch.object(app.Gtk, "main_quit"):
                editor.destroy()

    @unittest.skipUnless(isinstance(app.Gdk.Display.get_default(), app.GdkX11.X11Display), "requires X11")
    def test_delete_selected_annotation_is_undoable(self):
        editor = app.Editor(image())
        line = app.Mark("Pen", ((9, 12), (22, 12)), (1, 0, 0), 2)
        text = app.Mark("Text", ((30, 12), (60, 33)), (1, 1, 1), 2, "Hi")
        bounds = editor.doc.bounds
        editor.doc.change(bounds, (line, text))
        editor.show_all()
        try:
            delete = SimpleNamespace(keyval=app.Gdk.KEY_Delete, state=0)
            editor.tool_buttons["Select"].set_active(True)
            self.assertFalse(editor.key(editor, delete))

            click = SimpleNamespace(button=1, x=15, y=12, type=app.Gdk.EventType.BUTTON_PRESS)
            editor.press(editor.area, click)
            editor.release(editor.area, click)
            self.assertTrue(editor.key(editor, delete))
            self.assertEqual(editor.doc.state, (bounds, (text,)))
            self.assertIsNone(editor.object_selected)
            self.assertFalse(editor.annotation_properties.get_sensitive())
            self.assertFalse(editor.key(editor, delete))

            editor.history(False)
            self.assertEqual(editor.doc.state, (bounds, (line, text)))
            editor.history(True)
            self.assertEqual(editor.doc.state, (bounds, (text,)))

            editor.tool_buttons["Text"].set_active(True)
            editor.start_text(text, 0)
            self.assertFalse(editor.key(editor, delete))  # Leave Delete to the text widget.
            self.assertEqual(editor.doc.state, (bounds, (text,)))
        finally:
            with patch.object(app.Gtk, "main_quit"):
                editor.destroy()

    @unittest.skipUnless(isinstance(app.Gdk.Display.get_default(), app.GdkX11.X11Display), "requires X11")
    def test_editor_fits_capture_and_caps_size_to_monitor(self):
        def capture(width, height):
            return GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, width, height)

        editor = app.Editor(capture(600, 320))
        editor.show_all()
        try:
            display = editor.get_display()
            workarea = display.get_monitor_at_window(editor.get_window()).get_workarea()
            width, height = editor.get_size()
            self.assertGreaterEqual(width, 600)
            self.assertGreaterEqual(height, 320)
            self.assertEqual(editor.area.get_allocated_width(), 600)
            self.assertEqual(editor.area.get_allocated_height(), 320)

            editor.hide()
            editor.replace_image(capture(workarea.width + 80, workarea.height + 80))
            loop = app.GLib.MainLoop()
            app.GLib.timeout_add(60, lambda: loop.quit() or False)
            loop.run()
            width, height = editor.get_size()
            self.assertLessEqual(width, workarea.width)
            self.assertLessEqual(height, workarea.height)
            self.assertGreater(width, 600)
            self.assertGreater(height, 320)
            scroll = editor.canvas.get_parent().get_parent()
            for adjustment in (scroll.get_hadjustment(), scroll.get_vadjustment()):
                self.assertGreater(adjustment.get_upper(), adjustment.get_page_size())
        finally:
            with patch.object(app.Gtk, "main_quit"):
                editor.destroy()

    @unittest.skipUnless(isinstance(app.Gdk.Display.get_default(), app.GdkX11.X11Display), "requires X11")
    def test_select_edits_color_and_size_without_changing_drawing_defaults(self):
        editor = app.Editor(image())
        editor.show_all()
        try:
            editor.width.set_active_id("6")
            defaults = editor.annotation_style()
            text = app.Mark("Text", ((8, 8), (56, 38)), (0, 0, 1), 5, "Hello")
            editor.doc.change(editor.doc.bounds, (text,))
            editor.tool_buttons["Select"].set_active(True)
            self.assertTrue(editor.annotation_properties.get_visible())
            self.assertFalse(editor.annotation_properties.get_sensitive())

            click = SimpleNamespace(button=1, x=20, y=18, type=app.Gdk.EventType.BUTTON_PRESS)
            editor.press(editor.area, click)
            editor.release(editor.area, click)
            self.assertTrue(editor.annotation_properties.get_sensitive())
            self.assertEqual(editor.annotation_style(), (text.color, text.width))

            editor.color.set_rgba(app.Gdk.RGBA(0, 0.5, 0, 1))
            editor.color.emit("color-set")
            editor.width.set_active_id("8")
            changed, = editor.doc.marks
            self.assertEqual(changed.color, (0, 0.5, 0))
            self.assertEqual(changed.text_size, 40)
            self.assertEqual(changed.points, text.points)

            editor.history(False)
            self.assertEqual(editor.width.get_active_id(), "5")
            editor.history(False)
            self.assertEqual(editor.doc.marks, (text,))
            self.assertEqual(editor.annotation_style(), (text.color, text.width))

            editor.tool_buttons["Pen"].set_active(True)
            self.assertEqual(editor.annotation_style(), defaults)
        finally:
            with patch.object(app.Gtk, "main_quit"):
                editor.destroy()

    @unittest.skipUnless(isinstance(app.Gdk.Display.get_default(), app.GdkX11.X11Display), "requires X11")
    def test_copy_puts_flattened_crop_on_clipboard(self):
        editor = app.Editor(image())
        editor.show_all()
        clipboard = app.Gtk.Clipboard.get(app.Gdk.SELECTION_CLIPBOARD)
        try:
            line = app.Mark("Pen", ((0, 20), (30, 20)), (1, 0, 0), 6)
            editor.doc.change((10, 10, 40, 30), (line,))
            event = SimpleNamespace(keyval=app.Gdk.KEY_c, state=app.Gdk.ModifierType.CONTROL_MASK)
            self.assertTrue(editor.key(editor, event))
            copied = clipboard.wait_for_image()
            self.assertIsNotNone(copied)
            self.assertEqual((copied.get_width(), copied.get_height()), (40, 30))
            offset = 10 * copied.get_rowstride() + 10 * copied.get_n_channels()
            self.assertEqual(copied.get_pixels()[offset:offset + 3], b"\xff\x00\x00")
        finally:
            clipboard.clear()
            with patch.object(app.Gtk, "main_quit"):
                editor.destroy()


class OCRTests(unittest.TestCase):
    @patch.object(app.subprocess, "run")
    def test_recognize_text_uses_local_tesseract(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b"First line\nSecond line\n\x0c", b"")
        self.assertEqual(app.recognize_text(b"png", "eng"), "First line\nSecond line")
        run.assert_called_once_with(["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6"],
                                    input=b"png", capture_output=True, timeout=30)

    @patch.object(app.subprocess, "run")
    def test_recognize_russian_text(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "Привет, мир!\n".encode("utf-8"), b"")
        self.assertEqual(app.recognize_text(b"png", "rus"), "Привет, мир!")
        run.assert_called_once_with(["tesseract", "stdin", "stdout", "-l", "rus", "--psm", "6"],
                                    input=b"png", capture_output=True, timeout=30)

    @patch.object(app.subprocess, "run")
    def test_missing_russian_data_explains_how_to_install_it(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, b"", b"Failed loading language 'rus'")
        with self.assertRaisesRegex(OSError, "apt install tesseract-ocr-rus"):
            app.recognize_text(b"png", "rus")

    @patch.object(app.subprocess, "run")
    def test_default_ocr_uses_both_languages(self, run):
        mixed = "Status: Сохранение завершено"
        run.return_value = subprocess.CompletedProcess([], 0, mixed.encode("utf-8"), b"")
        self.assertEqual(app.recognize_text(b"png"), mixed)
        run.assert_called_once_with(["tesseract", "stdin", "stdout", "-l", "eng+rus", "--psm", "6"],
                                    input=b"png", capture_output=True, timeout=30)

    @patch.object(app.subprocess, "run")
    def test_default_ocr_does_not_silently_fall_back_to_english(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b"Partial result", b"Failed loading language 'rus'")
        with self.assertRaisesRegex(OSError, "apt install tesseract-ocr-rus"):
            app.recognize_text(b"png")

    @patch.object(app.subprocess, "run", side_effect=FileNotFoundError)
    def test_missing_tesseract_explains_how_to_install_it(self, _run):
        with self.assertRaisesRegex(OSError, "apt install tesseract-ocr tesseract-ocr-eng"):
            app.recognize_text(b"png", "eng")


class UploadTests(unittest.TestCase):
    @patch.object(app, "open_upload")
    def test_anonymous_multipart_request(self, open_url):
        link = "https://tmpfiles.org/ABC123/screenshot.png"
        open_url.return_value = io.BytesIO(json.dumps({"status": "success", "data": {"url": link}}).encode())
        self.assertEqual(app.upload_png(b"test-image-bytes"), link)
        request = open_url.call_args.args[0]
        self.assertEqual(request.full_url, app.UPLOAD_API)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Accept"), "application/json")
        self.assertIn(b'name="expire"\r\n\r\n86400\r\n', request.data)
        self.assertIn(b'name="file"; filename="screenshot.png"', request.data)
        self.assertIn(b"\r\n\r\ntest-image-bytes\r\n", request.data)

    @patch.object(app, "open_upload")
    def test_invalid_response(self, open_url):
        unsafe_url = b'{"status":"success","data":{"url":"https://tmpfiles.org.example.org/ABC/image.png"}}'
        for reply in (b"Not allowed", unsafe_url, b'{"status":"error"}', b"x" * 4097):
            open_url.return_value = io.BytesIO(reply)
            with self.assertRaises(ValueError):
                app.upload_png(b"image")

    @patch.object(app, "open_upload")
    def test_server_error_explains_that_no_link_was_returned(self, open_url):
        open_url.side_effect = HTTPError(app.UPLOAD_API, 500, "Internal Server Error", {}, io.BytesIO())
        with self.assertRaisesRegex(OSError, r"tmpfiles\.org.*HTTP 500.*did not provide a link"):
            app.upload_png(b"image")
        self.assertEqual(open_url.call_count, 1)

    def test_https_upload_proxy_selection(self):
        cases = (
            ({"http_proxy": "http://proxy.test:3128"}, "proxy.test:3128", app.UPLOAD_HOST),
            ({"HTTP_PROXY": "http://proxy.test:3128"}, "proxy.test:3128", app.UPLOAD_HOST),
            ({"http_proxy": "http://proxy.test:3128", "HTTPS_PROXY": "http://secure-proxy.test:8080"},
             "secure-proxy.test:8080", app.UPLOAD_HOST),
            ({"http_proxy": "http://proxy.test:3128", "NO_PROXY": app.UPLOAD_HOST}, app.UPLOAD_HOST, None),
            ({}, app.UPLOAD_HOST, None),
        )
        for env, host, tunnel in cases:
            with self.subTest(env=env), patch.dict("os.environ", env, clear=True):
                with patch.object(HTTPSHandler, "https_open", autospec=True,
                                  side_effect=ConnectionAbortedError) as https_open:
                    # Intercept the request after urllib has chosen the proxy, but before any network I/O.
                    request = app.Request(app.UPLOAD_API, data=b"image")
                    with self.assertRaises(ConnectionAbortedError):
                        app.open_upload(request, timeout=30)
                    sent = https_open.call_args.args[1]
                    self.assertEqual(sent.host, host)
                    self.assertEqual(sent._tunnel_host, tunnel)
                    self.assertEqual(sent.type, "https")


if __name__ == "__main__":
    unittest.main()
