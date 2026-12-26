"""Exercise Mermaid preview, cache, and attachment integration in real Zim/GTK."""

import os
from pathlib import Path as FilePath
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import zim
from zim.formats.wiki import Dumper, Parser
from zim.gui.pageview import PageView
from zim.newfs import LocalFolder
from zim.notebook import Notebook, Path, init_notebook
from zim.plugins import PluginManager

from gi.repository import Gdk, GLib, Gtk
from zim.plugins.mermaid_zim import DEFAULT_SOURCE, editor, renderer


INVALID = 'flowchart LR\nA --> ['
CLASS = 'classDiagram\nclass ZimPage {\n +String label\n +save()\n}\nZimPage --> Attachment : Has preview\n'


class DrivenEditor(editor.Editor):
    mode = ''
    error = None

    def edit(self):
        area = self.get_display().get_monitor_at_window(self.get_transient_for().get_window()).get_workarea()
        width, height = self.get_default_size()
        assert width <= area.width and height <= area.height
        self.phase = 0
        ticks = GLib.timeout_add(60, self._step_guarded)
        timeout = GLib.timeout_add_seconds(25, self._timed_out)
        try:
            return super().edit()
        finally:
            GLib.source_remove(ticks)
            GLib.source_remove(timeout)

    def _timed_out(self):
        type(self).error = f'{self.mode}: {self.status.get_text()}'
        self.response(Gtk.ResponseType.CANCEL)
        return GLib.SOURCE_CONTINUE

    def _step_guarded(self):
        try:
            self._step()
        except Exception as error:
            type(self).error = error
            self.response(Gtk.ResponseType.CANCEL)
        return GLib.SOURCE_CONTINUE

    def _step(self):
        if self.mode == 'cancel-new' and self.save.get_sensitive():
            assert self.renderer is not None, 'Expected one render for the uncached template'
            tags = self.buffer.get_start_iter().get_tags()
            assert {tag.get_property('name') for tag in tags} == {'diagram-keyword'}
            # Reverse selection ending at the start of the final empty line.
            self.buffer.select_range(self.buffer.get_start_iter(), self.buffer.get_end_iter())
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.state = Gdk.ModifierType.CONTROL_MASK
            event.keyval = Gdk.KEY_bracketright
            assert self.text.emit('key-press-event', event)
            assert self._source() == '    flowchart LR\n        A[Start] --> B[Finish]\n'
            assert self.buffer.get_has_selection()
            event.keyval = Gdk.KEY_bracketleft
            assert self.text.emit('key-press-event', event)
            assert self._source() == DEFAULT_SOURCE
            self._close()
        elif self.mode == 'insert' and self.save.get_sensitive():
            assert self.renderer is None, 'Expected cache hit without launching WebKit'
            assert self.image.get_pixbuf() is not None
            self.save.clicked()
        elif self.mode == 'edit':
            if self.phase == 0 and self.save.get_sensitive():
                self.phase = 1
                self.before = self.rendered_png
                self.buffer.set_text(INVALID)
            elif self.phase == 1 and 'Parse error' in self.status.get_text():
                self.phase = 2
                assert not self.save.get_sensitive()
                assert self.rendered_png == self.before and self.image.get_pixbuf() is not None
                self.buffer.set_text(CLASS)
            elif self.phase == 2 and self.save.get_sensitive():
                self.phase = 3
                assert self.rendered_source == CLASS and self.rendered_png != self.before
                self.save.clicked()
                assert self.original == CLASS
                self._close()
        elif self.mode == 'discard':
            if self.phase == 0 and self.save.get_sensitive():
                self.phase = 1
                assert self.renderer is None, 'Expected the saved class diagram in cache'
                self.buffer.set_text(DEFAULT_SOURCE)
            elif self.phase == 1 and self.save.get_sensitive():
                self.phase = 2
                assert self.renderer is None, 'Expected the previous flowchart in cache'
                def discard():
                    for window in Gtk.Window.list_toplevels():
                        if isinstance(window, Gtk.MessageDialog) and window.get_transient_for() == self:
                            window.response(Gtk.ResponseType.YES)
                    return GLib.SOURCE_REMOVE
                GLib.idle_add(discard)
                self._close()


def offline_start(self):
    webkit = renderer.WebKit2
    proxy = webkit.NetworkProxySettings.new('http://127.0.0.1:1', None)
    self.context.get_website_data_manager().set_network_proxy_settings(webkit.NetworkProxyMode.CUSTOM, proxy)
    start(self)


def exercise(folder):
    assert zim.__version__ == '0.76.3', zim.__version__
    assert 'mermaid_zim' in PluginManager.list_installed_plugins()
    assert PluginManager.load_plugin('mermaid_zim')
    init_notebook(folder, 'Mermaid smoke test')
    notebook = Notebook.new_from_dir(folder)
    page = notebook.get_page(Path('Test'))
    page.parse('wiki', '')
    notebook.store_page(page)
    window = Gtk.Window(default_width=800, default_height=600)
    view = PageView(notebook, SimpleNamespace(open_page=lambda *args: None))
    view.set_page(page)
    window.add(view)
    window.show_all()
    attachments = FilePath(notebook.get_attachments_dir(page).path)
    source = attachments / 'mermaid-diagram.mmd'
    png = attachments / 'mermaid-diagram.png'

    def invoke(mode, action):
        DrivenEditor.mode = mode
        action()
        assert not DrivenEditor.error, DrivenEditor.error

    insert = view.get_action_group('pageview').lookup_action('insert_image_mermaid')
    assert insert is not None
    invoke('cancel-new', lambda: insert.activate(None))
    assert not attachments.exists()
    invoke('insert', lambda: insert.activate(None))
    assert source.read_text(encoding='utf-8') == DEFAULT_SOURCE
    initial_png = png.read_bytes()
    buffer = view.textview.get_buffer()
    syntax = ''.join(Dumper().dump(buffer.get_parsetree()))
    assert '{{./mermaid-diagram.png?type=mermaid}}' in syntax

    # This is the same page markup and attachment format the built-in plugin uses.
    buffer.set_parsetree(Parser().parse(syntax))
    anchor = buffer.get_objectanchor(buffer.get_start_iter())
    widget = anchor.get_widgets()[0]
    before = bytes(widget.image.get_pixbuf().get_pixels())

    def edit():
        assert view.edit_object(iter=buffer.get_start_iter())

    invoke('edit', edit)
    assert source.read_text(encoding='utf-8') == CLASS
    class_png = png.read_bytes()
    assert class_png != initial_png
    assert bytes(widget.image.get_pixbuf().get_pixels()) != before
    invoke('discard', edit)
    assert source.read_text(encoding='utf-8') == CLASS and png.read_bytes() == class_png
    window.destroy()


if __name__ == '__main__':
    if not all(os.environ.get('XDG_' + name + '_HOME') for name in ('CONFIG', 'DATA', 'CACHE')):
        raise SystemExit('Use temporary XDG config, data, and cache directories (see README).')
    start = renderer.Renderer.start
    with TemporaryDirectory() as directory, patch.object(editor, 'Editor', DrivenEditor), \
            patch.object(renderer.Renderer, 'start', offline_start):
        exercise(LocalFolder(directory))
    print('Mermaid GTK smoke test passed: insert, cache, parse error, edit, discard, and inline preview')
