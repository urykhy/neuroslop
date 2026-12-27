"""Recent file popover. Only decode thumbnails while it is open."""
import threading
from pathlib import Path

from gi.repository import GLib, Gtk, Pango

from document import pixbuf, thumbnail
from toolbar import button


class RecentFiles(Gtk.Popover):
    def __init__(self, editor):
        anchor = editor.open_button if editor.open_button.get_mapped() else editor.canvas
        super().__init__(relative_to=anchor, position=Gtk.PositionType.RIGHT)
        self.editor = editor
        self.stop = threading.Event()
        self.connect('closed', lambda *_: self.destroy())
        self.connect('destroy', lambda *_: self.stop.set())
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin=10, spacing=6)
        self.add(panel)
        title = Gtk.Label(xalign=0, margin_start=6)
        title.set_markup('<b>Recent files</b>')
        panel.add(title)
        self.paths = editor.settings.recent()
        self.rows = {}
        self.scroll = Gtk.ScrolledWindow(width_request=322, height_request=min(
            max(110, editor.get_allocated_height()-180), max(1, len(self.paths))*58))
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        panel.add(self.scroll)
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.scroll.add(rows)
        for path in self.paths:
            self.add_file(rows, path)
        self.empty = Gtk.Label(label='No recent images', margin=12)
        self.empty.get_style_context().add_class('dim-label')
        panel.add(self.empty)
        panel.add(Gtk.Separator())
        footer = Gtk.Box(spacing=8)
        panel.add(footer)
        button(footer, 'Open image…', lambda: self.open(None), 'Open image (Ctrl+O)')
        footer.pack_start(Gtk.Box(), True, True, 0)
        self.clear = button(footer, 'Clear list', self.forget, 'Clear recent files without deleting images')
        panel.show_all()
        self.update_empty()
        if self.paths:
            threading.Thread(target=self.decode, daemon=True).start()

    def add_file(self, rows, path):
        row = Gtk.Box(spacing=4, height_request=58)
        rows.add(row)
        content = Gtk.Box(spacing=10)
        icon = Gtk.Image.new_from_icon_name('image-x-generic-symbolic', Gtk.IconSize.BUTTON)
        icon.set_size_request(44, 44)
        content.add(icon)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        content.add(labels)
        labels.add(Gtk.Label(label=path.name, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE))
        directory = path.parent
        if directory.is_relative_to(Path.home()):
            directory = Path('~') / directory.relative_to(Path.home())
        detail = Gtk.Label(label=str(directory), xalign=0, ellipsize=Pango.EllipsizeMode.START)
        detail.get_style_context().add_class('dim-label')
        labels.add(detail)
        entry = button(row, content, lambda: self.open(path), str(path))
        row.set_child_packing(entry, True, True, 0, Gtk.PackType.START)
        remove = Gtk.Image.new_from_icon_name('window-close-symbolic', Gtk.IconSize.MENU)
        button(row, remove, lambda: self.forget(path), 'Remove from recent files')
        self.rows[path] = row, entry, icon, detail

    def update_empty(self):
        self.empty.set_visible(not self.rows)
        self.scroll.set_visible(bool(self.rows))
        self.clear.set_sensitive(bool(self.rows))

    def open(self, path):
        self.popdown()
        self.editor.open(path)

    def forget(self, path=None):
        self.editor.settings.forget(path)
        for key in list(self.rows) if path is None else [path]:
            self.rows.pop(key)[0].destroy()
        self.update_empty()

    def decode(self):
        for path in self.paths:
            if self.stop.is_set():
                return
            image = None
            try:
                if path.is_file():
                    image, _ = thumbnail(path, 44)
            except Exception:
                pass  # Files may have moved or become unreadable since opening.
            GLib.idle_add(self.display, path, image)

    def display(self, path, image):
        if self.stop.is_set() or path not in self.rows:
            return
        _, entry, icon, detail = self.rows[path]
        if image is None:
            detail.set_text('Unavailable · ' + detail.get_text())
            detail.set_ellipsize(Pango.EllipsizeMode.END)
            entry.set_sensitive(False)
        else:
            icon.set_from_pixbuf(pixbuf(image))
