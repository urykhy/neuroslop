"""Exercise the installed plugin with real Zim, GTK, and WebKit (see README)."""

import json
import os
from pathlib import Path as FilePath
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import zim
from zim.formats.wiki import Dumper
from zim.gui.pageview import PageView
from zim.newfs import LocalFolder
from zim.notebook import Notebook, Path, init_notebook
from zim.plugins import PluginManager

from gi.repository import GLib, Gtk
from zim.plugins.excalidraw_zim import EMPTY_SCENE
from zim.plugins.excalidraw_zim import editor


# A real text element exercises the bundled font path and non-empty PNG export.
SEED = json.loads(EMPTY_SCENE)
SEED['elements'] = [{
    'id': 'offline-text', 'type': 'text', 'x': 0, 'y': 0, 'width': 160, 'height': 25,
    'text': 'Offline text', 'originalText': 'Offline text', 'fontSize': 20, 'fontFamily': 5,
    'textAlign': 'left', 'verticalAlign': 'top', 'lineHeight': 1.25,
}]


class DrivenEditor(editor.Editor):
    mode = None
    error = None
    saw_dirty = False

    def __init__(self, parent, scene, on_save, *, insert=False):
        if self.mode == 'insert':
            scene = json.dumps(SEED)
        super().__init__(parent, scene, on_save, insert=insert)
        # A dead proxy makes HTTP(S) unavailable without needing a network namespace.
        proxy = editor.WebKit2.NetworkProxySettings.new('http://127.0.0.1:1', None)
        self.context.get_website_data_manager().set_network_proxy_settings(
            editor.WebKit2.NetworkProxyMode.CUSTOM, proxy)
        self.web.get_settings().set_enable_write_console_messages_to_stdout(True)

    def edit(self):
        area = self.get_display().get_monitor_at_window(self.get_transient_for().get_window()).get_workarea()
        width, height = self.get_default_size()
        assert width <= area.width and height <= area.height
        timeout = GLib.timeout_add_seconds(20, self._timed_out)
        try:
            return super().edit()
        finally:
            GLib.source_remove(timeout)

    def _timed_out(self):
        type(self).error = f'{self.mode}: {self.status.get_text()}'
        self.response(Gtk.ResponseType.CANCEL)
        return GLib.SOURCE_CONTINUE  # edit() removes the source after the nested loop exits

    def _message(self, manager, result):
        message = json.loads(result.get_js_value().to_string())
        super()._message(manager, result)
        if message['kind'] == 'ready':
            if self.mode in ('cancel-new', 'close-clean'):
                self._close()
            elif self.mode == 'insert':
                self.save.clicked()
            elif self.mode in ('edit', 'discard'):
                # Drive Excalidraw's real select-all and delete actions.
                self._evaluate('''
                    document.dispatchEvent(new KeyboardEvent('keydown',
                        {key:'a', code:'KeyA', ctrlKey:true, bubbles:true, cancelable:true}));
                    requestAnimationFrame(() => document.dispatchEvent(new KeyboardEvent('keydown',
                        {key:'Delete', code:'Delete', bubbles:true, cancelable:true})));
                    void 0
                ''')
                GLib.timeout_add(200, self._after_edit)
        elif message['kind'] == 'saved':
            self._close()

    def _after_edit(self):
        if self.mode == 'discard':
            self._close()
        else:
            self._evaluate('''
                document.dispatchEvent(new KeyboardEvent('keydown',
                    {key:'s', code:'KeyS', ctrlKey:true, bubbles:true, cancelable:true}));
                void 0
            ''')
        return GLib.SOURCE_REMOVE

    def _discard(self):
        type(self).saw_dirty = True

        def click_discard():
            for window in Gtk.Window.list_toplevels():
                if isinstance(window, Gtk.MessageDialog) and window.get_transient_for() == self:
                    window.response(Gtk.ResponseType.YES)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(click_discard)
        return super()._discard()


def main(folder):
    assert zim.__version__ == '0.76.3', zim.__version__
    assert 'excalidraw_zim' in PluginManager.list_installed_plugins()
    assert PluginManager.load_plugin('excalidraw_zim')
    init_notebook(folder, 'Excalidraw smoke test')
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
    src = attachments / 'drawing.excalidraw'
    png = attachments / 'drawing.png'

    def invoke(mode, action):
        DrivenEditor.mode = mode
        DrivenEditor.saw_dirty = False
        action()
        assert not DrivenEditor.error, DrivenEditor.error

    insert = view.get_action_group('pageview').lookup_action('insert_image_excalidraw')
    assert insert is not None, 'The plugin did not register its Insert menu action'
    buffer = view.textview.get_buffer()
    invoke('cancel-new', lambda: insert.activate(None))
    assert not attachments.exists()
    assert 'type=excalidraw' not in ''.join(Dumper().dump(buffer.get_parsetree()))

    invoke('insert', lambda: insert.activate(None))
    original_scene = src.read_bytes()
    original_png = png.read_bytes()
    assert json.loads(original_scene)['elements'][0]['text'] == 'Offline text'
    assert original_png.startswith(b'\x89PNG\r\n\x1a\n')
    tree = buffer.get_parsetree()
    assert '{{./drawing.png?type=excalidraw}}' in ''.join(Dumper().dump(tree))

    # Reload wiki syntax into the page buffer and reopen the embedded preview.
    from zim.formats.wiki import Parser
    buffer.set_parsetree(Parser().parse(''.join(Dumper().dump(tree))))
    anchor = buffer.get_objectanchor(buffer.get_start_iter())
    widget = anchor.get_widgets()[0]
    assert widget.image.get_pixbuf() is not None
    original_width = widget.image.get_pixbuf().get_width()

    def edit():
        assert view.edit_object(iter=buffer.get_start_iter())

    invoke('close-clean', edit)
    assert not DrivenEditor.saw_dirty
    invoke('discard', edit)
    assert DrivenEditor.saw_dirty
    assert src.read_bytes() == original_scene and png.read_bytes() == original_png

    invoke('edit', edit)
    assert not DrivenEditor.saw_dirty, 'Saving did not reset the dirty state'
    assert json.loads(src.read_bytes())['elements'] == []
    assert png.read_bytes() != original_png
    assert widget.image.get_pixbuf().get_width() == 160 != original_width
    window.destroy()


if __name__ == '__main__':
    if not os.environ.get('XDG_DATA_HOME') or not os.environ.get('XDG_CONFIG_HOME'):
        raise SystemExit('Use temporary XDG_DATA_HOME and XDG_CONFIG_HOME (see README).')
    with TemporaryDirectory() as directory, patch.object(editor, 'Editor', DrivenEditor):
        main(LocalFolder(directory))
    print('GTK smoke test passed: insert, reopen, cancel, discard, save, and inline preview refresh')
