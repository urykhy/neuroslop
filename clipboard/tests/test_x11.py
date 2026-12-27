"""Integration tests on an isolated X server (no Fluxbox or xclip needed)."""

import os
import random
import runpy
import select
import struct
import subprocess
import sys
import time
import unittest
import zlib
from collections import deque

from Xlib import X, Xatom, display
from Xlib.protocol import event


APP = sys.argv.pop(1)


def make_png(width, height):
    def chunk(name, data):
        return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))

    rng = random.Random(42)
    scanlines = b''.join(b'\0' + rng.randbytes(width * 3) for _ in range(height))
    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(scanlines)) + chunk(b'IEND', b'')


class X11Tests(unittest.TestCase):
    def setUp(self):
        self.dpy = display.Display()
        self.addCleanup(self.dpy.close)
        self.root = self.dpy.screen().root
        self.reader = self.window()
        (self.clip, self.targets, self.utf8, self.incr, self.prop, self.lock, self.png,
         self.html, self.uri, self.file_copy) = (
            self.dpy.intern_atom(n) for n in ('CLIPBOARD', 'TARGETS', 'UTF8_STRING', 'INCR',
                                              '_TEST_DATA', '_XSELECTION_SYNC_INSTANCE', 'image/png',
                                              'text/html', 'text/uri-list',
                                              'x-special/gnome-copied-files'))
        self.offers = {}
        self.streams = {}

    def start_app(self):
        proc = subprocess.Popen([sys.executable, APP], env={**os.environ, 'GDK_BACKEND': 'x11'})

        def cleanup():
            proc.terminate()
            proc.wait(timeout=3)

        self.addCleanup(cleanup)
        self.manager = self.until(lambda: self.dpy.get_selection_owner(self.lock))

    def window(self):
        return self.root.create_window(0, 0, 1, 1, 0, 0, X.InputOnly, X.CopyFromParent,
                                       event_mask=X.PropertyChangeMask)

    def offer(self, selection, data, *, target=None, extras=(), incremental=False, stall=False):
        owner = self.window()
        self.offers[owner.id] = (data, target or self.utf8, extras, incremental, stall)
        owner.set_selection_owner(selection, X.CurrentTime)
        self.dpy.sync()
        return owner

    def until(self, condition, on_event=lambda _e: None):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            while self.dpy.pending_events():
                e = self.dpy.next_event()
                self.respond(e)
                on_event(e)
            result = condition()
            if result:
                return result
            select.select([self.dpy.fileno()], [], [], .01)
        self.fail('timed out waiting for an X11 event or selection owner')

    def respond(self, e):
        if e.type == X.SelectionRequest and e.owner.id in self.offers:
            data, target, extras, incremental, stall = self.offers[e.owner.id]
            if stall:
                return
            prop = e.property or e.target
            if e.target == self.targets:
                targets = [self.targets, target, *extras]
                e.requestor.change_property(prop, Xatom.ATOM, 32, targets)
            elif e.target == target:
                if incremental:
                    e.requestor.change_attributes(event_mask=X.PropertyChangeMask)
                    self.streams[(e.requestor.id, prop)] = (target, data)
                    e.requestor.change_property(prop, self.incr, 32, [len(data)])
                else:
                    e.requestor.change_property(prop, target, 8, data)
            else:
                prop = X.NONE
            e.requestor.send_event(event.SelectionNotify(requestor=e.requestor, time=e.time,
                                                         selection=e.selection, target=e.target,
                                                         property=prop))
        elif e.type == X.PropertyNotify and e.state == X.PropertyDelete:
            key = e.window.id, e.atom
            if key in self.streams:
                target, data = self.streams[key]
                e.window.change_property(e.atom, target, 8, data[:32768])
                if data:
                    self.streams[key] = target, data[32768:]
                else:
                    del self.streams[key]
        self.dpy.flush()

    def mirrored(self, *selections):
        self.until(lambda: all(self.dpy.get_selection_owner(s) == self.manager for s in selections))

    def read_selection(self, selection, target=None):
        target = target or self.utf8
        ready = False
        incremental = False
        data = bytearray()

        def read():
            return self.reader.get_property(self.prop, X.AnyPropertyType, 0, 262144, delete=True)

        def receive(e):
            nonlocal ready, incremental
            if e.type == X.SelectionNotify and e.requestor == self.reader:
                value = read()
                if e.property == X.NONE:
                    ready = True
                    return
                self.assertIsNotNone(value)
                incremental = value.property_type == self.incr
                if not incremental:
                    self.assertEqual(value.property_type, target)
                    data.extend(value.value)
                    ready = True
            elif (incremental and e.type == X.PropertyNotify and e.window == self.reader
                  and e.atom == self.prop and e.state == X.PropertyNewValue):
                value = read()
                self.assertEqual(value.property_type, target)
                data.extend(value.value)
                ready = not value.value

        self.reader.convert_selection(selection, target, self.prop, X.CurrentTime)
        self.dpy.flush()
        self.until(lambda: ready, receive)
        return bytes(data)

    def check_direction_and_source_exit(self, source, dest, text):
        self.start_app()
        owner = self.offer(source, text.encode())
        self.mirrored(dest)
        self.assertEqual(self.dpy.get_selection_owner(source), owner)
        owner.destroy()
        self.mirrored(source)
        self.assertEqual(self.read_selection(dest), text.encode())
        self.assertEqual(self.read_selection(source), text.encode())

    def test_clipboard_to_primary(self):
        self.check_direction_and_source_exit(self.clip, Xatom.PRIMARY, 'λ copied')

    def test_browser_text_with_html_is_mirrored_as_plain_text(self):
        self.start_app()
        html_context = self.dpy.intern_atom('text/_moz_htmlcontext')
        data = 'λ copied from a browser'.encode()
        owner = self.offer(self.clip, data, extras=(self.html, html_context))
        self.mirrored(Xatom.PRIMARY)
        self.assertEqual(self.dpy.get_selection_owner(self.clip), owner)
        self.assertEqual(self.read_selection(Xatom.PRIMARY), data)
        self.assertEqual(self.read_selection(Xatom.PRIMARY, self.html), b'')
        owner.destroy()
        self.mirrored(self.clip)
        self.assertEqual(self.read_selection(self.clip), data)

    def test_primary_to_clipboard(self):
        self.check_direction_and_source_exit(Xatom.PRIMARY, self.clip, '選択\nsecond line')

    def test_browser_highlight_with_extra_formats(self):
        self.start_app()
        private = self.dpy.intern_atom('application/x-browser-metadata')
        owner = self.offer(Xatom.PRIMARY, b'word', extras=(self.html, private))
        self.mirrored(self.clip)
        self.assertEqual(self.dpy.get_selection_owner(Xatom.PRIMARY), owner)
        self.assertEqual(self.read_selection(self.clip), b'word')
        self.assertEqual(self.read_selection(self.clip, private), b'')

    def test_webkitgtk_text_with_custom_pasteboard_data(self):
        self.start_app()
        names = ('MULTIPLE', 'TIMESTAMP', 'SAVE_TARGETS', 'TEXT', 'COMPOUND_TEXT',
                 'text/plain', 'text/plain;charset=utf-8',
                 'org.webkitgtk.WebKit.custom-pasteboard-data')
        extras = (Xatom.STRING, *(self.dpy.intern_atom(name) for name in names))
        data = b'copied from WebKitGTK'
        owner = self.offer(self.clip, data, extras=extras)
        self.mirrored(Xatom.PRIMARY)
        self.assertEqual(self.dpy.get_selection_owner(self.clip), owner)
        self.assertEqual(self.read_selection(Xatom.PRIMARY), data)
        self.assertEqual(self.read_selection(Xatom.PRIMARY, extras[-1]), b'')

    def test_new_copy_does_not_wait_for_old_owner(self):
        self.start_app()
        slow = self.offer(Xatom.PRIMARY, b'old', stall=True)
        asked = []
        self.until(lambda: asked, lambda e: asked.append(e) if e.type == X.SelectionRequest else None)
        self.offer(self.clip, b'new')
        self.mirrored(Xatom.PRIMARY)
        self.assertEqual(self.read_selection(Xatom.PRIMARY), b'new')
        # A late reply to the cancelled request must not be used.
        self.assertEqual(asked[0].owner, slow)

    def test_large_copy_in_both_protocol_directions(self):
        self.start_app()
        data = b'x' * (1024 * 1024)
        self.offer(self.clip, data, incremental=True)
        self.mirrored(Xatom.PRIMARY)
        self.assertEqual(self.read_selection(Xatom.PRIMARY), data)

    def test_png_sync_direct_and_incremental(self):
        self.start_app()
        data = make_png(8, 4)
        # A browser can offer an image alongside its source URL and markup.
        self.offer(Xatom.PRIMARY, data, target=self.png, extras=(self.uri, self.html))
        self.mirrored(self.clip)
        self.assertEqual(self.read_selection(self.clip, self.png), data)
        self.assertEqual(self.read_selection(self.clip), b'')  # No fabricated text target.

        data = make_png(700, 600)
        source = self.offer(self.clip, data, target=self.png, incremental=True)
        self.mirrored(Xatom.PRIMARY)
        self.assertEqual(self.read_selection(Xatom.PRIMARY, self.png), data)
        source.destroy()
        self.mirrored(self.clip)
        self.assertEqual(self.read_selection(self.clip, self.png), data)

    def test_leaves_file_copy_with_thumbnail_alone(self):
        self.start_app()
        owner = self.offer(self.clip, make_png(4, 4), target=self.png,
                           extras=(self.uri, self.file_copy))
        self.assertTrue(self.read_selection(self.clip, self.png))
        self.assertEqual(self.dpy.get_selection_owner(self.clip), owner)
        self.assertEqual(self.dpy.get_selection_owner(Xatom.PRIMARY), X.NONE)

    def test_leaves_non_text_and_existing_owners_alone(self):
        old = self.offer(Xatom.PRIMARY, b'before launch')
        self.start_app()
        mixed = self.offer(self.clip, b'text plus URIs', extras=(self.html, self.uri))
        seen = []
        self.until(lambda: seen, lambda e: seen.append(e) if e.type == X.SelectionRequest else None)
        self.assertEqual(self.read_selection(self.clip), b'text plus URIs')
        self.assertEqual(self.dpy.get_selection_owner(self.clip), mixed)
        self.assertEqual(self.dpy.get_selection_owner(Xatom.PRIMARY), old)

    def test_single_instance(self):
        self.start_app()
        result = subprocess.run([sys.executable, APP], capture_output=True, timeout=3)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b'already running', result.stderr)


class HistoryTests(unittest.TestCase):
    def test_mixed_history_keeps_latest_marker_and_preview_columns(self):
        app = runpy.run_path(APP)
        thumbnails = deque()
        png = app['Item'](make_png(24, 16), (24, 16))
        newest = app['history_row'](png, True, thumbnails)
        older = app['history_row'](app['Item'](b'first\nsecond'), False, thumbnails)
        self.assertEqual(newest.get_accessible().get_name(), 'Latest: PNG · 24 × 16')
        self.assertEqual(older.get_accessible().get_name(), 'first second')
        marker, label, image = newest.get_child().get_children()
        self.assertEqual(marker.get_opacity(), 1)
        self.assertEqual(label.get_text(), 'PNG · 24 × 16')
        self.assertEqual(list(thumbnails), [(image, png.data)])
        marker, label = older.get_child().get_children()
        self.assertEqual(marker.get_opacity(), 0)
        self.assertEqual(label.get_text(), 'first second')

    def test_expanding_text_replaces_only_the_newest_item(self):
        app = runpy.run_path(APP)
        sync = app['SelectionSync'].__new__(app['SelectionSync'])
        sync.selections = ()
        item = app['Item']
        older, previous, expanded = map(item, (b'left', b'middle', b'left middle right'))
        sync.history = deque([previous, older])
        sync.publish(expanded, 0, collapse_expansion=True)
        self.assertEqual(list(sync.history), [expanded, older])

        sync.publish(previous, 0, collapse_expansion=True)
        self.assertEqual(list(sync.history), [previous, expanded, older])
        sync.publish(item(expanded.data), 0, collapse_expansion=True)
        self.assertEqual(list(sync.history), [expanded, older])
        self.assertIs(sync.history[0], expanded)

    def test_expansion_does_not_apply_to_images_or_history_picks(self):
        app = runpy.run_path(APP)
        sync = app['SelectionSync'].__new__(app['SelectionSync'])
        sync.selections = ()
        item = app['Item']
        short, long = item(b'text'), item(b'more text')
        sync.history = deque([short, long])
        sync.publish(long, 0)
        self.assertEqual(list(sync.history), [long, short])

        image = item(long.data, (1, 1))
        sync.history = deque([short])
        sync.publish(image, 0, collapse_expansion=True)
        self.assertEqual(list(sync.history), [image, short])

    def test_deduplicate_and_evict_by_total_size(self):
        app = runpy.run_path(APP)
        sync = app['SelectionSync'].__new__(app['SelectionSync'])
        sync.history = deque()
        sync.selections = ()
        item = app['Item']
        one = item(b'a' * (7 * 1024 * 1024), (1, 1))
        two = item(b'b' * (6 * 1024 * 1024), (1, 1))
        sync.publish(one, 0)
        sync.publish(two, 0)
        self.assertEqual(list(sync.history), [two])
        sync.publish(item(bytes(bytearray(two.data)), two.dimensions), 0)
        self.assertEqual(len(sync.history), 1)
        self.assertIs(sync.history[0], two)
        for i in range(12):
            sync.publish(item(str(i).encode()), 0)
        self.assertEqual([entry.data for entry in sync.history],
                         [str(i).encode() for i in range(11, 1, -1)])


if __name__ == '__main__':
    unittest.main()
