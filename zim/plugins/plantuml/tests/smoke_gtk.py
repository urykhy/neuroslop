"""Exercise the installed plugin and actual PlantUML subprocess in Zim."""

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

from gi.repository import GLib, Gtk
from zim.plugins.plantuml_zim import DEFAULT_SOURCE, editor


INVALID = '@startuml\nabc !!!\n@enduml\n'
CLASS = '@startuml\nclass Page\nclass Notebook\nNotebook --> Page\n@enduml\n'


class DrivenEditor(editor.Editor):
    mode = ''
    error = None

    def edit(self):
        area = self.get_display().get_monitor_at_window(self.get_transient_for().get_window()).get_workarea()
        width, height = self.get_default_size()
        assert width <= area.width and height <= area.height
        self.phase = 0
        ticks = GLib.timeout_add(60, self._step_guarded)
        timeout = GLib.timeout_add_seconds(30, self._timeout)
        try:
            return super().edit()
        finally:
            GLib.source_remove(ticks)
            GLib.source_remove(timeout)

    def _timeout(self):
        type(self).error = AssertionError(f'{self.mode}: {self.status.get_text()}')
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
        if self.mode == 'cancel' and self.save.get_sensitive():
            self._close()
        elif self.mode == 'insert' and self.save.get_sensitive():
            self.save.clicked()
        elif self.mode == 'edit':
            if self.phase == 0 and self.save.get_sensitive():
                self.before = self.preview_png
                self.phase = 1
                self.buffer.set_text(INVALID)
            elif self.phase == 1 and 'Syntax Error' in self.status.get_text():
                assert self.preview_png == self.before and not self.save.get_sensitive()
                self.phase = 2
                self.buffer.set_text(CLASS)
            elif self.phase == 2 and self.save.get_sensitive():
                assert self.preview_source == CLASS and self.preview_png != self.before
                for token, kind in (('@startuml', 'directive'), ('class', 'keyword'), ('-->', 'arrow')):
                    tags = self.buffer.get_iter_at_offset(CLASS.index(token)).get_tags()
                    assert {tag.get_property('name') for tag in tags} == {'diagram-' + kind}
                self.save.clicked()
                assert self.original == CLASS
                self.buffer.place_cursor(self.buffer.get_iter_at_line(4))
                self.text.shift_lines(right=True)
                assert self._source() == CLASS.replace('\n@enduml', '\n    @enduml')
                self.text.shift_lines(right=False)
                assert self._source() == CLASS
                self._close()
        elif self.mode == 'discard' and self.save.get_sensitive():
            self.buffer.set_text(DEFAULT_SOURCE)

            def discard():
                for window in Gtk.Window.list_toplevels():
                    if isinstance(window, Gtk.MessageDialog) and window.get_transient_for() == self:
                        window.response(Gtk.ResponseType.YES)
                return GLib.SOURCE_REMOVE

            GLib.idle_add(discard)
            self._close()


def exercise(folder):
    assert zim.__version__ == '0.76.3', zim.__version__
    assert 'plantuml_zim' in PluginManager.list_installed_plugins()
    assert PluginManager.load_plugin('plantuml_zim')
    init_notebook(folder, 'PlantUML smoke test')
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
    source = attachments / 'plantuml-diagram.puml'
    png = attachments / 'plantuml-diagram.png'
    insert = view.get_action_group('pageview').lookup_action('insert_image_plantuml')
    assert insert is not None

    def invoke(mode, action):
        DrivenEditor.mode = mode
        action()
        if DrivenEditor.error is not None:
            raise DrivenEditor.error

    invoke('cancel', lambda: insert.activate(None))
    assert not attachments.exists()
    with patch.object(editor, 'RenderJob', side_effect=AssertionError('Expected the cached preview')):
        invoke('insert', lambda: insert.activate(None))
    assert source.read_text(encoding='utf-8') == DEFAULT_SOURCE
    before = png.read_bytes()

    buffer = view.textview.get_buffer()
    markup = ''.join(Dumper().dump(buffer.get_parsetree()))
    assert '{{./plantuml-diagram.png?type=plantuml}}' in markup
    buffer.set_parsetree(Parser().parse(markup))
    widget = buffer.get_objectanchor(buffer.get_start_iter()).get_widgets()[0]
    old_pixels = bytes(widget.image.get_pixbuf().get_pixels())

    def edit():
        assert view.edit_object(iter=buffer.get_start_iter())

    invoke('edit', edit)
    assert source.read_text(encoding='utf-8') == CLASS
    after = png.read_bytes()
    assert after != before
    assert bytes(widget.image.get_pixbuf().get_pixels()) != old_pixels
    invoke('discard', edit)
    assert source.read_text(encoding='utf-8') == CLASS and png.read_bytes() == after
    window.destroy()


if __name__ == '__main__':
    if not all(os.environ.get('XDG_' + name + '_HOME') for name in ('CONFIG', 'DATA', 'CACHE')):
        raise SystemExit('Use temporary XDG config, data, and cache directories (see README).')
    with TemporaryDirectory() as directory, patch.object(editor, 'Editor', DrivenEditor):
        exercise(LocalFolder(directory))
    print('PlantUML GTK smoke test passed: insert, cache, syntax error, edit, discard, and inline preview')
