"""Exercise the installed plugin in real Zim/GTK under Xvfb."""

import ctypes
import os
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

import zim
from zim.config import INIConfigFile
from zim.gui.mainwindow import MainWindow
from zim.newfs import LocalFolder
from zim.notebook import Notebook, Path, init_notebook
from zim.plugins import PluginManager, find_extension

from gi.repository import Gdk, GLib, Gtk
from zim.plugins.bookmarks_zim import BookmarksExtension


def pump(seconds=0.1):
    context = GLib.MainContext.default()
    end = monotonic() + seconds
    while monotonic() < end:
        while context.pending():
            context.iteration(False)
        sleep(0.005)


def drag(window, source, target):
    # Native pointer events exercise GTK's real drag source and destination.
    x11 = ctypes.CDLL('libX11.so.6')
    xtst = ctypes.CDLL('libXtst.so.6')
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XFlush.argtypes = x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    xtst.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                         ctypes.c_int, ctypes.c_ulong]
    xtst.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
    display = x11.XOpenDisplay(None)
    assert display

    def point(widget, x):
        origin = window.get_window().get_origin()[-2:]
        relative = widget.translate_coordinates(window, x, widget.get_allocated_height() // 2)[-2:]
        return tuple(a + b for a, b in zip(origin, relative))

    def motion(coords):
        xtst.XTestFakeMotionEvent(display, -1, *coords, 0)
        x11.XFlush(display)
        pump(0.16)

    try:
        start = point(source, source.get_allocated_width() // 2)
        end = point(target, target.get_allocated_width() // 4)  # drop before the target in LTR
        motion(start)
        xtst.XTestFakeButtonEvent(display, 1, True, 0)
        x11.XFlush(display)
        pump(0.12)
        motion(((start[0] + end[0]) // 2, start[1]))
        motion((end[0] + 8, end[1]))
        motion(end)
        xtst.XTestFakeButtonEvent(display, 1, False, 0)
        x11.XFlush(display)
        pump(0.25)
    finally:
        x11.XCloseDisplay(display)


def exercise(folder):
    assert zim.__version__ == '0.76.3'
    assert 'bookmarks_zim' in PluginManager.list_installed_plugins()
    assert PluginManager.load_plugin('bookmarks_zim')
    init_notebook(folder, 'Bookmarks smoke test')
    notebook = Notebook.new_from_dir(folder)
    for name in ('Alpha', 'Beta', 'Gamma'):
        page = notebook.get_page(Path(name))
        page.parse('wiki', f'Test page {name}\n')
        notebook.store_page(page)
    notebook.index.check_and_update()
    # Raw INI values are how Zim exposes built-in bookmarks when that plugin is disabled.
    legacy = notebook.state['BookmarksBarPlugin']
    legacy.input({'bookmarks': '["Beta","Missing","Gamma","Alpha"]',
                  'bookmarks_names': '{"Beta":"Custom beta","Alpha":"Legacy alpha"}'})
    original = legacy.dump()
    notebook.state.write()

    window = MainWindow(notebook, page=Path('Alpha'))
    window.init_uistate()
    window.resize(800, 500)
    window.move(40, 40)
    window.show_all()
    extension = find_extension(window, BookmarksExtension)
    bar = extension.bar
    assert bar.get_parent() == window._zim_window_central_vbox
    assert bar.empty.get_visible()
    assert bar.add_button.get_image().get_icon_name()[0] == 'list-add-symbolic'
    assert bar.add_button.get_accessible().get_name() == 'Bookmark Current Page'

    def saved():
        state = INIConfigFile(notebook.state.file)
        return state[extension.plugin.config_key].setdefault('bookmarks', [])

    def order():
        return [item.path for item in extension.bookmarks]

    bar.add_button.clicked()
    bar.add_button.clicked()
    assert order() == ['Alpha'] and not bar.empty.get_visible()

    def rename(label, response):
        def finish():
            dialog = next(item for item in Gtk.Window.list_toplevels()
                          if isinstance(item, Gtk.Dialog) and item.get_title() == 'Rename Bookmark')
            entry = next(item for item in dialog.get_content_area().get_children() if isinstance(item, Gtk.Entry))
            entry.set_text(label)
            dialog.response(response)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(finish)
        bar._rename('Alpha')

    rename('Discard this', Gtk.ResponseType.CANCEL)
    assert saved() == [['Alpha', '']]
    rename('My alpha', Gtk.ResponseType.OK)

    with patch.object(extension, 'notice') as notice:
        extension.import_existing()
        assert notice.call_args.args[0] == 'Imported 2 bookmarks.'
        extension.import_existing()
        assert notice.call_args.args[0] == 'No new bookmarks to import.'
    assert saved() == [['Alpha', 'My alpha'], ['Beta', 'Custom beta'], ['Gamma', '']]
    assert legacy.dump() == original

    pump()
    drag(window, bar.buttons['Gamma'], bar.buttons['Alpha'])
    assert order() == ['Gamma', 'Alpha', 'Beta'], order()
    assert [row[0] for row in saved()] == order()
    assert window.page.name == 'Alpha', 'Reordering must not open the dragged bookmark'

    event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
    event.keyval = Gdk.KEY_Left
    event.state = Gdk.ModifierType.CONTROL_MASK
    assert bar.buttons['Beta'].emit('key-press-event', event)
    assert order() == ['Gamma', 'Beta', 'Alpha']

    bar.buttons['Beta'].clicked()
    assert window.page.name == 'Beta' and bar.current == 'Beta'
    assert bar.buttons['Beta'].get_active() and not bar.buttons['Alpha'].get_active()
    bar.buttons['Beta'].clicked()
    assert bar.buttons['Beta'].get_active(), 'Clicking the current bookmark must not unselect it'
    window.open_page(Path('Alpha'))
    notebook.move_page(Path('Beta'), Path('Renamed'), update_links=False)
    assert saved()[1] == ['Renamed', 'Custom beta']
    notebook.delete_page(Path('Gamma'), update_links=False)
    assert order() == ['Renamed', 'Alpha']
    assert legacy.dump() == original

    # A fresh Zim bar recovers the saved order and labels.
    PluginManager.remove_plugin('bookmarks_zim')
    assert PluginManager.load_plugin('bookmarks_zim')
    restored = find_extension(window, BookmarksExtension)
    assert [(item.path, item.label) for item in restored.bookmarks] == [('Renamed', 'Custom beta'), ('Alpha', 'My alpha')]
    window.destroy()


if __name__ == '__main__':
    if not all(os.environ.get('XDG_' + name + '_HOME') for name in ('CONFIG', 'DATA', 'CACHE')):
        raise SystemExit('Use temporary XDG config, data, and cache directories (see README).')
    with TemporaryDirectory() as directory:
        exercise(LocalFolder(directory))
    print('Bookmarks GTK smoke test passed: import, native drag, keyboard reorder, navigation, and persistence')
