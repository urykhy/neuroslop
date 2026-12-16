"""Sortable bookmarks on Zim's top bar."""

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gtk

from zim.gui.mainwindow import MainWindowExtension
from zim.notebook import Path
from zim.plugins import PluginClass

from .bar import BookmarksBar
from .model import Bookmark, import_bookmarks, in_namespace, load_bookmarks, move_one, reorder, retarget


class ReorderableBookmarksPlugin(PluginClass):
    plugin_info = {
        'name': 'Reorderable Bookmarks',
        'description': 'A sortable bookmarks bar with import from the built-in BookmarksBar.',
        'author': 'Zim plugin contributors',
    }


def valid_path(name):
    try:
        Path.assertValidPageName(name)
    except AssertionError:
        return False
    return True


class BookmarksExtension(MainWindowExtension):
    def __init__(self, plugin, window):
        super().__init__(plugin, window)
        self.notebook = window.notebook
        self.uistate.setdefault('bookmarks', [])
        self.bar = BookmarksBar(self)
        self.window.add_center_bar(self.bar)
        self.connectto(window, 'page-changed', self._page_changed)
        self.connectto(self.uistate, 'changed', self._update_bar)
        self.connectto(self.notebook, 'moved-page', self._page_moved)
        self.connectto(self.notebook, 'deleted-page', self._page_deleted)
        self._update_bar()
        self.bar.show_all()

    def teardown(self):
        self.bar.destroy()

    @property
    def bookmarks(self):
        return load_bookmarks(self.uistate['bookmarks'], valid_path)

    def _commit(self, bookmarks):
        if bookmarks == self.bookmarks:
            return False
        previous = self.uistate['bookmarks']
        self.uistate['bookmarks'] = [[item.path, item.label] for item in bookmarks]
        try:
            self.notebook.state.write()
        except OSError as error:
            self.uistate['bookmarks'] = previous
            self.notice('Could not save bookmarks', str(error), Gtk.MessageType.ERROR)
            return False
        return True

    def _update_bar(self, *_args):
        self.bar.update_bookmarks(self.bookmarks)
        self._page_changed(self.window, self.window.pageview.page)

    def _page_changed(self, _window, page):
        self.bar.set_current(page.name if page else None)

    def _page_moved(self, _notebook, old, new):
        self._commit(retarget(self.bookmarks, old.name, new.name))

    def _page_deleted(self, _notebook, path):
        self._commit([item for item in self.bookmarks if not in_namespace(item.path, path.name)])

    def add_current(self):
        page = self.window.pageview.page
        if page is None or not page.exists():
            self.notice('Save this page before bookmarking it.')
            return
        bookmarks = self.bookmarks
        if not any(item.path == page.name for item in bookmarks):
            self._commit([*bookmarks, Bookmark(page.name)])
        self.bar.focus_bookmark(page.name)

    def open(self, path):
        self.window.open_page(Path(path))

    def rename(self, path, label):
        self._commit([Bookmark(path, label.strip()) if item.path == path else item for item in self.bookmarks])

    def remove(self, path):
        self._commit([item for item in self.bookmarks if item.path != path])

    def step(self, path, offset):
        moved = self._commit(move_one(self.bookmarks, path, offset))
        if moved:
            self.bar.focus_bookmark(path)
        return moved

    def drop(self, source, target, after):
        moved = self._commit(reorder(self.bookmarks, source, target, after=after))
        if moved:
            self.bar.focus_bookmark(source)
        return moved

    def import_existing(self):
        section = self.notebook.state.get('BookmarksBarPlugin')
        legacy = section.dump() if section is not None else {}
        before = self.bookmarks
        after = import_bookmarks(before, legacy, self._page_exists)
        added = len(after) - len(before)
        if not added:
            self.notice('No new bookmarks to import.', 'Existing bookmarks are left unchanged.')
        elif self._commit(after):
            self.notice(f'Imported {added} bookmark{"s" if added != 1 else ""}.',
                        'The built-in BookmarksBar is unchanged.')

    def _page_exists(self, name):
        return valid_path(name) and self.notebook.get_page(Path(name)).exists()

    def notice(self, title, detail=None, kind=Gtk.MessageType.INFO):
        dialog = Gtk.MessageDialog(transient_for=self.window, modal=True, message_type=kind,
                                   buttons=Gtk.ButtonsType.CLOSE, text=title)
        if detail:
            dialog.format_secondary_text(detail)
        try:
            dialog.run()
        finally:
            dialog.destroy()
