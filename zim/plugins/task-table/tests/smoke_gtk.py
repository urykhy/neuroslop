"""Index realistic pages and exercise Task Table in Zim 0.76.3."""

from pathlib import Path as FilePath
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import cairo
import zim
from zim.gui.actionextension import populate_toolbar_with_actions
from zim.gui.mainwindow import MainWindow
from zim.gui.propertiesdialog import PropertiesDialog
from zim.newfs import LocalFolder
from zim.notebook import Notebook, Path, init_notebook
from zim.plugins import PluginManager, find_extension

from gi.repository import Gdk, GLib, Gtk
from zim.plugins.task_table_zim import TaskIndex, TaskTableExtension
from zim.plugins.task_table_zim.model import project_and_tags


PAGE = 'CPP:HTTP:asio v2:basic client'
BODY = ('====== Overview ======\n===== Client =====\n=== cron ===\n[*] Parent\n* First comment\n'
        '\t[ ] Child task\n\t* Child note\n\n'
        '==== генерация кода ====\n[x] Cancelled\n')


def pump_until(condition):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        if condition():
            return
        sleep(0.01)
    raise AssertionError('Timed out waiting for GTK')


def exercise(folder):
    assert zim.__version__ == '0.76.3'
    init_notebook(folder, 'Task Table smoke test')
    notebook = Notebook.new_from_dir(folder)
    page = notebook.get_page(Path(PAGE))
    page.parse('wiki', BODY)
    notebook.store_page(page)
    home = notebook.get_page(Path('Home'))
    home.parse('wiki', 'Not a task\n')
    notebook.store_page(home)
    notebook.index.check_and_update()
    assert PluginManager.load_plugin('task_table_zim')
    index = find_extension(notebook, TaskIndex)
    pump_until(lambda: index.idle is None)
    filename, _stamp, tasks = index.pages[PAGE]
    assert project_and_tags(filename) == ('HTTP', ('asio_v2', 'basic_client')), filename
    assert [task.updated for task in tasks] == [None, None, None]
    assert tasks[0].comments == ('First comment',) and tasks[1].comments == ('Child note',)
    assert [task.section_tags for task in tasks] == [
        ('Overview', 'Client', 'cron'), ('Overview', 'Client', 'cron'), ('Overview', 'Client', 'генерация кода')]

    window = MainWindow(notebook, page=Path(PAGE))
    window.init_uistate()
    window.show_all()
    extension = find_extension(window, TaskTableExtension)
    extension.show_task_table()
    table = extension.table
    pump_until(lambda: table.summary.get_text() == '3 of 3 tasks')
    assert table.summary.get_text() == '3 of 3 tasks'
    page.set_modified(True)
    try:
        index.set_priority(PAGE, index.pages[PAGE], 0, 'A')
    except ValueError as error:
        assert 'Save' in str(error)
    else:
        raise AssertionError('Accepted an edit on an unsaved page')
    finally:
        page.set_modified(False)
    table.resize(720, 390)
    table.move(90, 110)
    pump_until(lambda: table.get_position() == (90, 110))
    assert [column.get_title() for column in table.tree.get_columns()] == [
        '★', 'Priority', 'Project', 'Tags', 'Task', 'Status', 'Updated', 'Comments']
    assert 'A, B or C' in table.priority_column.get_widget().get_tooltip_text()
    assert not table.star_column.get_widget().get_use_markup()
    task_column, task_cell = table.filter_cells[4]
    task_column.set_fixed_width(270)
    _next_column, next_cell = table.filter_cells[5]
    pump_until(lambda: (table.filter_row.child_get_property(next_cell, 'x')
                        - table.filter_row.child_get_property(task_cell, 'x')) == 270)
    table.grid_scroll.set_value(120)
    assert table.filter_row.get_hadjustment().get_value() == 120
    table.grid_scroll.set_value(0)
    table.search.set_text('nonmatching')
    table.search.set_text('CHILD NOTE cpp:http')
    assert table.summary.get_text() == '3 of 3 tasks'
    pump_until(lambda: table.summary.get_text() == '1 of 3 tasks')
    table.search.set_text('nonmatching')
    table.search.emit('activate')
    assert table.summary.get_text() == 'No tasks match these filters.'
    table.search.set_text('')
    assert table.summary.get_text() == '3 of 3 tasks'
    table._clear_filters(None)
    assert table.summary.get_text() == '3 of 3 tasks'
    assert {'basic_client', 'cron', 'генерация кода'} <= {row[0] for row in table.tags.get_completion().get_model()}
    table.tags.set_text('CRo')
    pump_until(lambda: table.summary.get_text() == '2 of 3 tasks')
    assert table.model[table.model.get_iter_first()][3].endswith(', cron')
    table.tags.set_text('ГЕНЕРАЦИЯ')
    pump_until(lambda: table.summary.get_text() == '1 of 3 tasks')
    table.tags.set_text(' basic_client , overview, CRo, ')
    pump_until(lambda: table.summary.get_text() == '2 of 3 tasks')
    table.tags.set_text('cron, генерация')
    pump_until(lambda: table.summary.get_text() == 'No tasks match these filters.')
    table.tags.set_text('basic_client, ГЕН')
    completion = table.tags.get_completion()
    options = completion.get_model()
    suggestion = next(row.iter for row in options if row[0] == 'генерация кода')
    assert completion.emit('match-selected', options, suggestion)
    assert table.tags.get_text() == 'basic_client, генерация кода'
    assert table.summary.get_text() == '1 of 3 tasks'
    table.projects.set_active_id('HTTP')
    table.tags.set_text('basic_client')
    table.statuses.set_active_id('Open')
    assert table.summary.get_text() == '1 of 3 tasks'
    parent = table.model.get_iter_first()
    child = table.model.iter_children(parent)
    assert table.model[child][0] == 'Child task'
    table.tree.get_selection().select_iter(child)
    assert table.detail.get_buffer().get_text(*table.detail.get_buffer().get_bounds(), True) == 'Child note'
    saved = page.source_file.read()
    table.tree.row_activated(table.model.get_path(child), table.tree.get_column(0))
    buffer = window.pageview.textview.get_buffer()
    cursor = buffer.get_iter_at_mark(buffer.get_insert())
    assert buffer.get_bullet(cursor.get_line()) == 'unchecked-box'
    highlighted = extension.highlight[1]
    assert cursor.has_tag(highlighted)
    assert not buffer.get_modified()
    assert page.source_file.read() == saved
    pump_until(lambda: extension.highlight is None)
    assert not buffer.get_iter_at_mark(buffer.get_insert()).has_tag(highlighted)

    table._toggle_star(child)
    target = table._priority_target(child)
    index.set_priority(*target, 'A')
    assert page.source_file.read() == saved.replace('Child task', 'Child task (A)')
    assert 'Child task (A)' in buffer.get_text(*buffer.get_bounds(), False)
    pump_until(lambda: index.idle is None)
    try:
        index.set_priority(*target, 'B')
    except ValueError:
        pass
    else:
        raise AssertionError('Accepted a stale edit')
    starred, _separator, save_search = table.search_menu.get_popup().get_children()
    starred.activate()
    assert table.summary.get_text() == '1 of 3 tasks'
    assert table.model[table.model.iter_children(table.model.get_iter_first())][10] == '★'
    table.tags.set_text('cron')
    table.priority_choices['B'].set_active(True)
    assert table.found == 0
    table.priority_choices['A'].set_active(True)
    assert table.found == 1

    def answer_search(response):
        def respond():
            dialog = next(w for w in Gtk.Window.list_toplevels() if w.get_title() == 'Save Search')
            entry = next(child for child in dialog.get_content_area().get_children() if isinstance(child, Gtk.Entry))
            entry.set_text('Starred cron')
            dialog.response(response)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(respond)
        save_search.activate()

    answer_search(Gtk.ResponseType.CANCEL)
    assert not index.ui.get('searches')
    answer_search(Gtk.ResponseType.OK)
    assert index.ui['searches']['Starred cron']['tags'] == 'cron'
    assert index.ui['searches']['Starred cron']['priorities'] == ['A', 'B']
    table._clear_filters(None)
    next(item for item in table.search_menu.get_popup().get_children() if item.get_label() == 'Starred cron').activate()
    assert table.tags.get_text() == 'cron' and table.starred_only
    assert table._priorities() == ['A', 'B']
    assert table.summary.get_text() == '1 of 3 tasks'
    table.model.set_sort_column_id(0, Gtk.SortType.DESCENDING)
    header = window.get_titlebar()
    if header is not None:
        launch = next(button for button in header.get_children()
                      if button.get_tooltip_text() == 'Task Table and Saved Searches')
        main_menu = launch.get_popup()
        main_menu.show()
        assert any(item.get_label() == 'Starred cron' for item in main_menu.get_children())
        main_menu.hide()
    toolbar = Gtk.Toolbar()
    populate_toolbar_with_actions(toolbar, window, include_headercontrols=True)
    launch = next(item.get_child() for item in toolbar.get_children()
                  if isinstance(item.get_child(), Gtk.MenuButton))
    main_menu = launch.get_popup()
    table.destroy()
    main_menu.show()
    next(item for item in main_menu.get_children() if item.get_label() == 'Starred cron').activate()
    main_menu.hide()
    table = extension.table
    pump_until(lambda: table.summary.get_text() == '1 of 3 tasks')
    assert table.tags.get_text() == 'cron' and table.starred_only
    table.destroy()
    main_menu.show()
    next(item for item in main_menu.get_children() if item.get_label() == 'Open Task Table').activate()
    main_menu.hide()
    table = extension.table
    pump_until(lambda: table.summary.get_text() == '3 of 3 tasks')
    assert not table.tags.get_text() and not table.starred_only
    table.search.set_text('Parent')
    table.tags.set_text('basic_client')
    index.save_ui('searches', {**index.ui['searches'], 'Only cancelled': {'statuses': 'Cancelled'}})
    main_menu.show()
    next(item for item in main_menu.get_children() if item.get_label() == 'Only cancelled').activate()
    main_menu.hide()
    assert not table.search.get_text() and table.statuses.get_active_id() == 'Cancelled'
    extension.show_task_table()
    assert table.search.get_text() == 'Parent' and not table.statuses.get_active_id()
    assert not table.tags.get_text()
    assert table.star_column.get_alignment() == 0.5
    toolbar.destroy()
    table._clear_filters(None)
    table.statuses.set_active_id('Open')

    # A file discovered after plugin startup must appear without reopening the plugin.
    external = 'CPP:HTTP Archive:External'
    source, _folder = notebook.layout.map_page(Path(external))
    source.write('Content-Type: text/x-zim-wiki\nWiki-Format: zim 0.6\n\n[ ] External task\n')
    assert external not in index.pages
    notebook.index.check_and_update()
    pump_until(lambda: external in index.pages and index.idle is None)
    assert index.pages[external][2][0].title == 'External task'

    plugin = PluginManager()['task_table_zim']
    def edit_properties(response):
        dialog = PropertiesDialog(window, notebook, chosen_plugin='task_table_zim')
        dialog.plugin_forms[plugin.config_key]['project_roots'] = 'CPP:HTTP'
        def respond():
            dialog.response(response)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(respond)
        dialog.run()

    edit_properties(Gtk.ResponseType.CANCEL)
    assert not index.roots
    edit_properties(Gtk.ResponseType.OK)
    assert 'project_roots=CPP:HTTP\n' in folder.file('notebook.zim').read()
    pump_until(lambda: index.idle is None)
    assert table.projects.set_active_id('asio_v2')
    table.tags.set_text('basic_client')
    assert table.summary.get_text() == '1 of 3 tasks'
    assert external not in dict(index.visible_pages())
    excluded = notebook.get_page(Path('CPP:HTTP Archive:New Page'))
    excluded.parse('wiki', '[ ] Outside the root\n')
    notebook.store_page(excluded)
    assert excluded.name not in index.pages

    page.parse('wiki', 'Unrelated heading\n\n' + BODY.replace('Child note', 'Changed child note'))
    notebook.store_page(page)
    assert [task.updated is not None for task in index.pages[PAGE][2]] == [False, True, False]
    table.search.set_text('CHANGED CHILD NOTE')
    table.search.emit('activate')
    pump_until(lambda: table.summary.get_text() == '1 of 3 tasks')
    table.search.set_text('')
    updated = index.pages[PAGE][2][1].updated
    table.destroy()
    PluginManager.remove_plugin('task_table_zim')
    assert PluginManager.load_plugin('task_table_zim')
    restored = find_extension(notebook, TaskIndex)
    assert restored.pages[PAGE][2][1].updated == updated
    assert restored.roots == ['CPP:HTTP']
    pump_until(lambda: restored.idle is None)
    extension = find_extension(window, TaskTableExtension)
    extension.show_task_table()
    reopened = extension.table
    assert reopened.get_default_size() == (720, 390)
    pump_until(lambda: reopened.get_position() == (90, 110))
    assert reopened.filter_cells[4][0].get_fixed_width() == 270
    assert not reopened.tags.get_text()
    assert reopened.projects.get_active_id() == 'asio_v2'
    assert reopened.statuses.get_active_id() == 'Open'
    assert reopened.model.get_sort_column_id() == (0, Gtk.SortType.DESCENDING)
    assert 'Starred cron' in restored.ui['searches']
    assert PAGE in restored.ui['stars']
    window.open_page(Path('Home'))
    assert window.page.name == 'Home'
    moved = 'CPP:HTTP:asio v2:renamed client'
    notebook.move_page(Path(PAGE), Path(moved), update_links=False)
    assert restored.pages[moved][2][1].updated == updated
    assert PAGE not in restored.pages
    assert moved in restored.ui['stars'] and PAGE not in restored.ui['stars']
    notebook.delete_page(Path(moved), update_links=False)
    assert moved not in restored.pages
    assert moved not in restored.ui['stars']

    long_page = notebook.get_page(Path('CPP:HTTP:Many tasks'))
    markers = [' (B)', ' (C)', ' (A)'] + [''] * 97
    long_page.parse('wiki', ''.join(f'[ ] Task {i:03d}{marker}\n' for i, marker in enumerate(markers)))
    notebook.store_page(long_page)
    reopened._clear_filters(None)
    priority_key = reopened.priority_column.get_sort_column_id()
    reopened.priority_choices[''].set_active(True)
    assert reopened.found == 97
    reopened._clear_filters(None)
    for order, expected in ((Gtk.SortType.ASCENDING, 'ABC'), (Gtk.SortType.DESCENDING, 'CBA')):
        reopened.model.set_sort_column_id(priority_key, order)
        assert [row[priority_key] for row in reopened.model][:4] == [*expected, '']
    reopened.tree.get_selection().select_iter(reopened.model.get_iter_first())
    event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
    for key, suffix in ((Gdk.KEY_b, ' (B)'), (Gdk.KEY_0, '')):
        event.keyval = key
        assert reopened._key_pressed(reopened.tree, event)
        assert f'[ ] Task 001{suffix}\n' in long_page.source_file.read()
        pump_until(lambda: restored.idle is None)
    reopened.model.set_sort_column_id(0, Gtk.SortType.DESCENDING)
    scroller = reopened.tree.get_parent().get_vadjustment()
    pump_until(lambda: scroller.get_upper() - scroller.get_page_size() > 900)
    scroller.set_value(900)
    pump_until(lambda: reopened.tree.get_visible_range()[0].get_indices()[0] > 0)
    top, bottom = reopened.tree.get_visible_range()
    task_path = Gtk.TreePath.new_from_indices([(top.get_indices()[0] + bottom.get_indices()[0]) // 2])
    selected = Gtk.TreeRowReference.new(reopened.model, task_path)
    reopened._toggle_star(task_path)
    pump_until(lambda: reopened.summary.get_text() == '100 of 100 tasks')
    assert selected.valid() and scroller.get_value() == 900
    assert reopened.model[selected.get_path()][10] == '★'
    renderer = reopened.star_column.get_cells()[0]
    selected_iter = reopened.model.get_iter(selected.get_path())
    reopened.star_column.cell_set_cell_data(reopened.model, selected_iter, False, False)
    area = Gdk.Rectangle()
    area.width = 44
    area.height = reopened.tree.get_cell_area(selected.get_path(), reopened.star_column).height

    def star_pixels(flags):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, area.width, area.height)
        renderer.render(cairo.Context(surface), reopened.tree, area, area, flags)
        return Gdk.pixbuf_get_from_surface(surface, 0, 0, area.width, area.height).get_pixels()

    yellow = bytes.fromhex('ffd700ff')
    for flags in (Gtk.CellRendererState(0), Gtk.CellRendererState.SELECTED):
        pixels = star_pixels(flags)
        assert pixels.count(yellow) >= 30, (flags, area.height, pixels.count(yellow))
        columns = {i % area.width for i, alpha in enumerate(pixels[3::4]) if alpha >= 128}
        assert 14 <= len(columns) <= 18, (flags, len(columns))
    reopened._toggle_star(selected_iter)
    reopened.star_column.cell_set_cell_data(reopened.model, selected_iter, False, False)
    hollow = star_pixels(Gtk.CellRendererState.SELECTED)
    assert any(hollow[3::4]) and yellow not in hollow
    window.destroy()


def index_unseen_pages(folder):
    init_notebook(folder, 'Task Table incomplete index test')
    notebook = Notebook.new_from_dir(folder)
    notebook.index.check_and_update()
    index = find_extension(notebook, TaskIndex)
    pump_until(lambda: index.idle is None)
    assert not list(notebook.pages.walk())
    assert not index.pages

    root = 'CPP:HTTP:asio v2'
    fixtures = {
        root: '=== = ===\n[ ] Project overview\n',
        root + ':Клиент': '[*] Build the client\n* First note\n* Second note\n\t[ ] Check retries\n',
        'CPP:HTTP:asio v2 archive:Old client': '[x] Retired client\n',
    }
    header = 'Content-Type: text/x-zim-wiki\nWiki-Format: zim 0.6\n\n'
    for name, body in fixtures.items():
        source, _folder = notebook.layout.map_page(Path(name))
        source.write(header + body)
    folder.file('Unrelated.txt').write('[ ] A text attachment, not a Zim page\n')
    (FilePath(folder.path) / 'Unreadable.txt').write_bytes(b'Content-Type: text/x-zim-wiki\n\xff')
    index.properties['project_roots'] = 'CPP:HTTP:asio_v2'
    pump_until(lambda: index.idle is None)
    assert set(index.pages) == {root, root + ':Клиент'}
    assert index.pages[root][2][0].section_tags == ()
    client_tasks = index.pages[root + ':Клиент'][2]
    assert [task.parent for task in client_tasks] == [None, 0]
    assert client_tasks[0].comments == ('First note', 'Second note')
    assert not index.unreadable  # The unreadable file is outside the configured scope.
    # Do not let Zim update its page index before scanning the saved sources.
    index.properties['project_roots'] = ''
    pump_until(lambda: index.idle is None)
    assert not list(notebook.pages.walk())
    assert set(index.pages) == set(fixtures)
    assert sum(len(tasks) for _filename, _stamp, tasks in index.pages.values()) == 4
    assert index.unreadable == {'Unreadable.txt'}
    folder.file('Unreadable.txt').remove()


if __name__ == '__main__':
    assert zim.__version__ == '0.76.3'
    with TemporaryDirectory() as directory:
        assert PluginManager.load_plugin('task_table_zim')
        index_unseen_pages(LocalFolder(directory))
        PluginManager.remove_plugin('task_table_zim')
        with TemporaryDirectory() as gui_directory:
            exercise(LocalFolder(gui_directory))
    print('Task Table GTK smoke test passed: indexing, project and tags, filtering, navigation, and row history')
