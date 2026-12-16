"""Native GTK insertion, settings, and preview controls."""

import csv
from unicodedata import normalize

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango
from zim.gui.insertedobjects import InsertedObjectWidget

from .chart import CHART_WIDTH, chart_height
from .columns import MAX_MANUAL_WIDTH, MIN_MANUAL_WIDTH, fit_columns
from .data import MAX_SERIES, date_value, number


def message(parent, title, detail):
    dialog = Gtk.MessageDialog(transient_for=parent.get_toplevel(), modal=True,
                               message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE, text=title)
    dialog.format_secondary_text(detail)
    try:
        dialog.run()
    finally:
        dialog.destroy()


def choose_csv(parent, title):
    dialog = Gtk.FileChooserDialog(title=title, transient_for=parent.get_toplevel(), modal=True,
                                   action=Gtk.FileChooserAction.OPEN)
    dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
    dialog.add_button('Select', Gtk.ResponseType.OK)
    file_filter = Gtk.FileFilter()
    file_filter.set_name('CSV and TSV files')
    for pattern in ('*.[cC][sS][vV]', '*.[tT][sS][vV]'):
        file_filter.add_pattern(pattern)
    dialog.add_filter(file_filter)
    all_files = Gtk.FileFilter()
    all_files.set_name('All files')
    all_files.add_pattern('*')
    dialog.add_filter(all_files)
    try:
        return dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
    finally:
        dialog.destroy()


class ChartCanvas(Gtk.Overlay):
    def __init__(self, *, width=-1, height=338):
        super().__init__(width_request=width, height_request=height)
        self.pixbuf = None
        self.plot = None
        self.active_row = None
        self.canvas = Gtk.DrawingArea()
        self.canvas.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.canvas.connect('draw', self._draw_chart)
        self.canvas.connect('motion-notify-event', self._hover)
        self.canvas.connect('leave-notify-event', self._clear_hover)
        self.add(self.canvas)
        self.canvas.show()
        self.popup = Gtk.Frame(valign=Gtk.Align.START, halign=Gtk.Align.END, margin=6, no_show_all=True)
        self.popup.get_style_context().add_class('background')
        self.values = Gtk.Label(xalign=0, margin=6, ellipsize=Pango.EllipsizeMode.END, max_width_chars=42)
        self.popup.add(self.values)
        self.values.show()
        self.add_overlay(self.popup)
        self.set_overlay_pass_through(self.popup, True)
        self.connect('unmap', self._clear_hover)

    def set_plot(self, plot):
        loader = GdkPixbuf.PixbufLoader.new_with_type('svg')
        loader.write(plot.svg.encode('utf-8'))
        loader.close()
        self.pixbuf = loader.get_pixbuf()
        self.plot = plot
        self._clear_hover()
        self.canvas.queue_draw()

    def _chart_transform(self):
        width, height = self.get_allocated_width(), self.get_allocated_height()
        scale = min(width / self.pixbuf.get_width(), height / self.pixbuf.get_height())
        return (scale, (width - scale * self.pixbuf.get_width()) / 2,
                (height - scale * self.pixbuf.get_height()) / 2)

    def _clear_hover(self, *_args):
        self.active_row = None
        self.popup.hide()
        self.canvas.queue_draw()
        return False

    def _hover(self, _widget, event):
        if self.plot is None:
            return False
        scale, left, top = self._chart_transform()
        x0, y0, x1, y1 = self.plot.bounds
        if scale <= 0:
            return self._clear_hover()
        x, y = (event.x - left) / scale, (event.y - top) / scale
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return self._clear_hover()
        row = self.plot.row_at(x)
        if row is not self.active_row:
            self.active_row = row
            self.values.set_text(row.label)
            self.canvas.queue_draw()
        self.popup.set_halign(Gtk.Align.END if x < (x0 + x1) / 2 else Gtk.Align.START)
        self.popup.show()
        return False

    def _draw_chart(self, widget, cr):
        if self.pixbuf:
            scale, left, top = self._chart_transform()
            cr.translate(left, top)
            cr.scale(scale, scale)
            Gdk.cairo_set_source_pixbuf(cr, self.pixbuf, 0, 0)
            cr.paint()
            if self.active_row is not None:
                _, top, _, bottom = self.plot.bounds
                x = self.active_row.x
                cr.set_source_rgba(.2, .28, .34, .6)
                cr.set_line_width(1 / scale)
                cr.move_to(x, top)
                cr.line_to(x, bottom)
                cr.stroke()
        return False


def edit_settings(parent, contents, current, load, axes, chart_svg, title='CSV Settings'):
    dialog = Gtk.Dialog(title=title, transient_for=parent.get_toplevel(), modal=True, default_width=850,
                        destroy_with_parent=True)
    dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
    apply = dialog.add_button('Apply', Gtk.ResponseType.OK)
    area = dialog.get_content_area()
    area.set_border_width(12)
    body = Gtk.Box(spacing=16)
    area.pack_start(body, True, True, 0)
    form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    body.pack_start(form, False, False, 0)
    preview_frame = Gtk.Frame(label='Chart preview')
    body.pack_start(preview_frame, True, True, 0)
    preview = Gtk.Stack(margin=8)
    preview_frame.add(preview)
    canvas = ChartCanvas(width=240, height=200)
    canvas.get_accessible().set_name('Chart preview')
    preview.add_named(canvas, 'chart')
    hint = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, margin=12, max_width_chars=32)
    hint.get_style_context().add_class('dim-label')
    preview.add_named(hint, 'hint')
    grid = Gtk.Grid(column_spacing=12, row_spacing=6)
    form.add(grid)
    controls = {}

    def combo(key, label, options):
        row = len(controls)
        control = Gtk.ComboBoxText(hexpand=True)
        for value, name in options:
            control.append(value, name)
        if not control.set_active_id(current[key]):
            control.set_active(0)
        caption = Gtk.Label(label=label, xalign=0)
        caption.set_mnemonic_widget(control)
        control.get_accessible().set_name(label)
        grid.attach(caption, 0, row, 1, 1)
        grid.attach(control, 1, row, 1, 1)
        controls[key] = control
        return control

    combo('delimiter', 'Separator', (('auto', 'Detect automatically'), ('comma', 'Comma'),
                                     ('semicolon', 'Semicolon'), ('tab', 'Tab')))
    combo('header', 'First row', (('yes', 'Column headings'), ('no', 'Data')))
    combo('encoding', 'Encoding', (('utf-8', 'UTF-8'), ('windows-1252', 'Windows-1252')))
    combo('decimal', 'Decimal mark', (('dot', 'Dot (12.5)'), ('comma', 'Comma (12,5)')))
    combo('kind', 'Chart type', (('line', 'Line'), ('scatter', 'Scatter'), ('bar', 'Bar')))
    combo('axis', 'X axis type', (('auto', 'Detect automatically'), ('date', 'ISO date or time'),
                                 ('number', 'Number'), ('category', 'Category')))
    x_control = combo('x', 'X column', ())
    form.add(Gtk.Label(label=f'Y columns (up to {MAX_SERIES})', xalign=0))
    choices = Gtk.ListStore(bool, str, int)
    series = Gtk.TreeView(model=choices, headers_visible=False)
    series.get_accessible().set_name('Select Y columns')
    toggle = Gtk.CellRendererToggle(activatable=True)
    series.append_column(Gtk.TreeViewColumn('Use', toggle, active=0))
    series.append_column(Gtk.TreeViewColumn('Column', Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END), text=1))
    scroll = Gtk.ScrolledWindow(min_content_height=94, shadow_type=Gtk.ShadowType.IN)
    scroll.add(series)
    form.pack_start(scroll, True, True, 0)
    status = Gtk.Label(xalign=0, wrap=True)
    form.add(status)
    working = dict(current)
    table = None
    building = False

    def settings():
        new = {key: control.get_active_id() for key, control in controls.items() if key != 'x'}
        new['x'] = x_control.get_active_id() or '0'
        new['ys'] = ','.join(str(row[2]) for row in choices if row[0])
        return new

    def refresh_preview(_control=None):
        new = settings()
        try:
            if table is None:
                raise ValueError('Choose import settings that can read this CSV to preview a chart.')
            if not new['ys']:
                raise ValueError('Select a numeric Y column to preview a chart.')
            canvas.set_plot(chart_svg(table, new))
        except (ValueError, GLib.Error) as error:
            hint.set_text(str(error))
            preview.set_visible_child_name('hint')
        else:
            preview.set_visible_child_name('chart')

    def refresh(_control=None):
        nonlocal table, building
        if building:
            return
        building = True
        new = settings()
        working.update({key: value for key, value in new.items() if key not in ('x', 'ys')})
        try:
            table = load(contents, working)
        except (ValueError, csv.Error) as error:
            table = None
            status.set_text(str(error))
            apply.set_sensitive(False)
        else:
            status.set_text(f'{len(table.rows):,} rows · {len(table.headers)} columns')
            apply.set_sensitive(True)
        x_control.remove_all()
        choices.clear()
        if table is not None:
            x, ys = axes(table, working)
            for i, label in enumerate(table.headers):
                x_control.append(str(i), label)
                choices.append([i in ys, label, i])
            x_control.set_active_id(str(x))
        building = False
        refresh_preview()

    def change_x(_control):
        if building:
            return
        x = x_control.get_active_id()
        for row in choices:
            if str(row[2]) == x:
                row[0] = False
        working.update(settings())
        refresh_preview()

    def select_y(_toggle, path):
        row = choices[path]
        if str(row[2]) != x_control.get_active_id() and (row[0] or sum(r[0] for r in choices) < MAX_SERIES):
            row[0] = not row[0]
            working.update(settings())
            refresh_preview()

    for key in ('delimiter', 'header', 'encoding', 'decimal'):
        controls[key].connect('changed', refresh)
    for key in ('kind', 'axis'):
        controls[key].connect('changed', refresh_preview)
    x_control.connect('changed', change_x)
    toggle.connect('toggled', select_y)
    dialog.show_all()
    refresh()
    try:
        if dialog.run() == Gtk.ResponseType.OK and table is not None:
            return settings(), table
    finally:
        dialog.destroy()
    return None


def folded(value):
    return normalize('NFC', normalize('NFD', value).casefold())


class CsvWidget(InsertedObjectWidget):
    expand = False

    def __init__(self, model, chart_svg, axes):
        super().__init__()
        self.model = model
        self.chart_svg = chart_svg
        self.axes = axes
        self.monitor = None
        self.reload_timer = 0
        self.filter_model = None
        self.query = ()
        self.syncing = False
        self.parent_handler = None
        self.wrap_width = 0
        self.series_count = 1
        self.column_layout = []
        self.saved_widths = model.get_column_widths()
        self.applying_widths = False

        tools = Gtk.Box(spacing=4, margin=4)
        self.add_header(tools)
        modes = Gtk.Box()
        modes.get_style_context().add_class('linked')
        tools.pack_start(modes, False, False, 0)
        self.table_button = Gtk.RadioButton.new_with_label_from_widget(None, 'Table')
        self.chart_button = Gtk.RadioButton.new_with_label_from_widget(self.table_button, 'Chart')
        for mode, button in (('table', self.table_button), ('chart', self.chart_button)):
            button.set_mode(False)
            button.connect('toggled', self._switch, mode)
            modes.add(button)
        self.filename = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=32)
        tools.pack_start(self.filename, True, True, 0)
        self.stack = Gtk.Stack()
        # A change in the text anchor's height can clamp the page's scroll
        # position near the bottom. Keep the same height in either view.
        self.stack.set_vhomogeneous(True)
        self.stack.set_hhomogeneous(False)
        self.add(self.stack)
        table_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.stack.add_named(table_box, 'table')
        self.search = Gtk.SearchEntry(placeholder_text='Filter CSV rows', margin_start=4, margin_end=4)
        self.search.connect('search-changed', self._filter)
        table_box.pack_start(self.search, False, False, 0)
        self.table_scroll = Gtk.ScrolledWindow()
        table_box.pack_start(self.table_scroll, True, True, 0)
        self.tree = Gtk.TreeView(enable_search=False)
        self.tree.set_grid_lines(Gtk.TreeViewGridLines.BOTH)
        self.tree.connect('button-press-event', self._table_context_click)
        self.tree.connect('popup-menu', self._table_context_menu)
        self.table_scroll.add(self.tree)
        self.chart = ChartCanvas(height=-1)
        self.stack.add_named(self.chart, 'chart')
        self.notice = Gtk.Label(xalign=0, wrap=True, margin=8)
        self.stack.add_named(self.notice, 'notice')
        self.connect('parent-set', self._parent_changed)
        changed = model.connect('changed', self._update)
        reloaded = model.connect('reloaded', self._update)
        self.connect('destroy', self._cleanup, changed, reloaded)
        tools.show_all()
        self.stack.show_all()
        self._update(model)
        self._watch()

    def _parent_changed(self, _widget, old_parent):
        if old_parent is not None and self.parent_handler is not None:
            old_parent.disconnect(self.parent_handler)
            self.parent_handler = None
        parent = self.get_parent()
        if isinstance(parent, Gtk.TextView):
            self.parent_handler = parent.connect('notify::editable', self._update_editable)
        self._update_editable()

    def _editable(self):
        parent = self.get_parent()
        return not self.model.readonly and (not isinstance(parent, Gtk.TextView) or parent.get_editable())

    def _update_editable(self, *_args):
        editable = self._editable()
        for button in (self.table_button, self.chart_button):
            button.set_sensitive(editable)

    def populate_popup(self, menu):
        editable = self._editable()
        for label, callback, sensitive in (
            ('Replace CSV…', self.model.replace, editable),
            ('CSV Settings…', self.model.configure, editable and self.model.contents is not None),
        ):
            item = Gtk.MenuItem(label=label)
            item.set_sensitive(sensitive)
            item.connect('activate', lambda _item, action=callback: action(self))
            menu.append(item)
        if self.stack.get_visible_child_name() == 'table' and self.saved_widths:
            reset = Gtk.MenuItem(label='Reset Column Widths')
            reset.connect('activate', self._reset_widths)
            menu.append(reset)

    def _table_context_click(self, _tree, event):
        if Gdk.Event.triggers_context_menu(event) and event.type == Gdk.EventType.BUTTON_PRESS:
            self._do_popup_menu(event)
            return True
        return False

    def _table_context_menu(self, _tree):
        self._do_popup_menu(None)
        return True

    def set_textview_wrap_width(self, width):
        self.wrap_width = width
        self._fit_to_page()

    def _fit_to_page(self):
        width = min(CHART_WIDTH, self.wrap_width) if self.wrap_width > 0 else CHART_WIDTH
        height = max(1, round((width - 8) * chart_height(self.series_count) / CHART_WIDTH))
        self.set_size_request(width, -1)
        self.chart.set_size_request(-1, height)
        self._fit_columns(width)

    def _fit_columns(self, width):
        sizes = fit_columns(tuple(size for _, size in self.column_layout), self.saved_widths, width)
        self.applying_widths = True
        try:
            for (column, _), size in zip(self.column_layout, sizes):
                if column.get_fixed_width() != size:
                    column.set_fixed_width(size)
        finally:
            self.applying_widths = False

    def _remember_width(self, column, _prop, index):
        if not self.applying_widths:
            width = column.get_fixed_width()
            if MIN_MANUAL_WIDTH <= width <= MAX_MANUAL_WIDTH and self.saved_widths.get(index) != width:
                self.saved_widths[index] = width
                self.model.save_column_widths(self.saved_widths)

    def _reset_widths(self, _item):
        self.saved_widths.clear()
        self.model.save_column_widths(self.saved_widths)
        self._fit_to_page()

    def _switch(self, button, mode):
        if button.get_active() and not self.syncing:
            self.model.set_view(mode)

    def _watch(self):
        try:
            source = Gio.File.new_for_path(str(self.model.source()))
            self.monitor = source.monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
            self.monitor.connect('changed', self._file_changed)
        except (ValueError, GLib.Error):
            pass

    def _file_changed(self, *_args):
        if self.reload_timer:
            GLib.source_remove(self.reload_timer)
        self.reload_timer = GLib.timeout_add(180, self._reload)

    def _reload(self):
        self.reload_timer = 0
        self.model.reload()
        return GLib.SOURCE_REMOVE

    def _cleanup(self, _widget, changed, reloaded):
        self.model.disconnect(changed)
        self.model.disconnect(reloaded)
        if self.reload_timer:
            GLib.source_remove(self.reload_timer)
        if self.monitor is not None:
            self.monitor.cancel()

    def _update(self, model):
        self._update_editable()
        self.filename.set_text(model.attrib['filename'] or 'CSV attachment')
        chart = model.attrib['view'] == 'chart'
        self.syncing = True
        (self.chart_button if chart else self.table_button).set_active(True)
        self.syncing = False
        self.series_count = len(self.axes(model.table, model.attrib)[1]) if model.table is not None else 1
        if model.table is None:
            self._show_notice(model.error or 'No CSV is attached.')
        elif chart:
            try:
                self.chart.set_plot(self.chart_svg(model.table, model.attrib))
                self.stack.set_visible_child_name('chart')
            except (ValueError, GLib.Error) as error:
                self._show_notice(str(error))
        else:
            self._load_table(model.table)
            self.stack.set_visible_child_name('table')
        self._fit_to_page()

    def _show_notice(self, text):
        self.notice.set_text(text)
        self.stack.set_visible_child_name('notice')

    def _load_table(self, table):
        old_model = self.tree.get_model()
        old_sort = old_model.get_sort_column_id() if old_model is not None else (None, None)
        self.tree.set_model(None)
        self.column_layout.clear()
        for column in self.tree.get_columns():
            self.tree.remove_column(column)
        rows = table.rows
        searchable = [folded(' '.join(row)) for row in rows]
        store = Gtk.ListStore(int)
        for index in range(len(rows)):
            store.append([index])
        self.filter_model = store.filter_new()
        self.filter_model.set_visible_func(lambda model, row, _data: all(
            term in searchable[model[row][0]] for term in self.query))
        sorted_model = Gtk.TreeModelSort.new_with_model(self.filter_model)

        def csv_order(model, left, right, _data):
            return model[left][0] - model[right][0]

        # Default order is the original row order, including when filtered.
        sorted_model.set_default_sort_func(csv_order, None)
        keys = {}
        headers = []
        up, down = '▴', '▾'
        arrow_style = Pango.AttrList()
        arrow_style.insert(Pango.attr_scale_new(.8))

        def compare(model, left, right, column):
            if column not in keys:
                def key(value):
                    numeric = number(value, self.model.attrib['decimal'] == 'comma')
                    if numeric is not None:
                        return 0, numeric
                    date = date_value(value)
                    return (1, date) if date is not None else (2, folded(value))
                keys[column] = [key(row[column]) for row in rows]
            lkey, rkey = (keys[column][model[item][0]] for item in (left, right))
            return (lkey > rkey) - (lkey < rkey)

        def cycle_sort(_column, index):
            selected, order = sorted_model.get_sort_column_id()
            if selected != index:
                sorted_model.set_sort_column_id(index, Gtk.SortType.ASCENDING)
            elif order == Gtk.SortType.ASCENDING:
                sorted_model.set_sort_column_id(index, Gtk.SortType.DESCENDING)
            else:
                sorted_model.set_sort_column_id(Gtk.TREE_SORTABLE_DEFAULT_SORT_COLUMN_ID, Gtk.SortType.ASCENDING)

        for i, header in enumerate(table.headers):
            cell = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, single_paragraph_mode=True)
            column = Gtk.TreeViewColumn(header, cell)
            column.set_cell_data_func(cell, lambda _c, renderer, model, item, key:
                                      renderer.set_property('text', rows[model[item][0]][key]), i)
            column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            column.set_min_width(MIN_MANUAL_WIDTH)
            column.set_max_width(MAX_MANUAL_WIDTH)
            column.set_resizable(True)
            # Adding a native sort ID lets GTK reserve space for its own sort
            # indicator after a click. Use only our compact sort marker instead.
            column.set_clickable(True)
            column.connect('clicked', cycle_sort, i)
            heading = Gtk.Box(spacing=3)
            label = Gtk.Label(label=header, xalign=0, ellipsize=Pango.EllipsizeMode.END)
            arrow = Gtk.Label(attributes=arrow_style)
            heading.pack_start(label, True, True, 0)
            heading.pack_end(arrow, False, False, 0)
            heading.show_all()
            column.set_widget(heading)
            self.tree.append_column(column)
            mark_width = 0
            for mark in (up, down):
                arrow.set_text(mark)
                mark_width = max(mark_width, arrow.get_preferred_width()[1])
            arrow.set_text('')
            arrow.set_size_request(mark_width, -1)
            # Use the actual font and header-button padding, not the character count.
            title_width = label.create_pango_layout(header).get_pixel_size()[0]
            button = column.get_button()
            style = button.get_style_context()
            state = style.get_state()
            padding, border = style.get_padding(state), style.get_border(state)
            chrome = padding.left + padding.right + border.left + border.right
            width = title_width + heading.get_spacing() + mark_width + chrome + 8
            self.column_layout.append((column, width))
            column.connect('notify::fixed-width', self._remember_width, str(i))
            sorted_model.set_sort_func(i, compare, i)
            headers.append((header, heading, arrow))

        def show_sort_direction(model):
            selected, order = model.get_sort_column_id()
            for index, (title, heading, arrow) in enumerate(headers):
                direction = ''
                if index == selected:
                    ascending = order == Gtk.SortType.ASCENDING
                    direction = 'ascending' if ascending else 'descending'
                    arrow.set_text(up if ascending else down)
                else:
                    arrow.set_text('')
                heading.set_tooltip_text(f'{title} — sorted {direction}' if direction else title)

        self.tree.set_model(sorted_model)
        sorted_model.connect_after('sort-column-changed', show_sort_direction)
        if old_sort[0] is not None and 0 <= old_sort[0] < len(table.headers):
            sorted_model.set_sort_column_id(*old_sort)
        show_sort_direction(sorted_model)

    def _filter(self, _entry):
        self.query = tuple(folded(self.search.get_text()).split())
        if self.filter_model is not None:
            self.filter_model.refilter()
