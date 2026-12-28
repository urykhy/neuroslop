import os
import json
from io import BytesIO
import sqlite3
import sys
from concurrent.futures import CancelledError, Future
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

from PIL import Image
import cairo

import background
import geography
import images
import indexing
import sphere
from crop import CropArea
from playback import frames
from viewer import Gdk, GdkPixbuf, GLib, Gtk, RecentImages, SearchGrid, Viewer, grid_photo, panels, preload_indices
from gi.repository import Gio


class ImageTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        settings = patch.multiple(images, CACHE=self.root / 'cache', CONFIG=self.root / 'config')
        settings.start()
        self.addCleanup(settings.stop)
        places = patch.object(geography, 'DATABASE', self.root / 'data/geography.db')
        places.start()
        self.addCleanup(places.stop)
        self.photo = self.root / 'a.png'
        Image.new('RGB', (400, 200), 'blue').save(self.photo)

    def test_thumbnail_reuse_and_invalidation(self):
        item, = images.scan(self.root)
        thumb = images.decode(item, None)
        self.assertEqual(thumb[:2], (384, 192))
        with patch.object(Image, 'open', wraps=Image.open) as opened:
            self.assertEqual(images.decode(item, None), thumb)
            self.assertEqual(opened.call_args.args[0].parent, images.CACHE)
        Image.new('RGB', (30, 60), 'red').save(self.photo)
        item, = images.scan(self.root)
        self.assertEqual(images.decode(item, None)[:2], (30, 60))

    def test_preload_respects_short_search_rows_and_folder_boundary(self):
        items = [(self.root / folder / str(i),) for i, folder in enumerate('aabccccdefff')]
        grid = SearchGrid(items, 3, 160)
        # Visible row is the first three c photos, followed by a single c.
        self.assertEqual(list(preload_indices(2, 3, 1, 3, len(items), grid)), [6, 2, 7, 8])
        self.assertEqual(list(preload_indices(2, 3, -1, 3, len(items), grid)), [2, 6, 0, 1])
        self.assertEqual(list(preload_indices(-4, -2, 1, 3, 7, None)), [0, 1, 2])
        self.assertEqual(list(preload_indices(0, 2, 1, 3, 7, None)), [6])

    def test_scroll_reverses_preloading_and_keeps_visible_photos_first(self):
        for i in range(120):
            os.link(self.photo, self.root / f'photo-{i}.png')
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: window.wanted and window.grid_pos == 0)
        cols = window.cols
        rows = (window.canvas.get_allocated_height() + window.row - 1) // window.row
        for first, direction in ((6, 1), (5, -1)):
            pos = first * window.row
            window.offset.set_value(pos)
            self.wait(lambda: window.grid_pos == pos)
            last = first + rows
            ahead = [last, first - 1, last + 1, last + 2]
            behind = [first - 1, last, first - 2, first - 3]
            order = list(range(first, last)) + (ahead if direction == 1 else behind)
            expected = [(item, None) for row in order for item in window.items[row * cols:(row + 1) * cols]]
            self.assertEqual(window.wanted, expected)
            self.assertEqual(set(window.tile_sizes), set(expected))

    @unittest.skipUnless(sys.platform == 'linux', 'per-thread nice is Linux-specific')
    def test_only_thumbnail_workers_run_at_lower_priority(self):
        def priority():
            return os.getpriority(os.PRIO_PROCESS, 0)

        original = priority()
        observed = {}
        decode = images.decode

        def record(item, bounds):
            observed[bounds is None] = priority()
            return decode(item, bounds)

        with patch.object(images, 'decode', record):
            window = Viewer(self.root)
            self.addCleanup(window.destroy)
            self.wait(lambda: window.tiles and not window.pending)
            window.open(self.photo)
            self.wait(lambda: window.view and not window.pending and False in observed)
        self.assertEqual(observed[True], max(5, original))
        self.assertEqual(observed[False], original)
        self.assertEqual(priority(), original)

    def test_grid_refills_from_latest_viewport_without_a_redraw(self):
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: window.loaded and not window.pending)
        keys = [((self.root / f'{i}.png', 0, 0), None) for i in range(7)]
        with patch.object(window, 'submit') as submit:
            window.load_visible(keys[:5])
            self.assertEqual(window.pending, set(keys[:4]))
            window.load_visible(keys[5:])  # Scroll while all four workers are busy.
            result = Future()
            result.set_result((GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 1, 1), None))
            submit.call_args_list[0].args[1](result)
            self.assertEqual(window.pending, {*keys[1:4], keys[5]})
            self.assertNotIn(keys[0], window.loaded)
            submit.call_args_list[4].args[1](result)
            self.assertEqual(window.pending, {*keys[1:4], keys[6]})
            self.assertIn(keys[5], window.loaded)

    def test_grid_reuses_tiles_and_resizes_without_decoding_again(self):
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: window.tiles and not window.pending)
        key, = window.tiles
        tile = window.tiles[key]
        photo = window.loaded[key]
        with patch.object(images, 'decode', wraps=images.decode) as decode:
            window.load_visible([])
            self.assertEqual(window.thumbs.size, photo.get_byte_length() + tile.get_stride() * tile.get_height())
            window.load_visible([key])
            self.assertIs(window.tiles[key], tile)
            self.assertFalse(window.pending)
            self.assertEqual(window.thumbs.size, 0)
            window.resize(window.get_size().width + 23, window.get_size().height)
            self.wait(lambda: key in window.tiles and window.tiles[key] is not tile)
            resized = window.tiles[key]
            self.assertIs(window.loaded[key], photo)
            self.assertEqual(resized.get_width(), (window.cells[key][2] - 2) * window.canvas.get_scale_factor())
            decode.assert_not_called()

    def test_grid_rejects_stale_tile_and_damages_current_cell(self):
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: window.tiles and not window.pending)
        key, = window.tiles
        del window.tiles[key]
        with patch.object(window, 'submit') as submit, patch.object(window.canvas, 'queue_draw_area') as damage:
            window.fill_workers()
            job, done = submit.call_args.args
            window.cells[key] = (20, 30, 182, 160)
            window.tile_sizes[key] = (180, 158, 2)
            stale = Future()
            stale.set_result(job())
            done(stale)
            self.assertNotIn(key, window.tiles)
            self.assertEqual(submit.call_count, 2)
            job, done = submit.call_args.args
            current = Future()
            current.set_result(job())
            damage.reset_mock()
            done(current)
            damage.assert_called_once_with(20, 30, 182, 160)
            self.assertEqual(window.tiles[key].get_width(), 360)
            self.assertFalse(window.pending)

    def test_grid_thumbnail_upgrades_old_cache_and_respects_orientation(self):
        item, = images.scan(self.root)
        images.decode(item, None)
        cached, = images.CACHE.glob('*.png')
        Image.new('RGBA', (192, 96)).save(cached)
        self.assertEqual(images.decode(item, None)[:2], (384, 192))
        with Image.open(cached) as refreshed:
            self.assertEqual(refreshed.size, (384, 192))
        exif = Image.Exif()
        exif[274] = 6
        Image.new('RGB', (1200, 800)).save(self.root / 'portrait.jpg', exif=exif)
        portrait = images.scan(self.root)[1]
        self.assertEqual(images.decode(portrait, None)[:2], (256, 384))
        self.assertEqual(images.thumbnail_bounds(8000, 1000), (512, 64))

    def test_folder_collage_uses_up_to_three_readable_photos(self):
        album = self.root / 'album'
        album.mkdir()
        (album / 'broken.png').write_bytes(b'bad image')
        preview = images.FolderPreview(album)
        self.assertIsNone(preview.render())
        colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
        for i, color in enumerate(colors):
            Image.new('RGB', (40, 60), color).save(album / f'{i}.png')
            w, h, data = preview.render()
            collage = Image.frombytes('RGBA', (w, h), data)
            used = {pixel[:3] for count, pixel in collage.getcolors() if pixel[3]}
            self.assertEqual(len(used), min(i + 1, 3))
            self.assertTrue(used.issubset(colors))

    def test_folder_tiles_and_tree_arrows(self):
        leaf = self.root / 'Photos'
        leaf.mkdir()
        self.photo.rename(leaf / 'a.png')
        (self.root / 'Empty' / 'Also empty').mkdir(parents=True)
        (leaf / 'loop').symlink_to(self.root, target_is_directory=True)
        nested = self.root / 'Trips' / 'Alps'
        nested.mkdir(parents=True)
        Image.new('RGB', (12, 12), 'red').save(nested / 'peak.jpg')
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy and len(window.loaded) == 2)
        tree = window.side.tree
        model = tree.get_model()
        self.assertEqual(len(model), 1)
        self.assertEqual(model[0][1], str(self.root))
        self.wait(lambda: model.iter_has_child(model['0:1'].iter))
        self.assertFalse(model.iter_has_child(model['0:0'].iter))
        self.assertEqual([f.path for f in window.folders], [leaf, nested.parent])
        self.assertTrue(window.loaded[(window.folders[1], None)])
        self.assertFalse(window.items)
        self.assertFalse(window.selected)
        (leaf / 'new').mkdir()
        Image.new('RGB', (3, 5)).save(leaf / 'new' / 'photo.png')
        window.refresh()
        self.wait(lambda: not window.busy and model.iter_has_child(model['0:0'].iter))
        (leaf / 'new' / 'photo.png').unlink()
        window.refresh()
        self.wait(lambda: not window.busy and not model.iter_has_child(model['0:0'].iter))
        window.select_folder(1)
        window.mode(True)
        self.wait(lambda: not window.busy)
        self.assertEqual(window.folder, nested.parent)
        self.assertEqual(window.title.get_text(), f'{self.root.name} / Trips')
        self.assertEqual(window.folders[0].path, nested)
        self.assertIs(tree.get_model(), model)
        self.assertTrue(tree.row_expanded(model[0].path))

    def test_recent_images_evict_least_recent_by_bytes(self):
        photo = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 8, 8)
        cache = RecentImages(2 * photo.get_byte_length())
        cache.put('first', photo)
        cache.put('second', photo)
        cache.put('first', cache.take('first'))
        cache.put('third', photo)
        self.assertIsNone(cache.take('second'))
        self.assertIs(cache.take('first'), photo)
        self.assertIs(cache.take('third'), photo)
        self.assertEqual(cache.size, 0)

    def test_cache_usage_measures_disk_only_on_request(self):
        self.assertEqual(images.thumbnail_usage(), (0, 0))
        with patch.object(images, 'thumbnail_usage', wraps=images.thumbnail_usage) as measure:
            window = Viewer(self.root)
            self.addCleanup(window.destroy)
            usage = window.cache_usage
            self.wait(lambda: window.loaded and not usage.pending)
            thumb, = window.loaded.values()
            tile, = window.tiles.values()
            active = thumb.get_byte_length() + tile.get_stride() * tile.get_height()
            expected = GLib.format_size_full(active, GLib.FormatSizeFlags.IEC_UNITS)
            self.assertIn(expected, usage.get_label())
            measure.assert_not_called()
            cached, = images.CACHE.glob('*.png')
            (images.CACHE / 'tmp').write_bytes(b'unfinished')
            (images.CACHE / 'link.png').symlink_to(self.photo)
            usage.set_active(True)
            self.wait(lambda: '1 file' in usage.values[4].get_text())
            measure.assert_called_once()
            disk = GLib.format_size_full(cached.stat().st_size, GLib.FormatSizeFlags.IEC_UNITS)
            self.assertIn(disk, usage.values[4].get_text())
            index_size = (images.CACHE / 'index.db').stat().st_size
            self.assertEqual(usage.values[5].get_text(), GLib.format_size_full(index_size, GLib.FormatSizeFlags.IEC_UNITS))
            usage.set_active(False)

    def test_revisit_without_decoding_again(self):
        images.save_setting('preferences.json', {'sort': 'Name', 'descending': False})
        for name in ('b.png', 'c.png', 'd.png'):
            images.operate('Copy', self.photo, self.root / name)
        window = Viewer(self.photo)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy and window.loaded.get((window.items[0], window.bounds)))
        key = (window.items[0], window.bounds)
        first = window.loaded[key]
        window.select(3)
        self.wait(lambda: window.loaded.get((window.items[3], window.bounds)))
        self.assertNotIn(key, window.loaded)
        window.select(0)
        self.wait(lambda: key in window.loaded)
        self.assertIs(window.loaded[key], first)

    def test_copy_and_move_never_replace_destination(self):
        other = self.root / 'b.png'
        other.write_bytes(b'original')
        for action in ('Copy', 'Move', 'Rename'):
            with self.subTest(action=action), self.assertRaises(GLib.Error):
                images.operate(action, self.photo, other)
            self.assertEqual(other.read_bytes(), b'original')
            self.assertTrue(self.photo.exists())
        other.unlink()
        images.operate('Copy', self.photo, other)
        self.assertEqual(other.read_bytes(), self.photo.read_bytes())

    def wait(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate():
            if time.monotonic() > deadline:
                self.fail('Timed out waiting for GTK')
            Gtk.main_iteration_do(False)
            time.sleep(.002)

    def test_bookmarks_preload_and_rename(self):
        for name in ('b.png', 'c.png'):
            images.operate('Copy', self.photo, self.root / name)
        middle = self.root / 'b.png'
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        self.assertFalse(window.view)
        window.toggle(window.folder)
        window.open(middle)
        self.wait(lambda: not window.busy and sum(bool(k[1] and v) for k, v in window.loaded.items()) == 3)
        self.assertTrue(window.view)
        self.assertEqual(window.current, middle)
        window.toggle(window.current)
        target = self.root / 'renamed.png'
        window.change('Rename', target)
        self.wait(lambda: not window.busy)
        self.assertEqual(window.current, target)
        self.assertEqual(images.bookmarks(), [self.root, target])
        self.assertFalse(middle.exists())
        self.assertTrue(target.exists())

    def test_cancel_trash(self):
        window = Viewer(self.photo)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)

        def cancel():
            for dialog in Gtk.Window.list_toplevels():
                if isinstance(dialog, Gtk.Dialog) and dialog.get_transient_for() == window:
                    dialog.response(Gtk.ResponseType.CANCEL)
                    return False
            return True

        GLib.timeout_add(10, cancel)
        window.confirm('Trash')
        self.wait(lambda: not window.busy)
        self.assertTrue(self.photo.exists())
        self.assertFalse(window.busy)

    def test_unavailable_trash_requires_explicit_confirmation(self):
        window = Viewer(self.photo)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        responses = []

        def answer(response):
            for dialog in Gtk.Window.list_toplevels():
                if isinstance(dialog, Gtk.Dialog) and dialog.get_transient_for() == window:
                    button = dialog.get_widget_for_response(Gtk.ResponseType.OK)
                    cancel = dialog.get_widget_for_response(Gtk.ResponseType.CANCEL)
                    responses.append((button.get_label(), button.get_style_context().has_class('destructive-action'),
                                      dialog.get_default_widget() == cancel, dialog.get_focus() == cancel))
                    dialog.response(response)
                    return False
            return True

        info = Gio.FileInfo()
        info.set_attribute_boolean(Gio.FILE_ATTRIBUTE_ACCESS_CAN_TRASH, False)
        info.set_attribute_boolean(Gio.FILE_ATTRIBUTE_ACCESS_CAN_DELETE, True)
        with patch.object(Gio.File, 'new_for_path') as file:
            file.return_value.query_info.return_value = info
            for response in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.OK):
                GLib.timeout_add(10, answer, response)
                window.confirm('Trash')
                self.wait(lambda: not window.busy)
                self.assertEqual(self.photo.exists(), response == Gtk.ResponseType.CANCEL)
            file.return_value.trash.assert_not_called()
        self.assertEqual(responses, [('Delete Permanently', True, True, True)] * 2)

    def test_trash_fallback_only_for_unsupported_files(self):
        for name in ('denied.png', 'unsupported.png'):
            images.operate('Copy', self.photo, self.root / name)
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        window.select_all()

        def trash(action, path, target):
            if path == self.photo:
                path.rename(self.root / 'trashed')
                return
            code = Gio.IOErrorEnum.NOT_SUPPORTED if path.name == 'unsupported.png' else Gio.IOErrorEnum.PERMISSION_DENIED
            raise GLib.Error.new_literal(Gio.io_error_quark(), 'test failure', code)

        with patch.object(images, 'trash_groups', return_value=(window.items, [])), \
             patch.object(images, 'operate', side_effect=trash), patch.object(window, 'error') as error, \
             patch('panels.confirm_removal', side_effect=[True, False]) as ask:
            window.confirm('Trash')
            self.wait(lambda: not window.busy)
            error.assert_called_once()
            self.assertEqual(ask.call_count, 2)
            self.assertTrue(ask.call_args.kwargs['permanent'])
            self.assertEqual([it[0].name for it in ask.call_args.args[1]], ['unsupported.png'])
        self.assertEqual({p.name for p, *_ in window.items}, {'denied.png', 'unsupported.png'})

    def test_permanent_delete_rejects_replaced_file(self):
        items = images.scan(self.root)
        self.photo.write_bytes(b'changed')
        changed, errors, unsupported = images.batch('Delete permanently', items, None)
        self.assertEqual((changed, len(errors), unsupported), ({}, 1, []))
        self.assertEqual(self.photo.read_bytes(), b'changed')

    def test_open_subfolder_preserves_tree_and_siblings(self):
        child = self.root / '1.слоним'
        sibling = self.root / '2.калиновский'
        child.mkdir()
        sibling.mkdir()
        images.operate('Copy', self.photo, child / 'inside.png')
        images.operate('Copy', self.photo, sibling / 'inside.png')
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        tree = window.side.tree
        self.wait(lambda: not window.busy and tree.get_model()['0:0'][1] == str(child))
        model = tree.get_model()
        row = model['0:0']
        tree.set_cursor(row.path)
        tree.row_activated(row.path, tree.get_column(0))
        self.wait(lambda: not window.busy)
        self.assertEqual(window.current, child / 'inside.png')
        self.assertIs(tree.get_model(), model)
        self.assertTrue(tree.row_expanded(model[0].path))
        self.assertEqual(model['0:1'][1], str(sibling))
        self.assertTrue(tree.get_selection().path_is_selected(row.path))
        window.refresh()
        self.wait(lambda: not window.busy)
        self.assertIs(tree.get_model(), model)
        window.open(sibling)
        self.wait(lambda: not window.busy)
        self.assertIs(tree.get_model(), model)
        self.assertTrue(tree.get_selection().path_is_selected(model['0:1'].path))

    def test_recursive_sort_and_subfolder_rename(self):
        images.save_setting('preferences.json', {'sort': 'Name', 'descending': False})
        nested = self.root / 'year' / 'month'
        nested.mkdir(parents=True)
        photo = nested / 'z.png'
        Image.new('RGB', (40, 30)).save(photo)
        (nested / 'loop').symlink_to(self.root, target_is_directory=True)
        self.assertEqual(len(images.scan(self.root)), 1)
        ordered = images.scan(self.root, True, 'Dimensions')
        self.assertEqual([it[0] for it in ordered], [photo, self.photo])
        self.assertEqual(images.scan(self.root, True, 'File size', True), ordered[::-1])
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        window.open(self.root, query='.png')
        self.wait(lambda: not window.busy)
        window.select(1)
        self.assertEqual(window.current, photo)

        def rename():
            for dialog in Gtk.Window.list_toplevels():
                if isinstance(dialog, Gtk.Dialog) and dialog.get_transient_for() == window:
                    entry, = dialog.get_content_area().get_children()[:1]
                    entry.set_text('new.png')
                    dialog.response(Gtk.ResponseType.OK)

        GLib.idle_add(rename)
        window.confirm('Rename')
        self.wait(lambda: not window.busy)
        self.assertEqual(window.current, nested / 'new.png')
        self.assertTrue(window.current.exists())

    def test_details_from_photo_menu_fits_monitor(self):
        window = Viewer(self.photo)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        with patch.object(window, 'popup') as popup:
            window.file_menu()
        entries = popup.call_args.args[1]
        _, show, shortcut = next(entry for entry in entries if entry and entry[0] == 'Image details…')
        self.assertEqual(shortcut, 'i')
        measurements = []

        def inspect():
            for dialog in Gtk.Window.list_toplevels():
                if dialog.get_title() == 'Image details':
                    scroll = dialog.get_content_area().get_children()[0]
                    adj = scroll.get_vadjustment()
                    measurements.append((*dialog.get_size(), adj.get_upper(), adj.get_page_size()))
                    dialog.response(Gtk.ResponseType.CLOSE)

        GLib.timeout_add(250, inspect)
        show()
        width, height, content, page = measurements[0]
        area = window.get_display().get_monitor_at_window(window.get_window()).get_workarea()
        self.assertEqual(width, min(680, int(area.width * .9)))
        self.assertLessEqual(height, int(area.height * .9))
        self.assertEqual(content, page)

    def test_metadata_and_gps(self):
        exif = Image.Exif()
        exif[272] = 'Test camera'
        exif[34665] = {34855: 100}
        exif[34853] = {1: 'S', 2: (12, 30, 0), 3: 'W', 4: (1, 15, 0)}
        path = self.root / 'example.jpg'
        Image.new('RGB', (10, 20)).save(path, exif=exif)
        rows, gps = images.details(path)
        self.assertEqual(gps, (-12.5, -1.25))
        self.assertEqual(dict(rows)['Camera'], 'Test camera')
        self.assertEqual(dict(rows)['ISO'], '100')
        self.assertIsNone(images.details(self.photo)[1])
        self.assertIsNone(images.coordinates({1: 'N', 2: (95, 0, 0), 3: 'E', 4: (0, 0, 0)}))

    def install_test_places(self, extra_cities=()):
        # A small polygon with an enclave, and a closer town across the border.
        boundary = [[-2, -13], [-1, -13], [-1, -12], [-2, -12], [-2, -13]]
        hole = [[-1.9, -12.9], [-1.6, -12.9], [-1.6, -12.6], [-1.9, -12.6], [-1.9, -12.9]]
        features = [{'properties': {'ISO_A2_EH': 'IT', 'NAME_EN': 'Italy', 'NAME_RU': 'Италия'},
                     'geometry': {'type': 'MultiPolygon', 'coordinates': [[boundary, hole]]}}]
        cities = ['3169070\tRome\tRome\tRoma,Рим\t-12.51\t-1.25\tP\tPPLC\tIT\n',
                  '2\tParis\tParis\tПариж\t-12.50\t-1.25\tP\tPPLC\tFR\n']
        geography.DATABASE.parent.mkdir(exist_ok=True)
        db = sqlite3.connect(geography.DATABASE)
        try:
            geography.build(db, features, {'IT': 'Italy'}, cities + list(extra_cities))
        finally:
            db.close()

    def geotagged_photo(self):
        exif = Image.Exif()
        exif[34853] = {1: 'S', 2: (12, 30, 0), 3: 'W', 4: (1, 15, 0)}
        exif[36867] = '2026:05:12 08:15:00'
        path = self.root / 'summer.jpg'
        Image.new('RGB', (12, 24)).save(path, exif=exif)
        return path

    @patch.object(geography, 'place_language', lambda: 'en')
    def test_top_places_limit_ranking_and_cached_filter(self):
        self.install_test_places(f'{n+3}\tTown {n:03}\tTown {n:03}\t\t-12.1\t{-1-(n+1)/3600}\tP\tPPL\tIT\n'
                                 for n in range(102))
        for n in range(102):
            exif = Image.Exif()
            exif[34853] = {1: 'S', 2: (12, 6, 0), 3: 'W', 4: (1, *divmod(n + 1, 60))}
            Image.new('RGB', (12, 24)).save(self.root / f'photo-{n}.jpg', exif=exif)
        nested = self.root / 'Nested'
        nested.mkdir()
        images.operate('Copy', self.root / 'photo-101.jpg', nested / 'extra.jpg')
        with patch.object(Image, 'open', side_effect=AssertionError('unexpected header scan')):
            self.assertEqual(images.top_places(self.root, None, Event()), ([], 104))
        rows, missing = images.top_places(self.root, None, Event(), scan=True)
        self.assertEqual(missing, 0)
        self.assertEqual(len(rows), 100)
        self.assertEqual(rows[0], ('104', 'Town 101', 'Italy', 2))
        self.assertEqual(rows[1][1], 'Town 000')
        self.assertEqual(rows[-1][1], 'Town 098')
        with patch.object(Image, 'open', side_effect=AssertionError('reopened photo')):
            filtered = images.search(self.root, 'extra')
            self.assertEqual(images.top_places(self.root, filtered, Event()), ([('104', 'Town 101', 'Italy', 1)], 0))

    @patch.object(geography, 'place_language', lambda: 'en')
    def test_places_tab_scan_select_clear_and_restart(self):
        path = self.geotagged_photo()
        images.operate('Copy', self.photo, self.root / 'Rome, Italy.jpg')
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        places = window.side.places
        original = window.items
        window.side.tabs['Places'].clicked()
        self.wait(lambda: places.action.get_visible())
        self.assertEqual(places.action.get_label(), 'Offline locations…')
        self.install_test_places()
        places.refresh()
        self.wait(lambda: not places.cancel)
        self.assertEqual(places.action.get_label(), 'Scan for places')
        places.action.clicked()
        self.wait(lambda: not places.cancel and len(places.model) == 1)
        self.assertIs(window.items, original)
        self.assertEqual(places.model[0][1], 'Rome')
        self.assertEqual(places.model[0][4], '(1)')
        places.tree.row_activated(places.model[0].path, places.tree.get_column(0))
        self.wait(lambda: not window.busy)
        self.assertEqual([it[0] for it in window.items], [path])
        self.assertEqual(window.search_entry.get_text(), 'Rome, Italy')
        self.assertEqual(places.action.get_label(), 'All places')
        places.action.clicked()
        self.wait(lambda: not window.busy)
        self.assertEqual(window.items, original)
        window.destroy()
        reopened = Viewer(self.root)
        self.addCleanup(reopened.destroy)
        self.wait(lambda: not reopened.busy and len(reopened.side.places.model) == 1)
        self.assertTrue(reopened.side.tabs['Places'].get_active())

    def test_place_display_uses_only_lang_and_falls_back_to_english(self):
        self.install_test_places()
        photo = self.geotagged_photo()
        expected = images.search(self.root, 'Rome')
        self.assertEqual(expected[0][0], photo)
        # Don't mutate the process environment while GTK worker threads run.
        with patch.object(geography, 'os', wraps=os) as env:
            env.getenv.side_effect = {'LANG': 'ru_RU.UTF-8', 'LC_ALL': 'en_US.UTF-8', 'LANGUAGE': 'en'}.get
            rows, _ = images.top_places(self.root, None, Event())
            self.assertEqual(rows[0][1:3], ('Рим', 'Италия'))
            self.assertIn('Рим, Италия', dict(images.details(photo)[0])['Location'])
            self.assertEqual(images.search(self.root, 'Rome Italy'), expected)
            for lang in ('de_DE.UTF-8', 'C', '', None):
                values = {'LANGUAGE': 'ru', 'LC_ALL': 'ru_RU.UTF-8'}
                if lang is not None:
                    values['LANG'] = lang
                env.getenv.side_effect = values.get
                rows, _ = images.top_places(self.root, None, Event())
                self.assertEqual(rows[0][1:3], ('Rome', 'Italy'))
                self.assertEqual(images.search(self.root, 'Рим Италия'), expected)
        self.assertEqual(geography.labels('ru')['498817'], 'Санкт-Петербург')
        self.assertEqual(geography.labels('ru')['FR'], 'Франция')

    @patch.object(geography, 'place_language', lambda: 'en')
    def test_offline_locations_and_filters(self):
        path = self.geotagged_photo()

        def find(query, **options):
            return [item[0] for item in images.search(self.root, query, **options)]

        with patch.object(geography, 'build_opener', side_effect=AssertionError('online lookup')):
            self.assertEqual(find('gps:yes'), [path])
            self.assertEqual(find('gps:no'), [self.photo])
            self.assertFalse(find('country:Italy'))
            self.install_test_places()
            self.assertEqual(dict(images.details(path)[0])['Location'], 'Near Rome, Italy')
            self.assertEqual(find('Италия май 2026 summer'), [path])
            self.assertFalse(find('Rome', locations=False))
            with patch.object(Image, 'open', side_effect=AssertionError('reopened photo')), \
                 patch.object(geography.Resolver, 'lookup', side_effect=AssertionError('repeated resolution')):
                self.assertEqual(find('city:Рим', locations=False), [path])
                self.assertEqual(find('Рим Италия'), [path])
                self.assertEqual(find('Rome Italy May 2026'), [path])
                self.assertEqual(find('Rome, Italy'), [path])
                self.assertEqual(find('country:Italy city:Rome'), [path])
                self.assertEqual(find('Roma'), [path])
                self.assertFalse(find('city:Paris'))
                self.assertFalse(find('gps:no country:Italy'))
            with geography.offline() as resolver:
                self.assertFalse(resolver.names(resolver.token((-12.7, -1.7))))
                self.assertFalse(resolver.names(resolver.token((0, 0))))
            geography.DATABASE.unlink()
            self.assertFalse(find('city:Rome'))
            self.assertEqual(find('gps:yes'), [path])

    def test_location_migration_uses_cached_coordinates(self):
        path = self.geotagged_photo()
        self.install_test_places()
        images.CACHE.mkdir()
        db = sqlite3.connect(images.CACHE / 'index.db')
        db.execute('''CREATE TABLE photos(folder BLOB,name BLOB,stamp INTEGER,size INTEGER,inode TEXT,
                   year INTEGER, month INTEGER,width INTEGER,height INTEGER,sphere INTEGER,details TEXT,
                   PRIMARY KEY(folder,name)) WITHOUT ROWID''')
        for file in (path, self.photo):
            stat = file.stat()
            details = json.dumps({'gps': [-12.5, -1.25] if file == path else None})
            db.execute('INSERT INTO photos(folder,name,stamp,size,inode,details) VALUES(?,?,?,?,?,?)',
                       (os.fsencode(file.parent), os.fsencode(file.name), stat.st_mtime_ns, stat.st_size,
                        str(stat.st_ino), details))
        db.commit()
        db.close()
        with patch.object(Image, 'open', side_effect=AssertionError('unexpected disk read')):
            job = indexing.Job(self.root)
            job.allowed.set()
            job.run()
            with patch.object(geography.Resolver, 'lookup', side_effect=AssertionError('not resolved in background')):
                self.assertEqual(images.search(self.root, 'city:Rome')[0][0], path)
                self.assertEqual(images.search(self.root, 'gps:no')[0][0], self.photo)

    def test_download_proxy_selection_and_bypass(self):
        url = geography.GEONAMES + 'countryInfo.txt'
        with patch.object(geography, 'getproxies', return_value={'https': 'localhost:3128'}):
            self.assertEqual(geography.proxy_for(url), 'http://localhost:3128')
        with patch.object(geography, 'getproxies', return_value={'https': 'localhost:3128', 'no': '.geonames.org'}):
            self.assertIsNone(geography.proxy_for(url))
        with patch.object(geography, 'getproxies', return_value={}), patch.object(geography, 'Gio') as gio:
            resolver = gio.ProxyResolver.get_default.return_value
            resolver.lookup.return_value = ['http://proxy.test:8080']
            self.assertEqual(geography.proxy_for(url), 'http://proxy.test:8080')
            resolver.lookup.return_value = ['direct://']
            self.assertIsNone(geography.proxy_for(url))

    def test_download_progress_and_truncation(self):
        data = b'x' * 150000
        path = self.root / 'sample'
        updates = []
        with patch.object(geography, 'proxy_for', return_value='http://proxy.test:8080'), \
             patch.object(geography, 'build_opener') as opener:
            for total in (len(data), 0, len(data) + 1):
                response = BytesIO(data)
                response.headers = {'Content-Length': str(total)} if total else {}
                opener.return_value.open.return_value = response
                updates.clear()
                args = (geography.BOUNDARIES, path, 1 << 20, Event(), lambda *u: updates.append(u), 'Borders')
                if total > len(data):
                    with self.assertRaisesRegex(ValueError, 'Incomplete'):
                        geography.download(*args)
                    continue
                geography.download(*args)
                self.assertEqual(opener.call_args.args[0].proxies['https'], 'http://proxy.test:8080')
                self.assertEqual(updates[0], ('Borders',))
                self.assertEqual(updates[1], ('Borders', 128 * 1024, total))
                self.assertEqual(updates[2], ('Borders', len(data), total))

    def test_failed_install_keeps_previous_database(self):
        self.install_test_places()
        before = geography.DATABASE.read_bytes()
        with patch.object(geography, 'proxy_for', side_effect=OSError('offline')):
            with self.assertRaises(OSError):
                geography.install(Event(), lambda _: None)
        self.assertEqual(geography.DATABASE.read_bytes(), before)

    def test_batch_move_keeps_failed_bookmarks(self):
        images.save_setting('preferences.json', {'sort': 'Name', 'descending': False})
        dest = self.root / 'destination'
        dest.mkdir()
        for name in ('b.png', 'c.png'):
            images.operate('Copy', self.photo, self.root / name)
        (dest / 'b.png').write_bytes(b'original')
        images.save_bookmarks([self.photo, self.root / 'b.png'])
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        window.select(2, Gdk.ModifierType.SHIFT_MASK)
        self.assertEqual(window.selected, {0, 1, 2})
        window.select(2, Gdk.ModifierType.CONTROL_MASK)
        self.assertEqual(window.selected, {0, 1})
        with patch.object(window, 'error') as error:
            window.change('Move', dest)
            self.wait(lambda: not window.busy)
            error.assert_called_once()
        self.assertEqual(images.bookmarks(), [dest / 'a.png', self.root / 'b.png'])
        self.assertEqual((dest / 'b.png').read_bytes(), b'original')
        self.assertEqual([i[0].name for i in window.items], ['b.png', 'c.png'])

    def test_bookmark_labels_are_independent_of_paths(self):
        images.save_bookmarks([self.root, self.photo])
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        model = window.side.saved.get_model()

        def rename(path, label, response=Gtk.ResponseType.OK):
            def fill():
                dialog = next(w for w in Gtk.Window.list_toplevels() if w.get_title() == 'Rename bookmark')
                entry = next(w for w in dialog.get_content_area().get_children() if isinstance(w, Gtk.Entry))
                entry.set_text(label)
                dialog.response(response)
            GLib.idle_add(fill)
            window.rename_bookmark(path)

        rename(self.root, '  My photos  ')
        rename(self.photo, 'Любимое')
        rename(self.photo, 'Discard', Gtk.ResponseType.CANCEL)
        self.assertEqual(model[0][0], 'My photos')
        self.assertEqual(model[1][0], 'Любимое')
        self.assertEqual(model[1][1], str(self.photo))
        self.assertTrue(self.photo.is_file())
        reopened = Viewer(self.root)
        self.addCleanup(reopened.destroy)
        self.wait(lambda: not reopened.busy)
        self.assertEqual(reopened.bookmark_label(self.photo), 'Любимое')
        self.assertEqual(reopened.side.saved.get_model()[0][0], 'My photos')
        rename(self.root, '  ')
        self.assertEqual(model[0][0], self.root.name)
        self.assertEqual(images.bookmarks(), [self.root, self.photo])

    def test_expand_bookmark_and_open_nested_folder(self):
        album = self.root / 'Album'
        day = album / 'Sunday'
        day.mkdir(parents=True)
        images.operate('Copy', self.photo, day / 'inside.png')
        images.save_bookmarks([album, self.photo])
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        tree = window.side.saved
        model = tree.get_model()
        self.wait(lambda: not window.busy and model.iter_has_child(model[0].iter))
        self.assertFalse(model.iter_has_child(model[1].iter))
        tree.expand_row(model[0].path, False)
        self.wait(lambda: model['0:0'][1] == str(day))
        tree.row_activated(model['0:0'].path, tree.get_column(0))
        self.wait(lambda: not window.busy)
        self.assertEqual(window.folder, day)
        self.assertEqual(window.title.get_text(), 'Album / Sunday')
        window.toggle(day)
        self.assertTrue(tree.row_expanded(model[0].path))
        tree.row_activated(model[1].path, tree.get_column(0))
        self.wait(lambda: not window.busy)
        self.assertTrue(window.view)
        self.assertEqual(window.current, self.photo)

    def test_bookmark_navigation_leaves_folders_tree_alone(self):
        camera = self.root / 'Camera'
        album = camera / 'Album'
        day = album / 'Sunday'
        day.mkdir(parents=True)
        images.operate('Copy', self.photo, day / 'inside.png')
        images.save_bookmarks([album, self.photo])
        window = Viewer(camera)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        folders, saved = window.side.tree, window.side.saved
        model = folders.get_model()
        original = model[0].path

        def check_folders():
            self.wait(lambda: not window.busy)
            self.assertIs(folders.get_model(), model)
            self.assertEqual(model[0][1], str(camera))
            self.assertTrue(folders.row_expanded(original))
            self.assertTrue(folders.get_selection().path_is_selected(original))

        saved.row_activated(saved.get_model()[0].path, saved.get_column(0))
        check_folders()
        self.assertEqual(window.title.get_text(), 'Album')
        window.mode(True)  # Open the selected Sunday tile in the grid.
        check_folders()
        self.assertEqual(window.title.get_text(), 'Album / Sunday')
        self.assertTrue(saved.get_selection().path_is_selected(saved.get_model()['0:0'].path))
        window.refresh()
        check_folders()
        saved.row_activated(saved.get_model()[1].path, saved.get_column(0))
        check_folders()
        self.assertEqual(window.current, self.photo)
        folders.row_activated(model['0:0'].path, folders.get_column(0))
        self.wait(lambda: not window.busy)
        self.assertEqual(window.title.get_text(), 'Camera / Album')
        self.assertIs(folders.get_model(), model)
        self.assertTrue(saved.row_expanded(saved.get_model()[0].path))

    def test_vertical_tabs_preserve_navigation_scroll_and_width(self):
        album = self.root / 'Album'
        for i in range(40):
            day = album / str(i)
            day.mkdir(parents=True)
            images.operate('Copy', self.photo, day / 'inside.png')
        images.save_bookmarks([album])
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        side = window.side
        saved, folders = side.saved, side.tree
        model = saved.get_model()
        self.wait(lambda: not window.busy and model.iter_has_child(model[0].iter) and folders.get_mapped())
        self.assertFalse(saved.get_mapped())
        window.pane.set_position(245)
        original = window.items
        side.tabs['Bookmarks'].clicked()
        self.wait(lambda: saved.get_mapped() and side.get_allocated_width() == 245)
        self.assertFalse(folders.get_mapped())
        saved.expand_row(model[0].path, False)
        scroll = saved.props.vadjustment
        self.wait(lambda: model.iter_n_children(model[0].iter) == 40 and scroll.get_upper() > scroll.get_page_size() + 60)
        saved.get_selection().select_path(model['0:4'].path)
        scroll.set_value(60)
        side.tabs['Folders'].clicked()
        self.assertTrue(folders.get_mapped())
        self.assertFalse(side.tabs['Bookmarks'].get_active())
        side.tabs['Folders'].clicked()
        self.assertFalse(side.get_visible())
        self.assertTrue(side.rail.get_visible())
        window.toggle_side()
        self.assertFalse(side.rail.get_visible())
        window.toggle_side()
        self.assertFalse(side.get_visible())
        side.tabs['Bookmarks'].clicked()
        self.wait(lambda: saved.get_mapped() and side.get_allocated_width() == 245)
        self.assertEqual(scroll.get_value(), 60)
        self.assertTrue(saved.row_expanded(model[0].path))
        self.assertTrue(saved.get_selection().path_is_selected(model['0:4'].path))
        self.assertIs(window.items, original)
        self.assertEqual(window.folder, self.root)
        window.destroy()
        reopened = Viewer(self.root)
        self.addCleanup(reopened.destroy)
        self.wait(lambda: not reopened.busy)
        self.assertTrue(reopened.side.tabs['Bookmarks'].get_active())
        self.assertEqual(reopened.pane.get_position(), 245)

    def test_editor_discovery_and_saved_override(self):
        command = self.root / 'image-editor'
        script = self.root / 'image-editor.py'
        custom = self.root / 'My Editor'
        for path in (command, script, custom):
            path.touch(mode=0o755)
        with patch.dict(os.environ, PATH=str(self.root)):
            self.assertEqual(images.find_editor(), str(command))
            self.assertEqual(images.find_editor(str(custom)), str(custom))
            self.assertIsNone(images.find_editor('missing-editor'))
            command.unlink()
            self.assertEqual(images.find_editor(), str(script))
            self.assertEqual(images.find_editor('image-editor.py'), str(script))
            script.unlink()
            with patch.object(images, '__file__', str(self.root / 'viewer' / 'images.py')):
                self.assertIsNone(images.find_editor())
                command.mkdir()
                sibling = command / 'image-editor.py'
                sibling.touch(mode=0o755)
                self.assertEqual(images.find_editor(), str(sibling))

        photo = self.photo.rename(self.root / 'family photo.png')
        window = Viewer(photo)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        window.set_preferences(editor=str(custom))
        window.set_preferences(wheel='browse')
        self.assertEqual(images.preferences()['editor'], str(custom))
        with patch('viewer.subprocess.Popen') as launch:
            window.editor()
            launch.assert_called_once_with([str(custom), str(photo)])
        window.set_preferences(editor='')
        self.assertEqual(images.preferences()['editor'], '')

    def test_background_cycle_preview_cancel_and_save(self):
        window = Viewer(self.photo)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy and window.loaded)
        self.assertEqual(window.background['mode'], 'system')
        for mode, color in [('solid', '#000000'), ('solid', '#808080'), ('solid', '#ffffff'),
                            ('ambient', None), ('blur', None), ('system', None)]:
            window.key(window, SimpleNamespace(keyval=Gdk.KEY_b, state=0))
            self.assertEqual(window.preview_background['mode'], mode)
            if color:
                self.assertEqual(window.preview_background['color'], color)
        self.assertEqual(images.preferences()['background'], background.DEFAULT)

        def edit(response):
            dialog = next(d for d in Gtk.Window.list_toplevels() if d.get_title() == 'Preferences')
            controls = next(c for c in dialog.get_content_area() if isinstance(c, panels.BackgroundControls))
            controls.mode.set_active_id('solid')
            controls.swatches['#404040'].clicked()
            controls.mode.set_active_id('ambient')
            controls.adjustments.get_child_at(1, 0).set_value(52)
            previews.append(window.preview_background.copy())
            dialog.response(response)

        previews = []
        GLib.idle_add(edit, Gtk.ResponseType.CANCEL)
        self.assertFalse(panels.preferences(window))
        self.assertEqual(previews[0], dict(background.DEFAULT, color='#404040', mode='ambient', brightness=52))
        self.assertEqual(window.preview_background['mode'], 'system')
        GLib.idle_add(edit, Gtk.ResponseType.OK)
        self.assertTrue(panels.preferences(window))
        self.assertIsNone(window.preview_background)
        window.set_preferences(wheel='browse')
        self.assertEqual(images.preferences()['background'], previews[0])

    def test_ambient_edges_cache_and_full_coverage(self):
        photo = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 24, 80)
        photo.fill(0xff0000ff)
        photo.new_subpixbuf(0, 40, 24, 40).fill(0x0000ffff)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 160, 80)
        cr = cairo.Context(surface)
        backdrop = background.Background()
        opts = dict(background.DEFAULT, mode='ambient', brightness=80)
        with patch.object(background, 'sample', wraps=background.sample) as sample:
            backdrop.draw(cr, 'photo', photo, 160, 80, 8, opts)
            sample.assert_not_called()
            backdrop.draw(cr, 'photo', photo, 160, 80, 1, opts)
            pixels = Gdk.pixbuf_get_from_surface(surface, 0, 0, 160, 80).get_pixels()
            image = Image.frombytes('RGBA', (160, 80), pixels)
            self.assertGreater(image.getpixel((64, 5))[0], image.getpixel((1, 5))[0])
            self.assertGreater(image.getpixel((64, 75))[2], image.getpixel((64, 75))[0])
            backdrop.draw(cr, 'photo', photo, 160, 80, 1.5, dict(opts, mode='blur', brightness=20))
            sample.assert_called_once()
            backdrop.draw(cr, 'photo', photo, 160, 80, 1, dict(opts, mode='solid', color='#ffffff'))
            self.assertEqual(Gdk.pixbuf_get_from_surface(surface, 0, 0, 1, 1).get_pixels(), b'\xff' * 4)

    def test_sidebar_width_survives_restart(self):
        window = Viewer(self.root)
        self.wait(lambda: not window.busy)
        window.set_preferences(wheel='browse')
        window.pane.set_position(256)
        self.wait(lambda: window.side.get_allocated_width() == 256)
        window.toggle_side()
        window.destroy()
        reopened = Viewer(self.root)
        self.addCleanup(reopened.destroy)
        self.wait(lambda: not reopened.busy)
        self.assertEqual(reopened.pane.get_position(), 256)
        self.assertEqual(reopened.wheel, 'browse')

    def test_sort_default_and_persisted_preferences(self):
        other = self.root / 'b.png'
        images.operate('Copy', self.photo, other)
        os.utime(self.photo, (500, 500))
        os.utime(other, (800, 800))
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        self.assertEqual((window.sort, window.descending), ('Modified', True))
        self.assertEqual(window.current, other)
        window.set_preferences(sort='Name', descending=False)
        self.wait(lambda: not window.busy)
        self.assertEqual(window.items[0][0], self.photo)
        def configure(response):
            for dialog in Gtk.Window.list_toplevels():
                if isinstance(dialog, Gtk.Dialog) and dialog.get_transient_for() == window:
                    for row in dialog.get_content_area().get_children():
                        if isinstance(row, Gtk.Box):
                            for control in row.get_children():
                                if isinstance(control, Gtk.ComboBoxText):
                                    control.set_active_id('browse')
                                elif isinstance(control, Gtk.Entry):
                                    control.set_text('/usr/bin/true')
                    dialog.response(response)

        GLib.idle_add(configure, Gtk.ResponseType.CANCEL)
        window.settings.clicked()
        self.assertEqual((window.wheel, window.editor_path), ('zoom', ''))
        GLib.idle_add(configure, Gtk.ResponseType.OK)
        window.settings.clicked()
        reopened = Viewer(self.root)
        self.addCleanup(reopened.destroy)
        self.wait(lambda: not reopened.busy)
        self.assertEqual((reopened.sort, reopened.descending, reopened.wheel), ('Name', False, 'browse'))
        self.assertEqual(reopened.editor_path, '/usr/bin/true')
        self.assertEqual(reopened.current, self.photo)
        reopened.mode(True)
        event = SimpleNamespace(direction=Gdk.ScrollDirection.DOWN, state=0, x=100, y=0)
        reopened.scroll(reopened.canvas, event)
        self.assertEqual(reopened.current, other)
        event.state = Gdk.ModifierType.CONTROL_MASK
        event.direction = Gdk.ScrollDirection.UP
        reopened.scroll(reopened.canvas, event)
        self.assertGreater(reopened.zoom, 1)
        self.assertEqual(reopened.current, other)

    def test_grid_position_survives_open_and_return(self):
        for i in range(72):
            os.link(self.photo, self.root / f'photo-{i}.png')
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy and window.cols > 1)
        for query in (None, 'photo'):
            if query:
                window.open(self.root, query=query)
                self.wait(lambda: not window.busy and window.search_grid)
            for row, clipped in ((6, 43), (7, -window.row)):
                cols = window.cols
                index = row * cols + 1
                top = window.search_grid.tops[row] if query else row * window.row
                pos = top + clipped
                window.offset.set_value(pos)
                event = SimpleNamespace(x=window.cell * 1.5, y=top - pos + 80,
                                        button=1, state=0, type=Gdk.EventType.BUTTON_PRESS)
                window.click(window.canvas, event)
                self.assertEqual(window.index, index)
                self.assertEqual(window.offset.get_value(), pos)
                event.type = Gdk.EventType.DOUBLE_BUTTON_PRESS
                window.click(window.canvas, event)
                self.wait(lambda: window.view and window.film_scroll.get_mapped())
                window.film_offset.set_value(0)
                self.assertEqual(window.offset.get_value(), pos)
                window.mode(False)
                self.wait(lambda: not window.grid_return and window.cols == cols)
                self.assertEqual(window.offset.get_value(), pos)
                self.assertEqual(window.selected, {index})

        # A different photo chosen in View must still be brought into sight.
        window.mode(True)
        window.select(len(window.items) - 1)
        window.mode(False)
        self.wait(lambda: window.grid_return is None)
        self.assertEqual(window.offset.get_value(), window.offset.get_upper() - window.offset.get_page_size())

    def test_scroll_filmstrip_without_changing_photo(self):
        for i in range(24):
            images.operate('Copy', self.photo, self.root / f'photo-{i}.png')
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        self.assertFalse(window.film_scroll.get_visible())
        window.mode(True)
        self.wait(lambda: window.film_scroll.get_mapped())
        photo = window.current
        window.film_offset.set_value(len(window.items))
        window.layout(False)
        self.assertEqual(window.first, len(window.items) - window.cols)
        self.assertEqual(window.current, photo)
        last = window.items[-1][0]
        event = SimpleNamespace(x=(window.cols - .5) * window.cell, y=window.strip + 40,
                                button=1, type=Gdk.EventType.BUTTON_PRESS, state=0)
        window.click(window.canvas, event)
        self.assertEqual(window.current, last)
        window.fullscreen_view()
        self.assertFalse(window.film_scroll.get_visible())
        window.motion(window.canvas, SimpleNamespace(y=window.canvas.get_allocated_height() - 1))
        self.assertTrue(window.film_scroll.get_visible())
        window.mode(False)
        self.assertFalse(window.film_scroll.get_visible())

    def test_search_roots_and_bookmark_navigation(self):
        camera = self.root / 'camera'
        day = camera / 'Day 1'
        day.mkdir(parents=True)
        external = self.root / 'Album'
        external.mkdir()
        for folder in (external, day):
            images.operate('Copy', self.photo, folder / 'Trip.png')
        images.save_bookmarks([day, external, external / 'Trip.png', self.photo])
        window = Viewer(camera)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        self.assertEqual(window.title.get_text(), 'camera')
        event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
        event.button = 1
        window.path_bar.emit('button-press-event', event)
        self.assertFalse(window.search_entry.get_visible())
        event = Gdk.Event.new(Gdk.EventType.DOUBLE_BUTTON_PRESS)
        event.button = 1
        window.path_bar.emit('button-press-event', event)
        self.assertFalse(window.path_bar.get_visible())
        self.assertEqual(window.get_focus(), window.search_entry)
        self.assertEqual(window.search_entry.get_parent(), window.bar)
        window.search_entry.set_text('TR')
        self.wait(lambda: window.search_timer is None and not window.busy)
        self.assertIsNone(window.query)
        window.search_entry.set_text('TRIP')
        self.wait(lambda: window.query == 'TRIP' and not window.busy)
        self.assertEqual(window.get_focus(), window.search_entry)
        self.assertEqual(len(window.items), 1)
        self.assertEqual(window.current, day / 'Trip.png')
        window.search_entry.set_text('TR')
        self.wait(lambda: window.query is None and not window.busy)
        self.assertTrue(window.search_entry.get_visible())
        window.close_search()
        self.wait(lambda: not window.busy)
        self.assertTrue(window.path_bar.get_visible())
        self.assertFalse(window.items)
        window.open(day, new_root=True)
        self.wait(lambda: not window.busy and '400 × 200' in window.status.get_text())
        self.assertEqual(window.title.get_text(), 'Day 1')
        model = window.side.tree.get_model()
        self.assertEqual(len(model), 1)
        self.assertEqual(model[0][1], str(day))

    def test_ancestor_search_stays_inside_bookmark(self):
        italy = self.root / 'Travel' / 'Italy'
        rome = italy / 'Rome'
        rome.mkdir(parents=True)
        images.operate('Copy', self.photo, italy / 'sunset.png')
        images.operate('Copy', self.photo, rome / 'sunset.png')
        images.operate('Copy', self.photo, rome / 'other.png')
        images.save_bookmarks([rome])
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        window.open_branch(rome, bookmark_root=rome)
        self.wait(lambda: not window.busy)
        window.show_search()
        window.search_entry.set_text('ITALY travel')
        self.wait(lambda: window.query == 'ITALY travel' and not window.busy)
        self.assertEqual({it[0] for it in window.items}, {rome / 'sunset.png', rome / 'other.png'})
        window.search_entry.set_text('Italy Rome sunset')
        self.wait(lambda: window.query == 'Italy Rome sunset' and not window.busy)
        self.assertEqual([it[0] for it in window.items], [rome / 'sunset.png'])

    def test_cropped_grid_has_thin_uniform_gutters(self):
        # A wide photo with a red center: the green ends must be clipped, not squeezed.
        source = Image.new('RGB', (300, 100), 'green')
        source.paste('red', (90, 0, 210, 100))
        thumb = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(source.tobytes()),
            GdkPixbuf.Colorspace.RGB, False, 8, 300, 100, 900)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 301, 100)
        cr = cairo.Context(surface)
        for i in range(3):
            grid_photo(cr, thumb, i * 301 / 3, 0, 301 / 3, 100, False, Gdk.RGBA())
        pixels = Gdk.pixbuf_get_from_surface(surface, 0, 0, 301, 100).get_pixels()
        rendered = Image.frombytes('RGBA', (301, 100), pixels)
        for x in (1, 98, 101, 199, 202, 299):
            self.assertEqual(rendered.getpixel((x, 1)), (255, 0, 0, 255))
        for x in (99, 100, 200, 201):
            self.assertEqual(rendered.getpixel((x, 50))[3], 0)

    def test_index_metadata_resume_refresh_and_rebuild(self):
        album = self.root / 'Album'
        album.mkdir()
        path = album / 'lake.jpg'
        exif = Image.Exif()
        exif[274], exif[272], exif[36867] = 6, 'Camera', '2026:05:02 11:00:00'
        Image.new('RGB', (40, 20)).save(path, exif=exif)
        original = path.read_bytes()
        (album / 'bad.jpg').write_bytes(b'broken')

        def run(rebuild=False):
            job = indexing.Job(self.root, rebuild)
            job.allowed.set()
            job.run()
            self.assertEqual(job.done, job.total)
            return job

        with patch.object(Image, 'open', wraps=Image.open) as opened:
            self.assertEqual(run().errors, 1)
            self.assertEqual(opened.call_count, 3)
            self.assertEqual(run().total, 3)
            self.assertEqual(opened.call_count, 3)
            self.assertEqual(images.search(self.root, 'May 2026 lake', 'Dimensions')[0][0], path)
            self.assertEqual(opened.call_count, 3)
            Image.new('RGB', (16, 16)).save(self.photo)
            run()
            self.assertEqual(opened.call_count, 4)
            run(rebuild=True)
            self.assertEqual(opened.call_count, 7)
        self.assertEqual(path.read_bytes(), original)
        db = sqlite3.connect(images.CACHE / 'index.db')
        self.addCleanup(db.close)
        width, height, details = db.execute('SELECT width,height,details FROM photos WHERE name=?',
                                             (b'lake.jpg',)).fetchone()
        self.assertEqual((width, height), (20, 40))
        self.assertEqual(json.loads(details)['camera'], 'Camera')
        self.assertFalse(list(images.CACHE.glob('*.png')))
        item, = images.search(self.root, 'lake')
        images.batch('Rename', [item], album / 'renamed.jpg')
        with patch.object(Image, 'open', side_effect=AssertionError('reopened moved photo')):
            run()

    def test_index_interruption_keeps_completed_headers(self):
        images.operate('Copy', self.photo, self.root / 'second.png')
        job = indexing.Job(self.root)
        job.allowed.set()
        read = indexing.read_header

        def stop_after_one(item):
            job.cancel()
            return read(item)

        with patch.object(indexing, 'read_header', side_effect=stop_after_one), self.assertRaises(CancelledError):
            job.run()
        resumed = indexing.Job(self.root)
        resumed.allowed.set()
        with patch.object(indexing, 'read_header', wraps=read) as header:
            resumed.run()
            header.assert_called_once()
        self.assertEqual(resumed.done, 2)

    def test_geo_stats_count_countries_not_bands_and_skip_unchecked(self):
        self.install_test_places()
        self.geotagged_photo()
        # Another band of the same country and a point outside every polygon.
        for name, lat in [('nearby', 17), ('ocean', 0)]:
            exif = Image.Exif()
            exif[34853] = {1: 'S', 2: (12 if lat else 0, lat, 0), 3: 'W', 4: (1, 15, 0)}
            Image.new('RGB', (12, 24)).save(self.root / f'{name}.jpg', exif=exif)
        (self.root / 'bad.jpg').write_bytes(b'broken')
        job = indexing.Job(self.root)
        job.allowed.set()
        job.run()
        images.operate('Copy', self.photo, self.root / 'unchecked.png')
        images.scan(self.root)
        with patch.object(Image, 'open', side_effect=AssertionError('unexpected header read')):
            self.assertEqual(images.geographic_stats(), (3, 2, 1, 1, 1))
            geography.DATABASE.unlink()
            self.assertEqual(images.geographic_stats(), (3, 0, 1, 0, 0))

    def test_places_and_cache_update_before_index_job_finishes(self):
        self.install_test_places()
        path = self.geotagged_photo()
        self.photo.unlink()
        for i in range(64):
            images.operate('Copy', path, self.root / f'{i}.jpg')
        images.save_bookmarks([self.root])
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy and not window.pending and window.loaded)
        window.side.tabs['Places'].clicked()
        places = window.side.places
        usage = window.cache_usage
        usage.set_active(True)
        self.wait(lambda: not places.cancel and usage.geo_values[0].get_text() == '0')
        worker = window.indexer
        worker.progress_interval = .05
        worker.idle_delay = .05
        release = Event()
        read = indexing.read_header

        def delayed(item):
            if worker.active.done == 64:
                release.wait(5)
            return read(item)

        with patch.object(indexing, 'read_header', side_effect=delayed):
            worker.enqueue(self.root, now=True)
            try:
                self.wait(lambda: len(places.model) and usage.geo_values[0].get_text() == '64')
                self.assertEqual(places.model[0][4], '(64)')
                self.assertEqual([v.get_text() for v in usage.geo_values], ['64', '64', '0', '1', '1'])
                self.assertTrue(worker.active.allowed.is_set())
            finally:
                release.set()
            self.wait(lambda: not worker.active and places.model[0][4] == '(65)' and usage.geo_values[0].get_text() == '65')

    def test_bookmark_index_opt_in_pause_and_remove(self):
        images.save_bookmarks([self.root, self.photo])
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy and self.root in window.side.folder_bookmarks)
        worker = window.indexer
        self.assertFalse(worker.queue)
        self.assertFalse(window.indexed)
        window.toggle_index(self.root)
        self.assertEqual(images.load_bookmarks()[1], {self.root})
        window.cache_usage.pause.clicked()
        self.wait(lambda: window.cache_usage.progress.get_text().endswith('Paused'))
        self.assertIsNone(worker.active)
        worker.idle_delay = .05
        window.cache_usage.pause.clicked()
        self.wait(lambda: worker.message and not worker.active)
        self.assertIn('1 checked', worker.message)
        window.toggle(self.root)
        self.assertFalse(images.load_bookmarks()[1])
        self.assertFalse(worker.next_check)

    def test_index_yields_to_browsing_and_stops_while_paused(self):
        images.operate('Copy', self.photo, self.root / 'second.png')
        images.save_bookmarks([self.root], indexed={self.root})
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        worker = window.indexer
        self.wait(lambda: not window.busy and not window.pending and window.side.counts.get(self.root) == 2)
        entered, release = Event(), Event()
        read = indexing.read_header

        def delayed(item):
            entered.set()
            release.wait(3)
            return read(item)

        with patch.object(indexing, 'read_header', side_effect=delayed) as header:
            worker.resume()
            self.wait(entered.is_set)
            window.key(window, SimpleNamespace(keyval=Gdk.KEY_Right, state=0))
            job = worker.active
            self.assertFalse(job.allowed.is_set())
            release.set()
            self.wait(lambda: job.done == 1 and 'Waiting' in window.cache_usage.progress.get_text())
            window.destroy()
            worker.pool.shutdown(wait=True)
            self.assertTrue(job.cancelled.is_set())
            header.assert_called_once()

    def test_persistent_index_reuses_listings_and_headers(self):
        nested = self.root / 'Album'
        nested.mkdir()
        path = nested / 'lake.jpg'
        xmp = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/" xmlns:p="http://ns.google.com/photos/1.0/panorama/">'
               b'<p:ProjectionType>equirectangular</p:ProjectionType></x:xmpmeta>')
        exif = Image.Exif()
        exif[36867] = '2026:05:02 11:00:00'
        Image.new('RGB', (40, 20)).save(path, exif=exif, xmp=xmp)
        with patch.object(Image, 'open', side_effect=AssertionError('unexpected header read')):
            self.assertEqual(images.directory_counts(self.root, Event())[self.root], 2)
        results = images.search(self.root, 'May 2026 lake', 'Dimensions', sphere_filter=True)
        self.assertEqual([it[0] for it in results], [path])
        self.assertTrue((images.CACHE / 'index.db').is_file())
        # Every operation reopens SQLite. Discard both process-local header caches.
        images.capture_month.cache_clear()
        sphere.is_tagged.cache_clear()
        with patch.object(Image, 'open', side_effect=AssertionError('header read')), \
             patch.object(os, 'scandir', side_effect=AssertionError('directory walk')):
            self.assertEqual(images.search(self.root, 'май 2026 lake', 'Dimensions', sphere_filter=True), results)
            self.assertEqual(images.directory_counts(self.root, Event())[nested], 1)
            with patch.object(Path, 'stat', side_effect=AssertionError('stat during typing')):
                self.assertEqual(images.search(self.root, 'lake', cached=True), results)

    def test_index_refresh_and_unavailable_database(self):
        nested = self.root / 'Album'
        nested.mkdir()
        copy = nested / 'first.png'
        images.operate('Copy', self.photo, copy)
        self.assertEqual(len(images.search(self.root, 'png')), 2)
        renamed = copy.rename(nested / 'last.png')
        self.assertEqual(images.search(self.root, 'first'), [])
        self.assertEqual(images.search(self.root, 'last')[0][0], renamed)
        renamed.unlink()
        self.assertEqual(images.search(self.root, 'last', refresh=True), [])
        (images.CACHE / 'index.db').write_bytes(b'broken')
        self.assertEqual(images.search(self.root, 'png')[0][0], self.photo)
        self.assertEqual(images.scan(self.root)[0][0], self.photo)

    def test_search_refresh_from_entry(self):
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        window.show_search()
        window.search_entry.set_text('png')
        self.wait(lambda: window.query == 'png' and not window.busy)
        images.operate('Copy', self.photo, self.root / 'new.png')
        window.key(window, SimpleNamespace(keyval=Gdk.KEY_F5, state=0))
        self.wait(lambda: not window.busy)
        self.assertEqual(len(window.items), 2)
        self.assertEqual(window.query, 'png')
        self.assertEqual(window.get_focus(), window.search_entry)

    def test_capture_month_search(self):
        album = self.root / 'Trips'
        album.mkdir()
        may = datetime(2026, 5, 15).timestamp()
        june = datetime(2026, 6, 1).timestamp()
        os.utime(self.photo, (may, may))
        for name, date in [('lake', '2026:05:31'), ('beach', '2026:06:01'), ('snow', '2025:05:01')]:
            path = album / f'{name}.jpg'
            exif = Image.Exif()
            exif[34665] = {36867: f'{date} 12:00:00'}
            Image.new('RGB', (12, 12)).save(path, exif=exif)
            timestamp = june if name == 'lake' else may
            os.utime(path, (timestamp, timestamp))

        def find(query):
            return [item[0].stem for item in images.search(self.root, query)]

        self.assertEqual(find('May 2026'), ['a', 'lake'])
        with patch.object(Image, 'open', side_effect=AssertionError('uncached EXIF read')):
            self.assertEqual(find('МАЙ 2026'), ['a', 'lake'])
            self.assertEqual(find('2026 мая trips'), ['lake'])
            self.assertEqual(find('май'), ['a', 'lake', 'snow'])
            self.assertEqual(find('June 2026 beach'), ['beach'])
            self.assertEqual(find('июня 2026'), ['beach'])
        os.utime(self.photo, (june, june))
        self.assertEqual(find('May 2026'), ['lake'])

    def test_search_tree_counts_and_branch_navigation(self):
        summer = self.root / 'Summer'
        winter = self.root / 'Winter'
        for folder in (summer, winter, summer / 'Beach'):
            folder.mkdir()
            images.operate('Copy', self.photo, folder / 'trip.png')
        images.operate('Copy', self.photo, summer / 'other.png')
        images.save_bookmarks([summer])
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        side = window.side
        self.wait(lambda: side.counts.get(self.root) == 5)
        self.assertEqual(side.counts[summer], 3)
        window.show_search()
        window.search_entry.set_text('summer trip')
        self.wait(lambda: window.query == 'summer trip' and not window.busy)
        self.assertEqual(side.filtered_counts, {self.root: 2, summer: 2, summer / 'Beach': 1})

        def click(tree, row):
            tree.row_activated(Gtk.TreePath.new_from_string(row), tree.get_column(0))
            self.wait(lambda: not window.busy)
            self.assertEqual(window.search_entry.get_text(), 'summer trip')

        with patch.object(images, 'search', wraps=images.search) as search:
            click(side.tree, '0:1')
            self.assertEqual(window.folder, winter)
            self.assertFalse(window.items)
            click(side.tree, '0:0')
            self.assertEqual(len(window.items), 2)
            self.assertTrue(all(item[0].name == 'trip.png' for item in window.items))
            click(side.tree, '0')
            self.assertEqual(window.folder, self.root)
            click(side.saved, '0')
            self.assertEqual(window.bookmark_root, summer)
            self.assertEqual(len(window.items), 2)
            search.assert_not_called()
        window.close_search()
        self.wait(lambda: not window.busy)
        self.assertIsNone(side.filtered_counts)
        self.assertEqual(side.counts[summer], 3)
        self.assertEqual(window.folder, summer)
        self.assertIn(summer / 'other.png', [item[0] for item in window.items])

    def test_search_directory_rank_and_grid(self):
        for album, name, stamp in [('A', 'trip-b', 1), ('B', 'trip-a', 2), ('A', 'trip-c', 3), ('B', 'other', 4)]:
            path = self.root / album / f'{name}.png'
            path.parent.mkdir(exist_ok=True)
            images.operate('Copy', self.photo, path)
            os.utime(path, (stamp, stamp))
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        window.show_search()
        window.search_entry.set_text('tri')
        self.wait(lambda: window.query == 'tri' and not window.busy)
        self.assertEqual([it[0].stem for it in window.items], ['trip-c', 'trip-b', 'trip-a'])
        grid = window.search_grid
        self.assertEqual(grid.headings[0], (self.root / 'A', 2))
        self.assertEqual(grid.headings[1], (self.root / 'B', 1))
        self.assertIsNone(grid.hit(grid.tops[1] - 1, 0))
        self.assertIsNone(grid.hit(grid.tops[1] + 10, 1))
        self.assertEqual(grid.vertical(1, 1), 2)
        window.click(window.canvas, SimpleNamespace(x=20, y=grid.tops[1] + 10, button=1,
                                                   type=Gdk.EventType.BUTTON_PRESS, state=0))
        self.assertEqual(window.current.name, 'trip-a.png')
        window.set_preferences(sort='Name', descending=False)
        self.wait(lambda: not window.busy)
        self.assertEqual([it[0].stem for it in window.items], ['trip-a', 'trip-b', 'trip-c'])
        self.assertEqual(window.current.name, 'trip-a.png')

    def test_typing_cancels_stale_search(self):
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        window.show_search()
        started = Event()
        original = images.search

        def delayed(folder, query, sort, descending, cancel, sphere_filter, **options):
            if query == 'old':
                started.set()
                cancel.wait(2)
                return []
            return original(folder, query, sort, descending, cancel, sphere_filter, **options)

        with patch.object(images, 'search', side_effect=delayed):
            window.search_entry.set_text('old')
            self.wait(started.is_set)
            token = window.scan_cancel
            self.assertTrue(window.search_entry.is_sensitive())
            window.search_entry.set_text('png')
            self.assertTrue(token.is_set())
            self.wait(lambda: window.query == 'png' and not window.busy)
            self.assertEqual(window.current, self.photo)

    def test_crop_dialog_reverse_drag_and_saved_selection(self):
        window = Viewer(self.photo)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        original = self.photo.read_bytes()

        def drag():
            for dialog in Gtk.Window.list_toplevels():
                if not isinstance(dialog, Gtk.Dialog) or dialog.get_transient_for() != window:
                    continue
                for canvas in dialog.get_content_area().get_children():
                    if not isinstance(canvas, CropArea) or not canvas.preview:
                        continue
                    x, y, scale = canvas.transform()
                    canvas.press(canvas, SimpleNamespace(button=1, x=x + 320 * scale, y=y + 160 * scale))
                    canvas.release(canvas, SimpleNamespace(button=1, x=x + 80 * scale, y=y + 40 * scale))
                    dialog.response(Gtk.ResponseType.OK)
                    return False
            return True

        GLib.timeout_add(10, drag)
        window.crop.clicked()
        self.wait(lambda: not window.busy)
        self.assertEqual(window.current, self.root / 'a-cropped.png')
        self.assertEqual(images.dimensions(window.current), (240, 120))
        self.assertEqual(self.photo.read_bytes(), original)
        self.assertTrue(window.view)
        self.assertEqual(window.index, 0)

    def test_crop_oriented_pixels_and_validation(self):
        exif = Image.Exif()
        exif[274] = 6
        photo = Image.new('RGB', (12, 8), 'red')
        photo.paste('blue', (0, 4, 12, 8))
        photo.save(self.photo, exif=exif)
        item, = images.scan(self.root)
        with self.assertRaises(ValueError):
            images.save_crop(item, (0, 0, 12, 8), replace=True)
        images.save_crop(item, (0, 0, 4, 12), replace=True)
        with Image.open(self.photo) as result:
            self.assertEqual(result.size, (4, 12))
            self.assertEqual(result.getpixel((0, 0)), (0, 0, 255))

    def test_toolbar_copies_displayed_folder_or_file(self):
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        with patch.object(Gtk.Clipboard, 'get') as get:
            window.copy_bar.clicked()
            get.return_value.set_text.assert_called_once_with(str(self.root), -1)
            window.mode(True)
            window.copy_bar.clicked()
            get.return_value.set_text.assert_called_with(str(self.photo), -1)
        window.show_search()
        self.assertFalse(window.copy_bar.get_visible())

    def test_copy_path_and_full_image(self):
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        with patch.object(Gtk.Clipboard, 'get') as get:
            window.copy_path()
            get.return_value.set_text.assert_called_once_with(str(self.photo), -1)
            window.copy_image()
            self.wait(lambda: get.return_value.set_image.called)
            pixbuf, = get.return_value.set_image.call_args.args
            self.assertEqual((pixbuf.get_width(), pixbuf.get_height()), (400, 200))

    def test_photo_sphere_filter_always_recursive_and_tagged_only(self):
        nested = self.root / 'Trips'
        nested.mkdir()
        xmp = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/" xmlns:p="http://ns.google.com/photos/1.0/panorama/">'
               b'<p:ProjectionType>equirectangular</p:ProjectionType></x:xmpmeta>')
        tagged = self.root / 'partial.jpg'
        other = nested / 'summit.jpg'
        Image.new('RGB', (160, 120)).save(tagged, xmp=xmp)
        Image.new('RGB', (240, 120)).save(other, xmp=xmp)
        (self.root / 'broken.jpg').write_bytes(b'bad image')
        Image.new('RGB', (120, 120)).save(self.root / 'ordinary.png')
        window = Viewer(self.root)
        self.addCleanup(window.destroy)

        def results():
            self.wait(lambda: not window.busy)
            return {item[0] for item in window.items}

        unfiltered = results()
        window.spheres.clicked()
        self.assertEqual(results(), {tagged, other})
        self.assertEqual(window.side.filtered_counts, {self.root: 2, nested: 1})
        self.assertEqual(window.folders, [])
        self.assertTrue(window.spheres.get_active())
        self.assertFalse(window.sphere_status.get_visible())
        self.assertIsNone(window.sphere)
        window.mode(True)
        self.assertEqual(window.sphere.item[0], window.current)
        window.select(1 - window.index)
        self.assertEqual(window.sphere.item[0], window.current)
        window.mode(False)
        window.show_search()
        window.search_entry.set_text('summit')
        window.run_search()
        self.assertEqual(results(), {other})
        self.assertEqual(window.side.filtered_counts, {self.root: 1, nested: 1})
        window.close_search()
        self.assertEqual(results(), {tagged, other})
        window.spheres.clicked()
        self.assertEqual(results(), unfiltered)
        self.assertEqual(window.folders[0].path, nested)

    def test_stop_sphere_scan_by_button_or_close(self):
        for i in range(5):
            images.operate('Copy', self.photo, self.root / f'photo-{i}.png')
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        window.select(3)
        original = window.items
        window.toggle_side()
        for close in (False, True):
            started, release = Event(), Event()

            def slow_header(item):
                started.set()
                release.wait(3)
                return True

            with patch.object(sphere, 'is_tagged', side_effect=slow_header) as classify:
                window.spheres.clicked()
                self.wait(started.is_set)
                token = window.scan_cancel
                self.assertTrue(window.spheres.is_sensitive())
                self.assertFalse(window.canvas.is_sensitive())
                if close:
                    window.destroy()
                else:
                    window.spheres.clicked()
                self.assertTrue(token.is_set())
                release.set()
                if close:
                    window.pool.shutdown(wait=True)
                else:
                    self.wait(lambda: not window.busy)
                    self.assertFalse(window.spheres.get_active())
                    self.assertTrue(window.canvas.is_sensitive())
                    self.assertIs(window.items, original)
                    self.assertEqual(window.index, 3)
                classify.assert_called_once()

    def test_sphere_filter_cache_invalidates_when_file_changes(self):
        with patch.object(sphere, 'metadata', wraps=sphere.metadata) as read:
            self.assertFalse(images.scan(self.root, sphere_filter=True))
            self.assertFalse(images.scan(self.root, sphere_filter=True))
            read.assert_called_once()
            Image.new('RGB', (24, 24)).save(self.photo)
            self.assertFalse(images.scan(self.root, sphere_filter=True))
            self.assertEqual(read.call_count, 2)

    def test_projection_falls_back_after_vulkan_failure(self):
        view = sphere.SphereView(images.scan(self.root)[0])
        with patch.object(sphere.VulkanProjection, 'create') as create:
            create.return_value.project.return_value = None
            view.texture, view.initial, view.gpu = view.prepare()
            frame = view.render(((127, 91), 0, 0, 90))
        self.assertIsNone(view.gpu)
        self.assertEqual(frame.get_pixels()[:3], b'\x00\x00\xff')
        self.assertEqual((frame.get_width(), frame.get_height()), (127, 91))

    @unittest.skipUnless(os.getenv('IMAGE_VIEWER_SPHERE') == 'vulkan', 'requires optional Vulkan build and driver')
    def test_vulkan_projection(self):
        texture = Image.new('RGB', (720, 360), 'red')
        texture.paste('blue', (180, 0, 540, 360))
        texture.paste('yellow', (0, 0, 720, 90))
        texture.paste('green', (0, 270, 720, 360))
        renderer = sphere.VulkanProjection.create(texture)
        self.assertIsNotNone(renderer, 'Run make vulkan and check the Vulkan driver')
        for yaw, pitch, expected in [(0, 0, (0, 0, 255)), (180, 0, (255, 0, 0)),
                                     (360, 80, (255, 255, 0)), (0, -80, (0, 128, 0))]:
            w, h, data = renderer.project((127, 81), yaw, pitch, 90)
            self.assertEqual((w, h), (127, 81))
            frame = Image.frombytes('RGBA', (w, h), data)
            self.assertEqual(frame.getpixel((63, 40)), (*expected, 255))
        for fov, expected in [(100, (255, 0, 0)), (30, (0, 0, 255))]:
            w, h, data = renderer.project((320, 200), 60, 0, fov)
            frame = Image.frombytes('RGBA', (w, h), data)
            self.assertEqual(frame.getpixel((300, 100)), (*expected, 255))

    def test_photo_sphere_metadata_projection_and_exit(self):
        path = self.root / 'pano.jpg'
        image = Image.new('RGB', (720, 360), 'red')
        image.paste('blue', (180, 0, 540, 360))
        xmp = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/" xmlns:GPano="http://ns.google.com/photos/1.0/panorama/" '
               b'GPano:ProjectionType="equirectangular" GPano:InitialViewHeadingDegrees="180" '
               b'GPano:InitialHorizontalFOVDegrees="60"/>')
        image.save(path, xmp=xmp)
        texture, initial = sphere.load(path)
        self.assertEqual(initial, (180, 0, sphere.MAX_FOV))
        for heading, channel in ((180, 0), (0, 2)):
            w, h, data = sphere.project(texture, (96, 60), heading, 0, 90)
            center = Image.frombytes('RGB', (w, h), data).getpixel((48, 30))
            self.assertGreater(center[channel], 245)
        window = Viewer(path)
        self.addCleanup(window.destroy)
        self.wait(lambda: window.sphere and window.sphere.frame)
        self.assertTrue(window.sphere_status.get_visible())
        backend = 'Vulkan' if window.sphere.gpu else 'CPU'
        self.assertEqual(window.sphere_status.get_text(), f'360° · {backend}')
        self.assertEqual(window.sphere.fov, sphere.MAX_FOV)
        window.zoom_at(2)
        self.assertEqual(window.sphere.fov, sphere.MAX_FOV / 2)
        window.zoom_at(0)
        self.assertEqual(window.sphere.fov, sphere.MAX_FOV)
        window.toggle_sphere()
        self.assertFalse(window.sphere_status.get_visible())
        window.toggle_side()
        self.wait(lambda: '720 × 360' in window.status.get_text())
        self.assertIsNone(window.sphere)
        window.mode(False)
        window.mode(True)
        self.assertIsNotNone(window.sphere)
        window.select(1 - window.index)
        self.wait(lambda: '400 × 200' in window.status.get_text())
        self.assertIsNone(window.sphere)
        window.set_preferences(auto_sphere=False)
        reopened = Viewer(path)
        self.addCleanup(reopened.destroy)
        self.wait(lambda: reopened.tagged_sphere is not None)
        self.assertIsNone(reopened.sphere)
        self.assertFalse(reopened.sphere_status.get_visible())
        reopened.toggle_sphere()
        self.assertIsNotNone(reopened.sphere)

    def test_rotate_copy_replace_and_stale_file(self):
        item, = images.scan(self.root)
        original = self.photo.read_bytes()
        copy = images.save_rotation(item, 1)
        self.assertEqual(images.dimensions(copy), (200, 400))
        self.assertEqual(self.photo.read_bytes(), original)
        with self.assertRaises(FileExistsError):
            images.save_rotation(item, 2)
        images.save_rotation(item, 3, replace=True)
        self.assertEqual(images.dimensions(self.photo), (200, 400))
        with self.assertRaises(ValueError):
            images.save_rotation(item, 3, replace=True)

    def test_rotation_keeps_position_and_reloads_pixels(self):
        for i in range(5):
            path = self.root / f'photo-{i}.png'
            images.operate('Copy', self.photo, path)
            os.utime(path, (100 + i, 100 + i))
        window = Viewer(self.root)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        window.select(3)
        window.mode(True)
        window.zoom_at(2)
        original = window.current
        order = [item[0] for item in window.items]

        def rotate(response):
            def choose():
                for dialog in Gtk.Window.list_toplevels():
                    if isinstance(dialog, Gtk.Dialog) and dialog.get_transient_for() == window:
                        if dialog.get_widget_for_response(response).get_sensitive():
                            dialog.response(response)
                            return False
                return True

            GLib.timeout_add(10, choose)
            window.rotate.clicked()
            self.wait(lambda: not window.busy and window.loaded.get((window.items[window.index], window.bounds)))
            self.assertTrue(window.view)
            self.assertEqual(window.zoom, 2)
            self.assertEqual(window.index, 3)
            self.assertEqual(window.selected, {3})
            return window.loaded[(window.items[3], window.bounds)]

        replaced = rotate(Gtk.ResponseType.APPLY)
        self.assertEqual([item[0] for item in window.items], order)
        self.assertGreater(replaced.get_height(), replaced.get_width())
        copy = rotate(Gtk.ResponseType.OK)
        self.assertEqual(window.current, images.rotated_path(original))
        self.assertEqual(window.items[4][0], original)
        self.assertGreater(copy.get_width(), copy.get_height())

    def test_gif_timing_loop_count_and_static_fallback(self):
        path = self.root / 'sample.gif'
        red = Image.new('RGB', (12, 8), 'red')
        blue = Image.new('RGB', (12, 8), 'blue')
        red.save(path)
        self.assertIsNone(next(frames(path), None))
        red.save(path, save_all=True, append_images=[blue], duration=[50, 120], loop=1)
        stream = frames(path)
        sequence = [next(stream) for _ in range(4)]
        self.assertEqual([delay for delay, _ in sequence], [50, 120, 50, 120])
        self.assertEqual([frame.get_pixels()[0] for _, frame in sequence], [255, 0, 255, 0])
        self.assertIsNone(next(stream, None))

    def test_gif_pause_resume_and_navigation(self):
        path = self.root / 'loop.GIF'
        red = Image.new('RGB', (8, 8), 'red')
        blue = Image.new('RGB', (8, 8), 'blue')
        red.save(path, save_all=True, append_images=[blue], duration=100, loop=0)
        window = Viewer(path)
        self.addCleanup(window.destroy)
        player = window.player
        self.wait(lambda: player.frame is not None)
        self.assertTrue(window.play_button.get_visible())
        frame = player.frame
        window.play_button.clicked()
        self.wait(lambda: player.timer is None and player.buffer is not None)
        self.assertIs(player.frame, frame)
        window.play_button.clicked()
        self.wait(lambda: player.frame is not frame)
        window.select(1 - window.index)
        self.assertIsNone(player.timer)
        self.assertIsNone(player.frame)
        self.assertFalse(window.play_button.get_visible())
        window.select(1 - window.index)
        self.wait(lambda: player.frame is not None)
        window.mode(False)
        self.assertIsNone(player.stream)
        self.assertIsNone(player.frame)

    def test_fullscreen_and_pointer_zoom(self):
        window = Viewer(self.photo)
        self.addCleanup(window.destroy)
        self.wait(lambda: not window.busy)
        window.fullscreen_view()
        self.assertFalse(window.side.get_visible())
        self.assertFalse(window.bar.get_visible())
        w, h = window.bounds
        window.zoom_at(2, w / 2 + 20, h / 2)
        self.assertEqual(window.pan_x, -20)
        window.zoom_at(0)
        self.assertEqual((window.zoom, window.pan_x), (1, 0))
        window.fullscreen_view()
        self.assertTrue(window.side.get_visible())
