"""GTK task grid and filter controls."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
import json

from gi.repository import Gdk, GLib, GObject, Gtk, Pango
from zim.notebook import Path

from .model import PRIORITIES, Task, caseless, project_and_tags


TITLE, STATUS, PROJECT, TAGS, UPDATED, COMMENTS, SOURCE, ORDINAL, DATE, FULL_COMMENTS, STAR, STAR_KEY, ELIGIBLE = range(13)
PRIORITY = 13
LIGHT_COLORS = {'A': '#b52525', 'B': '#905400', 'C': '#2468a1'}
DARK_COLORS = {'A': '#ff9898', 'B': '#ffc074', 'C': '#91caff'}
TEXT_FILTERS = ('search', 'tags', 'updated')
CHOICE_FILTERS = ('projects', 'statuses')
STARRED_SEARCH = 'Starred Tasks'
SEARCH_DELAY_MS = 150


@dataclass(frozen=True)
class SearchRow:
    task: Task
    text: str
    tags: tuple[str, ...]
    displayed_tags: str
    date: str
    star_key: str


class StarRenderer(Gtk.CellRendererText):
    # Keep the text binding for accessibility and sorting. GTK replaces text
    # colors on selection, so paint the filled star independently of the theme.
    def do_render(self, cr, widget, background_area, cell_area, flags):
        if self.props.text != '★':
            return Gtk.CellRendererText.do_render(self, cr, widget, background_area, cell_area, flags)

        size = 0.75 * min(24, cell_area.width - 2, cell_area.height - 2)
        if size <= 0:
            return
        cr.save()
        cr.translate(cell_area.x + (cell_area.width - size) / 2,
                     cell_area.y + (cell_area.height - size) / 2)
        cr.scale(size / 24, size / 24)
        cr.move_to(12, 1)
        for point in ((15.3, 8), (23, 9), (17.4, 14.4), (18.8, 22), (12, 18.3),
                      (5.2, 22), (6.6, 14.4), (1, 9), (8.7, 8)):
            cr.line_to(*point)
        cr.close_path()
        cr.set_source_rgb(1, 0.84, 0)
        cr.fill_preserve()
        cr.set_source_rgb(0.38, 0.25, 0)
        cr.set_line_width(1.3)
        cr.stroke()
        cr.restore()


class TaskTable(Gtk.Window):
    def __init__(self, parent, index, open_task):
        super().__init__(title='Task Table')
        parent_connection = parent.connect('destroy', lambda _parent: self.destroy())
        self.connect('destroy', lambda _table: parent.disconnect(parent_connection))
        state = index.ui.get('window', {})
        self.window_size = state.get('size', [1180, 620])
        self.set_default_size(*self.window_size)
        self.window_position = state.get('position')
        self.can_position_window = self.get_display().__gtype__.name != 'GdkWaylandDisplay'
        if self.window_position is not None and self.can_position_window:
            self._restore_position(*self.window_position)
        self.connect('configure-event', self._remember_geometry)
        self.index = index
        self.open_task = open_task
        self.rebuilding = False
        self.search_timeout = 0
        self.search_pages = {}
        self.search_roots = ()
        self.starred_only = False
        self._normal_filters = None  # Set only while a saved search is open.
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
        self.add(layout)

        toolbar = Gtk.Box(spacing=6)
        layout.pack_start(toolbar, False, False, 0)
        self.search_menu = Gtk.MenuButton(image=Gtk.Image.new_from_icon_name('system-search-symbolic', Gtk.IconSize.BUTTON),
                                          tooltip_text='Saved Searches')
        self.search_menu.get_accessible().set_name('Saved Searches')
        toolbar.pack_start(self.search_menu, False, False, 0)
        self.search_mode = Gtk.Label()
        toolbar.pack_start(self.search_mode, False, False, 0)
        self._build_search_menu()
        self.search = Gtk.SearchEntry(placeholder_text='Search tasks, comments, and pages')
        self.search.get_accessible().set_name('Search tasks, comments, and pages')
        self.search.connect('changed', self._queue_search)
        self.search.connect('activate', self._populate)
        self.connect('destroy', self._cancel_search)
        toolbar.pack_start(self.search, True, True, 0)
        refresh = Gtk.Button(label='Refresh')
        refresh.connect('clicked', self._refresh)
        toolbar.pack_end(refresh, False, False, 0)
        clear = Gtk.Button(label='Clear Filters')
        clear.connect('clicked', self._clear_filters)
        toolbar.pack_end(clear, False, False, 0)

        grid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        layout.pack_start(grid, True, True, 0)
        self.filter_row = Gtk.Layout()
        self.filter_row.get_style_context().add_class('background')
        grid.pack_start(self.filter_row, False, True, 0)

        self.projects = self._filter('Project')
        self.tags = self._text_filter('Filter tags')
        self.tags.set_tooltip_text('Separate tags with commas. Tasks must match every entry.')
        self.tag_options = Gtk.ListStore(str, str)
        completion = Gtk.EntryCompletion(model=self.tag_options, text_column=0, minimum_key_length=1)
        completion.set_match_func(self._match_tag_suggestion)
        completion.connect('match-selected', self._select_tag_suggestion)
        self.tags.set_completion(completion)
        self.statuses = self._filter('Status')
        self.updated = self._text_filter('Filter dates')
        self.priority_filter = Gtk.MenuButton()
        self.priority_filter.get_accessible().set_name('Filter priorities')
        self.priority_filter.connect('focus-in-event', self._reveal_filter)
        menu = Gtk.Menu()
        self.priority_choices = {}
        for value in PRIORITIES:
            choice = Gtk.CheckMenuItem(label=value or 'No priority')
            choice.connect('toggled', self._priority_filter_changed)
            self.priority_choices[value] = choice
            menu.append(choice)
        menu.show_all()
        self.priority_filter.set_popup(menu)
        controls = {STATUS: self.statuses, PROJECT: self.projects, TAGS: self.tags, UPDATED: self.updated,
                    PRIORITY: self.priority_filter}
        self.filter_cells = []
        self.filter_layout_idle = 0

        self.model = Gtk.TreeStore(str, str, str, str, str, str, str, int, GObject.TYPE_INT64, str, str, str, bool, str)
        self.model.set_sort_func(PRIORITY, self._compare_priority)
        self.tree = Gtk.TreeView(model=self.model, enable_search=False)
        self.tree.connect('style-updated', self._update_colors)
        self._update_colors(self.tree)
        self.tree.set_grid_lines(Gtk.TreeViewGridLines.BOTH)
        for heading, key, width in (
            ('★', STAR, 44), ('Priority', PRIORITY, 100), ('Project', PROJECT, 116), ('Tags', TAGS, 156),
            ('Task', TITLE, 300), ('Status', STATUS, 116), ('Updated', UPDATED, 136),
            ('Comments', COMMENTS, 270),
        ):
            renderer = StarRenderer(xalign=0.5, scale=1.3) if key == STAR else Gtk.CellRendererText(
                ellipsize=Pango.EllipsizeMode.END, single_paragraph_mode=True)
            column = Gtk.TreeViewColumn(heading, renderer, text=key)
            if key == PRIORITY:
                self.priority_column = column
                renderer.set_properties(xalign=0.5, weight=Pango.Weight.BOLD)
                column.set_cell_data_func(renderer, self._style_priority)
                tip = Gtk.Label(label=heading)
                tip.set_tooltip_text('Click a priority cell or press A, B or C on a selected task. Press 0 to clear.')
                column.set_widget(tip)
                tip.show()
            column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
            column.set_fixed_width(state.get('widths', {}).get(str(key), width))
            column.set_min_width(36 if key == STAR else 90)
            column.set_resizable(True)
            column.set_sort_column_id(DATE if key == UPDATED else key)
            self.tree.append_column(column)
            cell = Gtk.Box()
            if key == STAR:
                self.star_column = column
                column.set_alignment(0.5)
                tip = Gtk.Label(label='★', xalign=0.5, hexpand=True)
                tip.get_accessible().set_name('Starred')
                tip.set_tooltip_text('Click a star cell or press Space on a selected task to toggle its star.')
                column.set_widget(tip)
                tip.show()
            elif key in controls:
                cell.pack_start(controls[key], True, True, 2)
            self.filter_row.put(cell, 0, 0)
            self.filter_cells.append((column, cell))
            column.connect('notify::width', self._queue_filter_layout)
            if key == TITLE:
                self.tree.set_expander_column(column)
        window = Gtk.ScrolledWindow()
        window.add(self.tree)
        grid.pack_start(window, True, True, 0)
        self.grid_scroll = window.get_hadjustment()
        self.grid_scroll.connect('value-changed', self._sync_filter_scroll)
        self.filter_row.connect('size-allocate', self._queue_filter_layout)
        self.connect('destroy', self._cancel_filter_layout)
        self.tree.connect('row-activated', self._activate)
        self.tree.connect('button-press-event', self._cell_clicked)
        self.tree.connect('key-press-event', self._key_pressed)
        self.tree.get_selection().connect('changed', self._selection_changed)

        detail = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN, min_content_height=72)
        self.detail = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                    left_margin=8, right_margin=8, top_margin=6)
        self.detail.get_accessible().set_name('Full comments for selected task')
        detail.add(self.detail)
        layout.pack_start(detail, False, True, 0)
        self.summary = Gtk.Label(xalign=0, wrap=True)
        layout.pack_start(self.summary, False, False, 0)

        connection = self.index.connect('tasks-changed', self._index_changed)
        self.connect('destroy', self._save_window, connection)
        self._index_changed(index)
        self._apply_filters({**state.get('filters', {}), 'starred': False})
        if state.get('sort'):
            key, descending = state['sort']
            if key != SOURCE:
                self.model.set_sort_column_id(key, Gtk.SortType.DESCENDING if descending else Gtk.SortType.ASCENDING)
        self._queue_filter_layout()

    def _restore_position(self, x, y):
        display = self.get_display()
        monitor = display.get_monitor_at_point(x, y)
        if monitor is not None:
            area = monitor.get_workarea()
            # Keep the title bar reachable if the monitor layout changed.
            x = max(area.x, min(x, area.x + area.width - 80))
            y = max(area.y, min(y, area.y + area.height - 40))
        self.move(x, y)

    def _remember_geometry(self, _window, event):
        if event.window.get_state() & (Gdk.WindowState.MAXIMIZED | Gdk.WindowState.FULLSCREEN):
            return False
        self.window_size = [event.width, event.height]
        if self.can_position_window:
            self.window_position = list(self.get_position())
        return False

    def _save_window(self, _window, connection):
        self.index.disconnect(connection)
        key, order = self.model.get_sort_column_id()
        self.index.save_ui('window', {
            'size': self.window_size,
            'position': self.window_position,
            'widths': {str(column.get_sort_column_id() if column.get_sort_column_id() != DATE else UPDATED):
                       column.get_fixed_width() for column, _cell in self.filter_cells},
            'filters': self._filters() if self._normal_filters is None else self._normal_filters,
            'sort': [key, order == Gtk.SortType.DESCENDING] if key is not None and key >= 0 else None,
        })

    def _filters(self):
        return {
            **{name: getattr(self, name).get_text() for name in TEXT_FILTERS},
            **{name: getattr(self, name).get_active_id() or '' for name in CHOICE_FILTERS},
            'starred': self.starred_only,
            'priorities': self._priorities(),
        }

    def _apply_filters(self, filters):
        self.rebuilding = True
        try:
            for name in TEXT_FILTERS:
                value = filters.get(name, '')
                if name == 'search':  # Include the two former text fields in old saved searches.
                    value = ' '.join(filters[key] for key in ('search', 'comments', 'source') if filters.get(key))
                getattr(self, name).set_text(value)
            for name in CHOICE_FILTERS:
                combo = getattr(self, name)
                value = filters.get(name, '')
                if value and not combo.set_active_id(value):
                    combo.append(value, value)
                    combo.set_active_id(value)
                elif not value:
                    combo.set_active(0)
            for value, choice in self.priority_choices.items():
                choice.set_active(value in filters.get('priorities', ()))
            self._priority_filter_changed()
            self.starred_only = filters.get('starred', False)
            self.search_mode.set_text('★ ' + STARRED_SEARCH if self.starred_only else '')
        finally:
            self.rebuilding = False
        self._populate()

    def open_saved_search(self, filters):
        if self._normal_filters is None:
            self._normal_filters = self._filters()
        self._apply_filters(filters)

    def open_normal_view(self):
        filters = self._filters() if self._normal_filters is None else self._normal_filters
        self._normal_filters = None
        self._apply_filters({**filters, 'tags': '', 'starred': False})

    def _build_search_menu(self):
        menu = Gtk.Menu()

        def append(label, callback, parent=menu):
            item = Gtk.MenuItem(label=label)
            if callback is not None:
                item.connect('activate', callback)
            parent.append(item)
            return item

        append('★ ' + STARRED_SEARCH, lambda _item: self.open_saved_search({'starred': True}))
        searches = self.index.ui.get('searches', {})
        for name in sorted(searches, key=str.casefold):
            append(name, lambda _item, filters=searches[name]: self.open_saved_search(filters))
        menu.append(Gtk.SeparatorMenuItem())
        append('Save Current Search…', self._save_search)
        if searches:
            remove = append('Remove Saved Search', None)
            submenu = Gtk.Menu()
            remove.set_submenu(submenu)
            for name in sorted(searches, key=str.casefold):
                append(name, lambda _item, name=name: self._remove_search(name), submenu)
            submenu.show_all()
        menu.show_all()
        self.search_menu.set_popup(menu)

    def _save_search(self, _item):
        dialog = Gtk.Dialog(title='Save Search', transient_for=self, modal=True)
        dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
        save = dialog.add_button('Save', Gtk.ResponseType.OK)
        save.set_sensitive(False)
        dialog.set_default_response(Gtk.ResponseType.OK)
        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(6)
        label = Gtk.Label(label='Search name:', xalign=0)
        name = Gtk.Entry(activates_default=True)
        label.set_mnemonic_widget(name)
        name.get_accessible().set_name('Search name')
        content.add(label)
        content.add(name)
        searches = self.index.ui.get('searches', {}).copy()
        unavailable = {STARRED_SEARCH.casefold(), *(key.casefold() for key in searches)}
        feedback = Gtk.Label(xalign=0)
        content.add(feedback)

        def validate(entry):
            text = entry.get_text().strip()
            duplicate = text.casefold() in unavailable
            feedback.set_text('That search name is already in use.' if duplicate else '')
            save.set_sensitive(bool(text) and not duplicate)

        name.connect('changed', validate)
        dialog.show_all()
        name.grab_focus()
        response = dialog.run()
        key = name.get_text().strip()
        dialog.destroy()
        if response == Gtk.ResponseType.OK and key and key.casefold() not in unavailable:
            searches[key] = self._filters()
            self.index.save_ui('searches', searches)
            self._build_search_menu()

    def _remove_search(self, name):
        searches = self.index.ui.get('searches', {}).copy()
        searches.pop(name, None)
        self.index.save_ui('searches', searches)
        self._build_search_menu()

    def _root_paths(self):
        notebook = self.index.notebook
        return [notebook.layout.map_page(Path(name))[1].relpath(notebook.folder) for name in self.index.roots]

    def _priorities(self):
        return [value for value, choice in self.priority_choices.items() if choice.get_active()]

    def _priority_filter_changed(self, *_args):
        labels = [value or '—' for value in self._priorities()]
        self.priority_filter.set_label((' '.join(labels) or 'All') + ' ▾')
        self._populate()

    def _filter(self, title):
        combo = Gtk.ComboBoxText()
        combo.get_accessible().set_name(title)
        for renderer in combo.get_cells():
            renderer.set_property('ellipsize', Pango.EllipsizeMode.END)
            renderer.set_property('width-chars', 5)
        combo.connect('changed', self._populate)
        combo.connect('focus-in-event', self._reveal_filter)
        return combo

    def _text_filter(self, hint):
        entry = Gtk.Entry(placeholder_text=hint, width_chars=1)
        entry.get_accessible().set_name(hint)
        entry.connect('changed', self._queue_search)
        entry.connect('activate', self._populate)
        entry.connect('focus-in-event', self._reveal_filter)
        return entry

    def _match_tag_suggestion(self, completion, _key, row):
        term = caseless(completion.get_entry().get_text().rsplit(',', 1)[-1].strip())
        return term in self.tag_options[row][1]

    def _select_tag_suggestion(self, _completion, model, row):
        prefix, separator, _term = self.tags.get_text().rpartition(',')
        self.tags.set_text(f'{prefix}{separator} {model[row][0]}' if separator else model[row][0])
        self.tags.set_position(-1)
        self._populate()
        return True

    def _cancel_search(self, *_args):
        if self.search_timeout:
            GLib.source_remove(self.search_timeout)
            self.search_timeout = 0

    def _queue_search(self, entry):
        if self.rebuilding:
            return
        self._cancel_search()
        if not entry.get_text():
            self._populate()
        else:
            self.search_timeout = GLib.timeout_add(SEARCH_DELAY_MS, self._run_search)

    def _run_search(self):
        self.search_timeout = 0
        self._populate()
        return GLib.SOURCE_REMOVE

    def _reveal_filter(self, widget, _event):
        cell = widget.get_parent()
        left = self.filter_row.child_get_property(cell, 'x')
        self.grid_scroll.clamp_page(left, left + cell.get_allocated_width())
        return False

    def _queue_filter_layout(self, *_args):
        if not self.filter_layout_idle:
            self.filter_layout_idle = GLib.idle_add(self._align_filters)

    def _cancel_filter_layout(self, *_args):
        if self.filter_layout_idle:
            GLib.source_remove(self.filter_layout_idle)
            self.filter_layout_idle = 0

    def _align_filters(self):
        self.filter_layout_idle = 0
        left = height = 0
        for column, cell in self.filter_cells:
            width = column.get_width() or column.get_fixed_width()
            if self.filter_row.child_get_property(cell, 'x') != left:
                self.filter_row.move(cell, left, 0)
            cell.set_size_request(width, -1)
            height = max(height, cell.get_preferred_height()[1])
            left += width
        if self.filter_row.get_size() != (left, height):
            self.filter_row.set_size(left, height)
            self.filter_row.set_size_request(-1, height)
        self._sync_filter_scroll()
        return GLib.SOURCE_REMOVE

    def _sync_filter_scroll(self, *_args):
        self.filter_row.get_hadjustment().set_value(self.grid_scroll.get_value())

    def _clear_filters(self, _button):
        self._normal_filters = None
        self._apply_filters({})

    def _choices(self, combo, title, values):
        old = combo.get_active_id()
        combo.remove_all()
        combo.append('', f'All {title}')
        for value in sorted(values, key=str.casefold):
            combo.append(value, value)
        if old:
            if old not in values:
                combo.append(old, old)
            combo.set_active_id(old)
        else:
            combo.set_active(0)

    def _index_changed(self, _index):
        projects = set()
        tags = set()
        statuses = set()
        roots = tuple(self._root_paths())
        if roots != self.search_roots:
            self.search_pages.clear()
            self.search_roots = roots
        pages = {}
        for name, record in sorted(self.index.visible_pages(), key=lambda item: item[0].casefold()):
            filename, _stamp, tasks = record
            if tasks:
                cached = self.search_pages.get(name)
                if cached is None or cached[0] is not record:
                    project, labels = project_and_tags(filename, roots)
                    rows = []
                    for task, key in zip(tasks, self._star_keys(tasks)):
                        row_tags = tuple(dict.fromkeys((*labels, *task.section_tags)))
                        rows.append(SearchRow(task, caseless(' '.join((task.title, *task.comments))),
                                              tuple(map(caseless, row_tags)), ', '.join(row_tags), self._date(task), key))
                    cached = (record, project, labels, caseless(f'{name} {filename}'), rows)
                pages[name] = cached
                _, project, labels, _, _ = cached
                if project:
                    projects.add(project)
                tags.update(labels)
                tags.update(tag for task in tasks for tag in task.section_tags)
                statuses.update(task.status for task in tasks)
        self.search_pages = pages
        self.rebuilding = True
        try:
            self._choices(self.projects, 'projects', projects)
            self.tag_options.clear()
            for tag in sorted(tags, key=lambda tag: (tag.casefold(), tag)):
                self.tag_options.append([tag, caseless(tag)])
            self._choices(self.statuses, 'statuses', statuses)
        finally:
            self.rebuilding = False
        self._populate()

    def _refresh(self, _button):
        notebook = self.index.notebook
        notebook.index.check_async(notebook, [Path(root) for root in self.index.roots or [':']], recursive=True)
        self.index.refresh()
        self._populate()

    def _populate(self, *_args):
        if self.rebuilding:
            return
        self._cancel_search()
        _, selected = self.tree.get_selection().get_selected()
        restore = (self.model[selected][SOURCE], self.model[selected][ORDINAL]) if selected else None
        restore_iter = None
        self.model.clear()
        query = caseless(self.search.get_text()).split()
        date_query = self.updated.get_text().strip()
        project = self.projects.get_active_id()
        tag_queries = [term.strip() for term in caseless(self.tags.get_text()).split(',') if term.strip()]
        status = self.statuses.get_active_id()
        priorities = self._priorities()
        stars = self.index.ui.get('stars', {})
        found = total = 0
        for name, (_record, group, _labels, page_text, rows) in self.search_pages.items():
            total += len(rows)
            if project and group != project:
                continue
            visible = set()
            eligible = set()
            starred = set(stars.get(name, ()))
            page_terms = tuple(word for word in query if word not in page_text)
            for ordinal, row in enumerate(rows):
                if ((not status or row.task.status == status)
                        and (not priorities or row.task.priority in priorities)
                        and all(any(term in tag for tag in row.tags) for term in tag_queries)
                        and all(word in row.text for word in page_terms)
                        and (not date_query or date_query in row.date)):
                    eligible.add(ordinal)
                    if self.starred_only and row.star_key not in starred:
                        continue
                    found += 1
                    while ordinal is not None and ordinal not in visible:
                        visible.add(ordinal)
                        ordinal = rows[ordinal].task.parent

            parents = {}
            for ordinal in sorted(visible):
                row = rows[ordinal]
                task = row.task
                handle = self.model.append(parents.get(task.parent), [
                    task.title, task.status, group, row.displayed_tags, row.date,
                    ' • '.join(note.strip() for note in task.comments), name, ordinal, task.updated or 0,
                    '\n'.join(task.comments), '★' if row.star_key in starred else '☆', row.star_key, ordinal in eligible,
                    task.priority,
                ])
                parents[ordinal] = handle
                if restore == (name, ordinal):
                    restore_iter = handle
        self.tree.expand_all()
        if restore_iter is not None:
            self.tree.get_selection().select_iter(restore_iter)
        self.found, self.total = found, total
        self._update_summary()

    def _update_summary(self):
        if self.index.idle is not None:
            message = 'Indexing saved pages…'
        elif not self.total:
            message = ('No checkbox tasks found under the configured roots.' if self.index.roots
                       else 'No checkbox tasks found in this notebook.')
        elif not self.found:
            message = 'No starred tasks match these filters.' if self.starred_only else 'No tasks match these filters.'
        else:
            message = f'{self.found} of {self.total} tasks'
        if self.index.warning:
            message += ' · Task Table data could not be saved.'
        if self.index.unreadable:
            message += f' · Could not read {len(self.index.unreadable)} files or folders.'
        self.summary.set_tooltip_text('\n'.join(sorted(self.index.unreadable)) or None)
        self.summary.set_text(message)

    @staticmethod
    def _date(task):
        return datetime.fromtimestamp(task.updated).strftime('%Y-%m-%d %H:%M') if task.updated else ''

    def _selection_changed(self, selection):
        model, item = selection.get_selected()
        self.detail.get_buffer().set_text(model[item][FULL_COMMENTS] if item else '')

    def _activate(self, _tree, path, _column):
        row = self.model[path]
        title = row[TITLE] + (f' ({row[PRIORITY]})' if row[PRIORITY] else '')
        self.open_task(row[SOURCE], row[ORDINAL], title)

    @staticmethod
    def _star_keys(tasks):
        titles = Counter(task.title for task in tasks)
        occurrences = Counter()
        keys = []
        for task in tasks:
            if titles[task.title] == 1:
                keys.append(json.dumps([task.title], ensure_ascii=False))
            else:
                occurrence = occurrences[task.fingerprint]
                occurrences[task.fingerprint] += 1
                keys.append(json.dumps([task.title, task.fingerprint, occurrence], ensure_ascii=False))
        return keys

    def _toggle_star(self, item):
        row = self.model[item]
        item = row.iter
        active = row[STAR] != '★'
        self.index.set_star(row[SOURCE], row[STAR_KEY], active)
        row[STAR] = '★' if active else '☆'
        if self.starred_only:
            if self.model[item][ELIGIBLE]:
                self.found += 1 if active else -1
            while item is not None and not self.model.iter_has_child(item):
                current = self.model[item]
                if current[ELIGIBLE] and current[STAR] == '★':
                    break
                parent = self.model.iter_parent(item)
                self.model.remove(item)
                item = parent
        self._update_summary()

    def _update_colors(self, tree):
        ink = tree.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        light_text = .2126 * ink.red + .7152 * ink.green + .0722 * ink.blue > .55
        self.value_colors = DARK_COLORS if light_text else LIGHT_COLORS

    @staticmethod
    def _compare_priority(model, first, second, _data):
        a, b = model[first][PRIORITY], model[second][PRIORITY]
        if a and b:
            return (a > b) - (a < b)
        # GTK reverses the result on descending sorts. Keep blanks last either way.
        direction = -1 if model.get_sort_column_id()[1] == Gtk.SortType.DESCENDING else 1
        return direction * (bool(b) - bool(a))

    def _style_priority(self, _column, renderer, model, item, _data):
        # Unlike Pango markup, renderer foreground yields to GTK's selected-row color.
        color = self.value_colors.get(model[item][PRIORITY])
        if color:
            renderer.set_property('foreground', color)
        else:
            renderer.set_property('foreground-set', False)

    def _edit_priority(self, name, record, ordinal, value):
        if record[2][ordinal].priority == value:
            return
        try:
            self.index.set_priority(name, record, ordinal, value)
        except Exception as error:
            dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.ERROR,
                                       buttons=Gtk.ButtonsType.CLOSE, text='Could not change priority')
            dialog.format_secondary_text(str(error))
            dialog.run()
            dialog.destroy()

    def _priority_target(self, item):
        row = self.model[item]
        name = row[SOURCE]
        return name, self.search_pages[name][0], row[ORDINAL]

    def _cell_clicked(self, tree, event):
        if event.button != 1 or event.window != tree.get_bin_window():
            return False
        hit = tree.get_path_at_pos(int(event.x), int(event.y))
        if hit is None or hit[1] not in (self.star_column, self.priority_column):
            return False
        if event.type == Gdk.EventType.BUTTON_PRESS:
            tree.set_cursor(hit[0], hit[1], False)
            tree.grab_focus()
            if hit[1] == self.star_column:
                self._toggle_star(hit[0])
            else:
                target = self._priority_target(hit[0])
                menu = Gtk.Menu()
                for value in PRIORITIES:
                    item = Gtk.MenuItem(label=value or 'No priority')
                    item.connect('activate', lambda _item, value=value: self._edit_priority(*target, value))
                    menu.append(item)
                menu.show_all()
                menu.popup_at_pointer(event)
        return True

    def _key_pressed(self, tree, event):
        _model, item = tree.get_selection().get_selected()
        if item is None or event.state & Gtk.accelerator_get_default_mod_mask():
            return False
        key = Gdk.keyval_name(event.keyval)
        if key in ('a', 'b', 'c', '0'):
            self._edit_priority(*self._priority_target(item), '' if key == '0' else key.upper())
            return True
        if event.keyval == Gdk.KEY_space:
            self._toggle_star(item)
            return True
        return False
