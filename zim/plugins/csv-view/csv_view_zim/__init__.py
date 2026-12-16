"""Display an attached CSV as a table or chart in a Zim page."""

import csv
from html import escape
from pathlib import Path

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import GdkPixbuf

from zim.config import String
from zim.plugins import InsertedObjectTypeExtension, PluginClass
from zim.signals import SignalEmitter, SIGNAL_RUN_FIRST

from .chart import render_chart, render_table
from .columns import MAX_MANUAL_WIDTH, MIN_MANUAL_WIDTH
from .data import ATTACHMENT, attachment, import_csv, number, parse_csv, read_bytes
from .widget import CsvWidget, choose_csv, edit_settings, message


OPTIONS = {'src': '', 'filename': '', 'view': 'table', 'delimiter': 'auto', 'header': 'yes',
           'encoding': 'utf-8', 'decimal': 'dot', 'kind': 'line', 'axis': 'auto', 'x': '0', 'ys': ''}
CSV_ERRORS = (ValueError, OSError, csv.Error)


def load(contents, settings):
    return parse_csv(contents, settings['delimiter'], settings['header'] == 'yes', settings['encoding'])


def axes(table, settings):
    try:
        x = int(settings['x'])
        ys = tuple(int(i) for i in settings['ys'].split(',') if i)
    except ValueError:
        x, ys = 0, ()
    if not 0 <= x < len(table.headers):
        x = 0
    ys = tuple(i for i in ys if 0 <= i < len(table.headers) and i != x)
    if not ys:
        decimal_comma = settings['decimal'] == 'comma'
        ys = tuple(i for i in range(len(table.headers)) if i != x
                   and any(number(row[i], decimal_comma) is not None for row in table.rows))[:1]
    return x, ys


def chart_svg(table, settings):
    x, ys = axes(table, settings)
    return render_chart(table, x, ys, settings['kind'], settings['axis'], settings['decimal'] == 'comma')


class CsvViewPlugin(PluginClass):
    plugin_info = {
        'name': 'CSV Table / Chart',
        'description': 'Attach a CSV to a page and display it as a filterable table or chart.',
        'author': 'Zim plugin contributors',
    }

    @classmethod
    def check_dependencies(cls):
        svg = any(item.get_name() == 'svg' for item in GdkPixbuf.Pixbuf.get_formats())
        return svg, [('GTK SVG image loader (librsvg2-common on Debian)', svg, True)]


class CsvModel(SignalEmitter):
    __signals__ = {'changed': (SIGNAL_RUN_FIRST, None, ()), 'reloaded': (SIGNAL_RUN_FIRST, None, ())}

    def __init__(self, attrib, folder, notebook, page):
        self.attrib = attrib
        self.folder = folder
        self.notebook = notebook
        self.page = page
        self.table = None
        self.contents = None
        self.error = ''
        self.reload(notify=False)

    @property
    def readonly(self):
        return self.notebook.readonly or (self.page is not None and self.page.readonly)

    def source(self):
        if self.folder is None:
            raise ValueError('This page has no attachment folder.')
        return attachment(self.folder, self.attrib['src'])

    def reload(self, notify=True):
        contents = None
        try:
            contents = read_bytes(self.source())
            table = load(contents, self.attrib)
        except CSV_ERRORS as error:
            self.table, self.contents, self.error = None, contents, str(error)
        else:
            self.table, self.contents, self.error = table, contents, ''
        if notify:
            self.emit('reloaded')

    def set_view(self, view):
        if not self.readonly and self.attrib['view'] != view:
            self.attrib['view'] = view
            state = self.notebook.state['CsvView']
            state.setdefault('last_view', 'table')
            state['last_view'] = view
            self.emit('changed')

    def get_column_widths(self):
        source = self.attrib['src']
        if not ATTACHMENT.fullmatch(source):
            return {}
        widths = self.notebook.state['CsvViewColumnWidths'].setdefault(source, {})
        return {key: width for key, width in widths.items()
                if type(width) is int and MIN_MANUAL_WIDTH <= width <= MAX_MANUAL_WIDTH}

    def save_column_widths(self, widths):
        source = self.attrib['src']
        if ATTACHMENT.fullmatch(source):
            state = self.notebook.state['CsvViewColumnWidths']
            state.setdefault(source, {})
            state[source] = widths.copy()

    def configure(self, parent):
        if self.readonly or self.contents is None:
            return
        edit = edit_settings(parent, self.contents, self.attrib, load, axes, chart_svg)
        if edit is not None:
            settings, table = edit
            self.attrib.update(settings)
            self.table = table
            self.error = ''
            self.emit('changed')

    def replace(self, parent):
        if self.readonly or self.folder is None:
            return
        selected = choose_csv(parent, 'Replace CSV')
        if not selected:
            return
        try:
            path = Path(selected)
            contents = read_bytes(path.resolve())
            edit = edit_settings(parent, contents, self.attrib, load, axes, chart_svg, title='Import Replacement CSV')
            if edit is None:
                return
            settings, table = edit
            import_csv(self.folder, contents, self.attrib['src'])
        except CSV_ERRORS as error:
            message(parent, 'Could not replace the CSV.', str(error))
            return
        self.attrib.update(settings)
        self.attrib['filename'] = path.name
        self.table, self.contents, self.error = table, contents, ''
        self.emit('changed')


class CsvObject(InsertedObjectTypeExtension):
    name = 'csv-view'
    label = 'CSV Table / Chart'
    verb_icon = 'x-office-spreadsheet'
    object_attr = {key: String(value) for key, value in OPTIONS.items()}

    def model_from_data(self, notebook, page, attrib, _data):
        folder = notebook.get_attachments_dir(page) if page else None
        return CsvModel(attrib, folder.path if folder else None, notebook, page)

    def data_from_model(self, model):
        return model.attrib, ''

    def create_widget(self, model):
        return CsvWidget(model, chart_svg, axes)

    def new_model_interactive(self, parent, notebook, page):
        folder = notebook.get_attachments_dir(page)
        if not folder or notebook.readonly or page.readonly:
            raise ValueError('This page has no writable attachment folder.')
        selected = choose_csv(parent, 'Insert CSV')
        if not selected:
            raise ValueError('Insertion cancelled')
        try:
            path = Path(selected)
            contents = read_bytes(path.resolve())
        except CSV_ERRORS as error:
            message(parent, 'Could not open the CSV.', str(error))
            raise ValueError('Import failed') from error
        edit = edit_settings(parent, contents, OPTIONS, load, axes, chart_svg, title='Import CSV')
        if edit is None:
            raise ValueError('Insertion cancelled')
        try:
            settings, _table = edit
            attrib, _data = self.new_object()
            attrib.update(settings)
            last_view = notebook.state['CsvView'].setdefault('last_view', 'table')
            if last_view in ('table', 'chart'):
                attrib['view'] = last_view
            attrib['src'] = import_csv(folder.path, contents)
            attrib['filename'] = path.name
        except CSV_ERRORS as error:
            message(parent, 'Could not import the CSV.', str(error))
            raise ValueError('Import failed') from error
        return self.model_from_data(notebook, page, attrib, '')

    def format_html(self, dumper, attrib, _data):
        linker = dumper.linker
        try:
            folder = linker.notebook.get_attachments_dir(linker.source)
            source = attachment(folder.path, attrib['src'])
            table = load(read_bytes(source), attrib)
            body = chart_svg(table, attrib).svg if attrib['view'] == 'chart' else render_table(table)
        except (AttributeError, ValueError, OSError, csv.Error) as error:
            return [f'<p>Could not display CSV: {escape(str(error))}</p>\n']
        return [f'<figure class="zim-csv-view">{body}<figcaption>{escape(attrib["filename"])}</figcaption></figure>\n']
