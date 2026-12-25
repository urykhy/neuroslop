"""Task Table, a sortable view over saved Zim checkboxes."""

import gi

gi.require_version('Gtk', '3.0')

from gi.repository import Gdk, GLib, Gtk
from zim.actions import ActionClassMethod, ActionMethod
from zim.gui.mainwindow import MainWindowExtension
from zim.notebook import Path
from zim.plugins import PluginClass, find_extension

from . import index
from .model import STATUSES
from .table import STARRED_SEARCH, TaskTable


class TaskTableActionMethod(ActionMethod):
    """Use Zim's action placement, with a dropdown in both toolbar styles."""

    def create_icon_button(self, fallback_icon=None):
        button = Gtk.MenuButton(image=Gtk.Image.new_from_icon_name(self.icon, Gtk.IconSize.BUTTON),
                                tooltip_text='Task Table and Saved Searches')
        button.get_accessible().set_name('Task Table and Saved Searches')
        button.set_popup(self._instance.saved_search_menu())
        button.set_sensitive(self.get_sensitive())
        self._proxies.add(button)
        button.connect('destroy', self._on_destroy_proxy)
        return button

    def create_tool_button(self, fallback_icon=None, connect_button=True):
        tool = Gtk.ToolItem()
        tool.add(self.create_icon_button(fallback_icon))

        def overflow(item):
            proxy = Gtk.MenuItem(label='Task Table')
            proxy.set_submenu(self._instance.saved_search_menu())
            item.set_proxy_menu_item('task-table', proxy)
            return True

        tool.connect('create-menu-proxy', overflow)
        return tool


class TaskTableAction(ActionClassMethod):
    _bound_class = TaskTableActionMethod


class TaskTablePlugin(PluginClass):
    plugin_info = {
        'name': 'Task Table',
        'description': 'Find, filter and prioritize notebook checkboxes in a table with comments and update dates.',
        'author': 'Zim plugin contributors',
    }
    plugin_notebook_properties = (
        ('project_roots', 'string', 'Project roots', ''),
    )

    @classmethod
    def form_fields(cls, definitions):
        fields = super().form_fields(definitions)
        if definitions == cls.plugin_notebook_properties:
            fields.append(
                '<small>Enter page names separated by commas.\n'
                'Only those pages and their subpages are indexed.\n'
                'Each direct child is a project; deeper pages add tags.\n'
                'Leave blank to index the entire notebook.</small>'
            )
        return fields


class TaskIndex(index.TaskIndex):
    """Expose the notebook extension for Zim's plugin discovery."""


class TaskTableExtension(MainWindowExtension):
    def __init__(self, plugin, window):
        super().__init__(plugin, window)
        self.table = None
        self.highlight = None
        self.highlight_timer = 0

    def _show_task_table(self, filters=None):
        if self.table is None:
            notebook_index = find_extension(self.window.notebook, TaskIndex)
            self.table = TaskTable(self.window, notebook_index, self._open_task)
            self.table.connect('destroy', self._table_destroyed)
            self.table.show_all()
        if filters is not None:
            self.table.open_saved_search(filters)
        else:
            self.table.open_normal_view()
        self.table.present()

    show_task_table = TaskTableAction('show_task_table', _show_task_table, 'Task Table',
                                      icon='task-list-symbolic', menuhints='view:headerbar')

    def saved_search_menu(self):
        menu = Gtk.Menu()

        def populate(_menu):
            for item in menu.get_children():
                item.destroy()

            def append(label, filters):
                item = Gtk.MenuItem(label=label)
                item.connect('activate', lambda _item: self._show_task_table(filters))
                menu.append(item)
                item.show()

            append('Open Task Table', None)
            separator = Gtk.SeparatorMenuItem()
            menu.append(separator)
            separator.show()
            append('★ ' + STARRED_SEARCH, {'starred': True})
            task_index = find_extension(self.window.notebook, TaskIndex)
            searches = task_index.ui.get('searches', {}) if task_index else {}
            for name in sorted(searches, key=str.casefold):
                append(name, searches[name])

        menu.connect('show', populate)
        return menu

    def _table_destroyed(self, _table):
        self.table = None

    def teardown(self):
        self._clear_highlight()
        if self.table is not None:
            self.table.destroy()

    def _clear_highlight(self):
        if self.highlight_timer:
            GLib.source_remove(self.highlight_timer)
            self.highlight_timer = 0
        if self.highlight is not None:
            buffer, tag = self.highlight
            buffer.get_tag_table().remove(tag)
            self.highlight = None

    def _highlight_line(self, pageview, buffer, start):
        self._clear_highlight()
        pageview.set_cursor_pos(start.get_offset())
        pageview.textview.grab_focus()
        end = start.copy()
        end.forward_line()
        tag = buffer.create_tag(None, paragraph_background_rgba=Gdk.RGBA(0.94, 0.67, 0.13, 0.45))
        buffer.apply_tag(tag, start, end)
        self.highlight = (buffer, tag)

        def finish():
            self.highlight_timer = 0
            self._clear_highlight()
            return GLib.SOURCE_REMOVE

        self.highlight_timer = GLib.timeout_add(1000, finish)

    def _open_task(self, name, ordinal, title):
        if self.window.open_page(Path(name)) is False or self.window.page.name != name:
            return
        self.window.present()
        pageview = self.window.pageview
        buffer = pageview.textview.get_buffer()
        matches = []
        checkbox = 0
        for line in range(buffer.get_line_count()):
            if buffer.get_bullet(line) not in STATUSES:
                continue
            start = buffer.get_iter_at_line(line)
            end = start.copy()
            if not end.ends_line():
                end.forward_to_line_end()
            if buffer.get_text(start, end, False).strip() == title:
                if checkbox == ordinal:
                    self._highlight_line(pageview, buffer, start)
                    return
                matches.append(start.get_offset())
            checkbox += 1
        if len(matches) == 1:
            self._highlight_line(pageview, buffer, buffer.get_iter_at_offset(matches[0]))
        elif title:
            pageview.show_find(title)
