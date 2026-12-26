"""Native source editor and a debounced, last-good PNG preview."""

from pathlib import Path

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from .diagram_source import SourceView
from .editor_size import size_editor
from .renderer import Renderer, bundle_id
from .storage import RenderCache, is_preview


PREVIEW_DELAY_MS = 250


class Editor(Gtk.Dialog):
    def __init__(self, parent, source, preview, on_save, *, insert=False):
        super().__init__(title='New Mermaid Diagram' if insert else 'Edit Mermaid Diagram',
                         transient_for=parent.get_toplevel(), modal=True, destroy_with_parent=True)
        width = size_editor(self, 900, 600)
        self.original = source
        self.on_save = on_save
        self.insert = insert
        self.renderer = None
        self.renderer_error = None
        self.inflight = None
        self.debounce = None
        self.rendered_source = None
        self.rendered_png = None
        self.pixbuf = None
        self.cache = RenderCache(Path(GLib.get_user_cache_dir()) / 'zim' / 'mermaid-zim', bundle_id())
        self.connect('delete-event', self._delete)

        self.text = SourceView('mermaid')
        self.buffer = self.text.get_buffer()
        self.buffer.set_text(source)
        self.buffer.place_cursor(self.buffer.get_end_iter())
        self.buffer.connect('changed', self._changed)
        self.image = Gtk.Image(halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin=8)
        self.placeholder = Gtk.Label(label='A preview appears here as you type.', wrap=True, margin=8)
        self.preview = Gtk.Stack()
        self.preview.add_named(self.placeholder, 'placeholder')
        scrolled, box = self._pane('Preview', self.image)
        self.preview.add_named(scrolled, 'diagram')
        box.pack_start(self.preview, True, True, 0)
        scrolled.connect('size-allocate', self._resize_image)
        self.preview.set_visible_child_name('placeholder')
        if preview is not None:
            try:
                self._set_pixbuf(GdkPixbuf.Pixbuf.new_from_file(str(preview)))
            except GLib.Error:
                pass

        _scrolled, source_pane = self._pane('Mermaid source', self.text, pack=True)
        panes = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, wide_handle=True)
        panes.pack1(source_pane, True, True)
        panes.pack2(box, True, True)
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
    def _pane(title, widget, *, pack=False):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin=8)
        box.pack_start(Gtk.Label(label=title, xalign=0), False, False, 0)
        scroll = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroll.add(widget)
        if pack:
            box.pack_start(scroll, True, True, 0)
        return scroll, box

    def _source(self):
        start, end = self.buffer.get_bounds()
        return self.buffer.get_text(start, end, True)

    def _set_pixbuf(self, pixbuf):
        self.pixbuf = pixbuf
        self.image.set_from_pixbuf(pixbuf)
        self.preview.set_visible_child_name('diagram')

    def _resize_image(self, _scroll, allocation):
        if self.pixbuf is None:
            return
        width = min(self.pixbuf.get_width(), max(1, allocation.width - 24))
        current = self.image.get_pixbuf()
        if current is None or current.get_width() != width:
            height = max(1, round(width * self.pixbuf.get_height() / self.pixbuf.get_width()))
            self.image.set_from_pixbuf(self.pixbuf.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR))

    def _status(self, message='', detail=None):
        self.status.set_text(message)
        self.status.set_tooltip_text(detail)

    def _changed(self, _buffer=None):
        self.save.set_sensitive(False)
        if self.debounce is not None:
            GLib.source_remove(self.debounce)
        self._status('Updating preview…')
        self.debounce = GLib.timeout_add(PREVIEW_DELAY_MS, self._after_delay)

    def _after_delay(self):
        self.debounce = None
        self._render_current()
        return GLib.SOURCE_REMOVE

    def _render_current(self):
        if self.debounce is not None:
            return
        source = self._source()
        if not source.strip():
            self._status('Enter Mermaid source to preview a diagram.')
            return
        if source == self.rendered_source:
            self.save.set_sensitive(True)
            self._status('Preview up to date')
            return
        png = self.cache.get(source)
        if png is not None and self._accept_preview(source, png):
            return
        if self.inflight is not None:
            return
        if self.renderer_error is not None:
            self._status(self.renderer_error)
        elif self.renderer is None:
            self._status('Starting Mermaid…')
            self.renderer = Renderer(self._render_current, self._renderer_failed)
            self.renderer.start()
        elif self.renderer.ready:
            self._status('Rendering preview…')
            self.inflight = source
            self.renderer.render(source, self._rendered)

    def _accept_preview(self, source, png):
        if not is_preview(png):
            return False
        loader = GdkPixbuf.PixbufLoader.new_with_type('png')
        try:
            loader.write(png)
            loader.close()
            pixbuf = loader.get_pixbuf()
        except GLib.Error:
            try:
                loader.close()
            except GLib.Error:
                pass
            return False
        if pixbuf is None:
            return False
        self.rendered_source, self.rendered_png = source, png
        self._set_pixbuf(pixbuf)
        self.save.set_sensitive(True)
        self._status('Preview up to date')
        return True

    def _rendered(self, png, error):
        source, self.inflight = self.inflight, None
        if source != self._source():
            self._render_current()
            return
        if png is not None and self._accept_preview(source, png):
            self.cache.put(source, png)
        else:
            # Keep the last good preview visible and never save stale pixels.
            error = error or 'Mermaid did not return a usable PNG.'
            summary = error.splitlines()[0][:180]
            self._status(summary, error)

    def _renderer_failed(self, error):
        self.inflight = None
        self.renderer_error = error
        if self._source() != self.rendered_source:
            self._status(error)

    def _save(self, _button):
        source = self._source()
        if source != self.rendered_source:
            return
        try:
            self.on_save(source, self.rendered_png)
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
                                       text='Discard unsaved Mermaid changes?')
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
        self.preview.set_visible_child_name('diagram' if self.pixbuf is not None else 'placeholder')
        self.text.grab_focus()
        self._render_current()
        try:
            return self.run() == Gtk.ResponseType.OK
        finally:
            if self.debounce is not None:
                GLib.source_remove(self.debounce)
            if self.renderer is not None:
                self.renderer.close()
            self.destroy()
