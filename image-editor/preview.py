"""A GTK file chooser preview with at most one active decode per dialog."""
import threading
from pathlib import Path

from gi.repository import GLib, Gtk

from document import pixbuf, thumbnail


class FilePreview(Gtk.Box):
    def __init__(self, chooser, limit):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                         valign=Gtk.Align.CENTER, margin=8)
        self.limit = limit
        self.image = Gtk.Image(width_request=limit)
        self.caption = Gtk.Label(label='Select an image')
        self.caption.get_style_context().add_class('dim-label')
        self.add(self.image)
        self.add(self.caption)
        self.filename = None
        self.loading = False
        self.closed = False
        self.show_all()
        chooser.set_preview_widget(self)
        chooser.set_use_preview_label(False)
        chooser.set_preview_widget_active(True)
        chooser.connect('update-preview', self.update_preview)
        chooser.connect('destroy', self.close_preview)

    def close_preview(self, *_):
        self.closed = True

    def update_preview(self, chooser):
        if self.closed:
            return
        self.filename = chooser.get_preview_filename()
        self.image.clear()
        self.caption.set_text('Loading…' if self.filename else 'Select an image')
        if self.filename and not self.loading:
            self.start()

    def start(self):
        self.loading = True
        threading.Thread(target=self.decode, args=(self.filename,), daemon=True).start()

    def decode(self, filename):
        image, caption = None, 'Select an image'
        try:
            if Path(filename).is_file():
                image, caption = thumbnail(filename, self.limit)
        except Exception:
            # Unsupported or unreadable files should never interrupt browsing.
            caption = 'Preview unavailable'
        GLib.idle_add(self.display, filename, image, caption)

    def display(self, filename, image, caption):
        self.loading = False
        if self.closed:
            return
        if self.filename != filename:
            if self.filename:
                self.start()
            return
        if image is not None:
            self.image.set_from_pixbuf(pixbuf(image))
        self.caption.set_text(caption)
