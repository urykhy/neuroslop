"""Exercise the installed CSV block against Zim 0.76.3."""

from pathlib import Path as FilePath
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch

import zim
from zim.formats.html import Dumper as HtmlDumper
from zim.config import INIConfigFile
from zim.formats.wiki import Parser
from zim.gui.pageview import PageView
from zim.newfs import LocalFolder
from zim.notebook import Notebook, Path, init_notebook
from zim.plugins import PluginManager

from gi.repository import GLib, Gtk
from zim.plugins import csv_view_zim as plugin
from zim.plugins.csv_view_zim.widget import ChartCanvas


CSV = 'Date,First,Second\n2026-04-15,2,20\n2026-04-16,9,90\n'


def wait_for(condition):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        if condition():
            return
        sleep(0.01)
    raise AssertionError('Timed out waiting for the CSV block')


def respond_to(title, response, prepare=None):
    def answer():
        for window in Gtk.Window.list_toplevels():
            if window.get_visible() and window.get_title() == title:
                if prepare is not None:
                    prepare(window)
                window.response(response)
                return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE
    GLib.timeout_add(25, answer)


def descendants(parent):
    if isinstance(parent, Gtk.Container):
        for child in parent.get_children():
            yield child
            yield from descendants(child)


def check_import_preview(dialog):
    canvas = next(child for child in descendants(dialog) if isinstance(child, ChartCanvas))
    assert canvas.pixbuf is not None and canvas.get_parent().get_visible_child_name() == 'chart'
    initial = bytes(canvas.pixbuf.get_pixels())
    kinds = next(child for child in descendants(dialog) if child.get_accessible().get_name() == 'Chart type')
    kinds.set_active_id('scatter')
    assert bytes(canvas.pixbuf.get_pixels()) != initial
    kinds.set_active_id('line')
    assert bytes(canvas.pixbuf.get_pixels()) == initial


def activate_context_action(block, label):
    menu = Gtk.Menu()
    block.populate_popup(menu)
    try:
        item = next(item for item in menu.get_children() if item.get_label() == label)
        assert item.get_sensitive()
        item.activate()
    finally:
        menu.destroy()


def exercise(folder, external):
    assert zim.__version__ == '0.76.3'
    assert PluginManager.load_plugin('csv_view_zim')
    init_notebook(folder, 'CSV view smoke test')
    notebook = Notebook.new_from_dir(folder)
    page = notebook.get_page(Path('Test'))
    page.parse('wiki', '')
    notebook.store_page(page)

    window = Gtk.Window(default_width=790, default_height=460)
    view = PageView(notebook, SimpleNamespace(open_page=lambda *args: None))
    view.set_page(page)
    window.add(view)
    window.show_all()
    insert = view.get_action_group('pageview').lookup_action('insert_csv_view')
    assert insert is not None
    buffer = view.textview.get_buffer()

    def widget():
        return buffer.get_objectanchor(buffer.get_start_iter()).get_widgets()[0]

    respond_to('Insert CSV', Gtk.ResponseType.CANCEL)
    insert.activate(None)
    assert not buffer.get_objectanchor(buffer.get_start_iter())
    with patch.object(plugin, 'choose_csv', return_value=str(external)):
        respond_to('Import CSV', Gtk.ResponseType.CANCEL, check_import_preview)
        insert.activate(None)
        assert not buffer.get_objectanchor(buffer.get_start_iter())
        respond_to('Import CSV', Gtk.ResponseType.OK)
        insert.activate(None)

    block = widget()
    attached = block.model.source()
    assert attached != external and attached.read_text() == CSV
    assert len(block.tree.get_model()) == 2
    block.search.set_text('2026-04-16')
    wait_for(lambda: len(block.tree.get_model()) == 1)
    block.search.set_text('')
    wait_for(lambda: len(block.tree.get_model()) == 2)
    columns = block.tree.get_columns()
    def direction(column):
        return column.get_widget().get_children()[1].get_text()

    columns[1].clicked()
    assert [direction(column) for column in columns] == ['', '▴', '']
    columns[1].clicked()
    assert [direction(column) for column in columns] == ['', '▾', '']
    assert block.tree.get_model()[0][0] == 1
    columns[1].clicked()
    assert [direction(column) for column in columns] == ['', '', '']
    assert [row[0] for row in block.tree.get_model()] == [0, 1]
    columns[2].clicked()
    assert [direction(column) for column in columns] == ['', '', '▴']

    class Linker:
        pass

    linker = Linker()
    linker.notebook, linker.source = notebook, page
    assert '<table class="zim-csv">' in ''.join(HtmlDumper(linker=linker).dump(buffer.get_parsetree()))
    def select_axes(dialog):
        children = tuple(descendants(dialog.get_content_area()))
        axis = next(child for child in children if child.get_accessible().get_name() == 'X axis type')
        axis.set_active_id('date')
        scroll = next(child for child in children if isinstance(child, Gtk.ScrolledWindow))
        check = scroll.get_child().get_columns()[0].get_cells()[0]
        check.emit('toggled', '2')

    respond_to('CSV Settings', Gtk.ResponseType.OK, select_axes)
    activate_context_action(block, 'CSV Settings…')
    assert block.model.attrib['ys'] == '1,2'
    block.chart_button.set_active(True)
    assert block.stack.get_visible_child_name() == 'chart' and block.chart.pixbuf is not None
    block.set_textview_wrap_width(380)
    assert block.get_size_request().width == 380
    assert block.chart.get_size_request().height < block.chart.pixbuf.get_height() * .6
    wait_for(lambda: block.chart.get_allocated_width() > 1)
    plot = block.chart.plot
    scale, left, top = block.chart._chart_transform()
    x0, y0, x1, _ = plot.bounds
    # Hover well away from any data point; the popup tracks the nearest X row.
    event = SimpleNamespace(x=left + (x0 + (x1 - x0) * .25) * scale, y=top + (y0 + 5) * scale)
    block.chart._hover(block.chart.canvas, event)
    assert block.chart.popup.get_visible()
    assert block.chart.values.get_text() == 'Date: 2026-04-15\nFirst: 2\nSecond: 20'
    event.x = left + (x0 + (x1 - x0) * .75) * scale
    block.chart._hover(block.chart.canvas, event)
    assert block.chart.values.get_text().startswith('Date: 2026-04-16\n')
    block.chart._clear_hover()
    assert not block.chart.popup.get_visible()
    view.save_changes()
    markup = page.source_file.read()
    assert 'view="chart"' in markup and 'ys="1,2"' in markup
    assert '<svg' in ''.join(HtmlDumper(linker=linker).dump(buffer.get_parsetree()))
    buffer.set_parsetree(Parser().parse(markup, file_input=True))
    block = widget()
    assert block.chart_button.get_active() and block.chart.pixbuf is not None

    changed = CSV.replace(',9,90', ',8,80')
    attached.write_text(changed)
    wait_for(lambda: block.model.table.rows[-1][-1] == '80')
    assert external.read_text() == CSV
    with patch.object(plugin, 'choose_csv', return_value=str(external)):
        respond_to('Import Replacement CSV', Gtk.ResponseType.CANCEL)
        activate_context_action(block, 'Replace CSV…')
        assert attached.read_text() == changed
        respond_to('Import Replacement CSV', Gtk.ResponseType.OK)
        activate_context_action(block, 'Replace CSV…')
        assert block.model.source() == attached and attached.read_text() == CSV
        respond_to('Import CSV', Gtk.ResponseType.OK)
        new_block = PluginManager.insertedobjects['csv-view'].new_model_interactive(view, notebook, page)
        assert new_block.attrib['view'] == 'chart'
    attached.write_text(changed)
    wait_for(lambda: block.model.table.rows[-1][-1] == '80')
    buffer.insert(buffer.get_end_iter(), '\n' + 'Text below the CSV block.\n' * 12)
    page_scroll = view.textview.props.vadjustment
    wait_for(lambda: block.chart.get_allocated_height() > 100)
    wait_for(lambda: page_scroll.get_upper() > page_scroll.get_page_size() + 40)
    chart_height = block.stack.get_allocated_height()
    chart_width = block.get_allocated_width()
    scroll_bottom = page_scroll.get_upper() - page_scroll.get_page_size()
    page_scroll.set_value(scroll_bottom)
    block.table_button.clicked()
    wait_for(lambda: block.tree.get_mapped() and block.table_scroll.get_vadjustment().get_page_size() > 1)
    assert abs(page_scroll.get_value() - scroll_bottom) <= 1, (page_scroll.get_value(), scroll_bottom)
    assert abs(block.stack.get_allocated_height() - chart_height) <= 2
    long_header = 'Date / ' + 'Ｗ' * 24
    attached.write_text(f'{long_header},First,Second\n' + ''.join(
        f'2026-05-01T00:{i:02d}:00,{i + 1},{i + 2}\n' for i in range(40)))
    wait_for(lambda: len(block.model.table.rows) == 40)
    wait_for(lambda: block.table_scroll.get_vadjustment().get_upper() > chart_height)
    assert abs(block.stack.get_allocated_height() - chart_height) <= 2
    assert block.get_allocated_width() == chart_width
    first = block.tree.get_columns()[0]
    title, mark = first.get_widget().get_children()
    wait_for(lambda: title.get_allocated_width() > 240)
    title_width = title.get_allocated_width()
    for direction_mark in ('▴', '▾', ''):
        painted = []
        clock = title.get_frame_clock()
        handler = clock.connect('after-paint', lambda *_: painted.append(True))
        first.clicked()
        title.queue_draw()
        try:
            wait_for(lambda: painted)
        finally:
            clock.disconnect(handler)
        assert mark.get_text() == direction_mark
        assert not title.get_layout().is_ellipsized(), direction_mark
        assert title.get_allocated_width() == title_width, (direction_mark, title_width, title.get_allocated_width())
        assert mark.get_allocated_width() <= 10
    assert block.model.get_column_widths() == {}
    manual = first.get_fixed_width() + 40
    first.set_fixed_width(manual)
    block.chart_button.clicked()
    block.table_button.clicked()
    assert block.tree.get_columns()[0].get_fixed_width() == manual
    notebook.state.write()
    reopened = INIConfigFile(notebook.state.file)
    assert reopened['CsvViewColumnWidths'].setdefault(block.model.attrib['src'], {}) == {'0': manual}
    activate_context_action(block, 'Reset Column Widths')
    assert block.tree.get_columns()[0].get_fixed_width() < manual
    assert block.model.get_column_widths() == {}
    block.search.set_text('no matching rows')
    wait_for(lambda: len(block.tree.get_model()) == 0)
    assert abs(block.stack.get_allocated_height() - chart_height) <= 2
    block.chart_button.set_active(True)
    wait_for(lambda: block.chart.get_mapped() and block.stack.get_allocated_height() == chart_height)
    assert abs(page_scroll.get_value() - scroll_bottom) <= 1
    window.destroy()


if __name__ == '__main__':
    with TemporaryDirectory() as directory:
        external = FilePath(directory) / 'measurements.csv'
        external.write_text(CSV)
        exercise(LocalFolder(directory).folder('Notebook'), external)
    print('CSV GTK smoke test passed: insertion, filtering, live reload, replacement, chart, and export')
