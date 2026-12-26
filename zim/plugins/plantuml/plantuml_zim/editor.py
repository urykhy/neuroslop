"""GTK source editor with a live, last-good PlantUML preview."""

from pathlib import Path

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk

from .diagram_source import SourceView
from .editor_size import size_editor
from .renderer import RenderJob, input_bytes, png_image, renderer_id
from .storage import PreviewCache


class Editor(Gtk.Dialog):
    def __init__(self, parent, source, preview, on_save, *, insert=False):
        super().__init__(title='New PlantUML Diagram' if insert else 'Edit PlantUML Diagram',
                         transient_for=parent.get_toplevel(), modal=True, destroy_with_parent=True)
        width = size_editor(self, 900, 600)
        self.original = source
        self.insert = insert
        self.on_save = on_save
        self.cache = PreviewCache(Path(GLib.get_user_cache_dir()) / 'zim' / 'plantuml-zim', renderer_id())
        self.timer = self.job = self.preview_png = self.preview_source = None
        self.connect('delete-event', self._delete)

        self.text = SourceView('plantuml')
        self.buffer = self.text.get_buffer()
        self.buffer.set_text(source)
        self.buffer.place_cursor(self.buffer.get_end_iter())
        self.buffer.connect('changed', self._changed)
        self.image = Gtk.Image(halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin=8)
        self.preview = Gtk.Stack()
        self.preview.add_named(Gtk.Label(label='A preview appears here as you type.', wrap=True, margin=8),
                               'placeholder')
        scroll = Gtk.ScrolledWindow()
        scroll.add(self.image)
        self.preview.add_named(scroll, 'image')
        if preview is not None and preview.is_file():
            self.image.set_from_file(str(preview))

        panes = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, wide_handle=True)
        panes.pack1(self._pane('PlantUML source', self.text, scroll=True), True, True)
        panes.pack2(self._pane('Preview', self.preview), True, True)
        panes.set_position(min(410, width // 2))
        self.get_content_area().pack_start(panes, True, True, 0)
        footer = Gtk.Box(spacing=8, margin=8)
        self.status = Gtk.Label(xalign=0, wrap=True, max_width_chars=62, selectable=True)
        close = Gtk.Button(label='Cancel' if insert else 'Close')
        close.connect('clicked', lambda _button: self._close())
        self.save = Gtk.Button(label='Insert Diagram' if insert else 'Save')
        self.save.get_style_context().add_class('suggested-action')
        self.save.set_sensitive(False)
        self.save.connect('clicked', self._save)
        keys = Gtk.AccelGroup()
        self.add_accel_group(keys)
        self.save.add_accelerator('clicked', keys, Gdk.KEY_s, Gdk.ModifierType.CONTROL_MASK,
                                  Gtk.AccelFlags.VISIBLE)
        footer.pack_start(self.status, True, True, 0)
        footer.pack_end(self.save, False, False, 0)
        footer.pack_end(close, False, False, 0)
        self.get_content_area().pack_end(footer, False, False, 0)

    @staticmethod
    def _pane(title, widget, scroll=False):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin=8)
        box.pack_start(Gtk.Label(label=title, xalign=0), False, False, 0)
        frame = Gtk.Frame(shadow_type=Gtk.ShadowType.IN)
        if scroll:
            window = Gtk.ScrolledWindow()
            window.add(widget)
            widget = window
        frame.add(widget)
        box.pack_start(frame, True, True, 0)
        return box

    def _source(self):
        start, end = self.buffer.get_bounds()
        return self.buffer.get_text(start, end, True)

    def _status(self, message, detail=None):
        self.status.set_text(message)
        self.status.set_tooltip_text(detail)

    def _changed(self, _buffer):
        self.save.set_sensitive(False)
        self._status('Updating preview…')
        if self.timer is not None:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(350, self._after_delay)

    def _after_delay(self):
        self.timer = None
        self._render_current()
        return GLib.SOURCE_REMOVE

    def _render_current(self):
        if self.timer is not None:
            return
        source = self._source()
        if not source.strip():
            self._status('Enter PlantUML source to preview a diagram.')
            return
        if source == self.preview_source:
            self.save.set_sensitive(True)
            self._status('Preview up to date')
            return
        try:
            input_bytes(source)
            cached = self.cache.read(source)
            if cached is not None and self._accept_preview(source, cached):
                return
            if self.job is None:
                self._status('Rendering preview…')
                self.job = RenderJob(source, lambda png, error: self._rendered(source, png, error))
        except (ValueError, OSError, GLib.Error) as error:
            self._error(str(error))

    def _accept_preview(self, source, png):
        try:
            png_image(png)
            stream = GLib.Bytes.new(png)
            pixbuf = GdkPixbuf.Pixbuf.new_from_stream(Gio.MemoryInputStream.new_from_bytes(stream), None)
        except (ValueError, GLib.Error):
            return False
        self.image.set_from_pixbuf(pixbuf)
        self.preview.set_visible_child_name('image')
        self.preview_source, self.preview_png = source, png
        self.save.set_sensitive(True)
        self._status('Preview up to date')
        return True

    def _rendered(self, source, png, error):
        self.job = None
        if source != self._source():
            self._render_current()
        elif png is not None and self._accept_preview(source, png):
            self.cache.write(source, png)
        else:
            self._error(error or 'PlantUML did not return a usable PNG.')

    def _error(self, detail):
        hint = next((line for line in detail.splitlines() if line), 'PlantUML failed to render.')
        self._status(hint[:180], detail)

    def _save(self, _button):
        source = self._source()
        if source != self.preview_source:
            return
        try:
            self.on_save(source, self.preview_png)
        except (OSError, ValueError) as error:
            self._status(f'Could not save: {error}')
            return
        if self.insert:
            self.response(Gtk.ResponseType.OK)
        else:
            self.original = source
            self._status('Saved · Zim preview updated')

    def _delete(self, _dialog, _event):
        self._close()
        return True

    def _close(self):
        if self._source() != self.original:
            prompt = Gtk.MessageDialog(transient_for=self, modal=True,
                                       message_type=Gtk.MessageType.QUESTION,
                                       text='Discard unsaved PlantUML changes?')
            prompt.add_button('Keep Editing', Gtk.ResponseType.CANCEL)
            prompt.add_button('Discard Changes', Gtk.ResponseType.YES)
            prompt.set_default_response(Gtk.ResponseType.CANCEL)
            try:
                if prompt.run() != Gtk.ResponseType.YES:
                    return
            finally:
                prompt.destroy()
        self.response(Gtk.ResponseType.CANCEL)

    def edit(self):
        self.show_all()
        self.preview.set_visible_child_name('image' if self.image.get_pixbuf() is not None else 'placeholder')
        self.text.grab_focus()
        self._render_current()
        try:
            return self.run() == Gtk.ResponseType.OK
        finally:
            if self.timer is not None:
                GLib.source_remove(self.timer)
            if self.job is not None:
                self.job.cancel()
            self.destroy()
