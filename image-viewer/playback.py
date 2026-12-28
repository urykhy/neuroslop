"""Stream one GIF at a time, keeping at most one decoded frame ahead."""

import gi

gi.require_version('GdkPixbuf', '2.0')
from gi.repository import GdkPixbuf, GLib
from PIL import Image


def frames(path):
    with Image.open(path) as gif:
        if gif.format != 'GIF' or not gif.is_animated or gif.width * gif.height > 64_000_000:
            return
        repeats = gif.info.get('loop')  # absent: once; zero: forever
        cycle = 0
        while True:
            index = 0
            while True:
                try:
                    # Sequential seeking lets Pillow apply transparency and disposal.
                    gif.seek(index)
                except EOFError:
                    break
                delay = max(20, gif.info.get('duration') or 100)
                frame = gif.convert('RGBA')
                frame.thumbnail((4096, 4096))
                data = GLib.Bytes.new(frame.tobytes())
                yield delay, GdkPixbuf.Pixbuf.new_from_bytes(
                    data, GdkPixbuf.Colorspace.RGB, True, 8, frame.width, frame.height, frame.width * 4)
                index += 1
            if repeats is None or (repeats and cycle >= repeats):
                return
            cycle += 1


class GifPlayer:
    def __init__(self, submit, changed):
        self.submit = submit
        self.changed = changed
        self.item = self.stream = self.timer = None
        self.frame = self.buffer = None
        self.paused = self.finished = False

    def stop(self):
        if self.timer:
            GLib.source_remove(self.timer)
        # A worker may still be inside next(). Drop our reference rather than
        # closing a running generator, and ignore its late callback.
        self.item = self.stream = self.timer = None
        self.frame = self.buffer = None
        self.paused = self.finished = False

    def select(self, item):
        if item == self.item:
            return
        self.stop()
        self.item = item
        if item:
            self.stream = frames(item[0])
            self.prefetch()
        self.changed()

    def prefetch(self):
        stream = self.stream

        def ready(future):
            if stream is not self.stream:
                return
            self.buffer = None if future.exception() else future.result()
            if self.buffer is None:
                self.finished = True
                self.changed()
            elif not self.timer and not self.paused:
                self.advance()

        self.submit(lambda: next(stream, None) if stream is self.stream else None, ready)

    def advance(self):
        self.timer = None
        if not self.buffer or self.paused:
            return
        delay, self.frame = self.buffer
        self.buffer = None
        self.changed()
        self.timer = GLib.timeout_add(delay, self.advance)
        self.prefetch()

    def toggle(self):
        if not self.frame:
            return
        if self.finished:
            item = self.item
            self.stop()
            self.select(item)
        else:
            self.paused = not self.paused
            if not self.paused and not self.timer:
                self.advance()
            self.changed()
