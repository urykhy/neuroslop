"""Native GTK bookmark buttons, context actions, and local drag-and-drop."""

from gi.repository import Gdk, Gtk, Pango


TARGETS = [Gtk.TargetEntry.new('application/x-zim-reorderable-bookmark', Gtk.TargetFlags.SAME_APP, 0)]


class BookmarksBar(Gtk.Box):
    def __init__(self, extension):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, margin_start=6,
                         margin_end=6, margin_top=3, margin_bottom=3)
        self.extension = extension
        self.buttons = {}
        self.current = None
        self.drop_target = None

        self.add_button = Gtk.Button.new_from_icon_name('list-add-symbolic', Gtk.IconSize.BUTTON)
        self.add_button.set_relief(Gtk.ReliefStyle.NONE)
        self.add_button.set_tooltip_text('Bookmark Current Page')
        self.add_button.get_accessible().set_name('Bookmark Current Page')
        self.add_button.connect('clicked', lambda _button: self.extension.add_current())
        self.pack_start(self.add_button, False, False, 0)

        self.empty = Gtk.Label(label='No bookmarks yet', xalign=0, no_show_all=True, margin_start=6)
        self.empty.get_style_context().add_class('dim-label')
        self.pack_start(self.empty, False, False, 0)

        self.strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.strip.get_style_context().add_class('linked')
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                         vscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.add(self.strip)
        viewport = self.scroll.get_child()
        viewport.set_shadow_type(Gtk.ShadowType.NONE)
        viewport.set_focus_hadjustment(self.scroll.get_hadjustment())
        self.pack_start(self.scroll, True, True, 0)

        options = Gtk.MenuButton()
        options.set_image(Gtk.Image.new_from_icon_name('open-menu-symbolic', Gtk.IconSize.MENU))
        options.set_tooltip_text('Bookmark options')
        options.get_accessible().set_name('Bookmark options')
        menu = Gtk.Menu()
        self._menu_item(menu, 'Import from BookmarksBar…', self.extension.import_existing)
        menu.show_all()
        options.set_popup(menu)
        self.pack_end(options, False, False, 0)

        self.button_css = Gtk.CssProvider()
        self.button_css.load_from_data(b'button { padding-left: 6px; padding-right: 6px; }'
                                       b'.bookmark-drop-left { box-shadow: inset 3px 0 @theme_selected_bg_color; }'
                                       b'.bookmark-drop-right { box-shadow: inset -3px 0 @theme_selected_bg_color; }')

    def update_bookmarks(self, bookmarks):
        desired = {item.path for item in bookmarks}
        for path in self.buttons.keys() - desired:
            self.buttons.pop(path).destroy()

        self.empty.set_visible(not bookmarks)
        for index, item in enumerate(bookmarks):
            button = self.buttons.get(item.path)
            if button is None:
                button = self._button(item.path)
                self.buttons[item.path] = button
                self.strip.add(button)
            button.get_child().set_text(item.title)
            button.get_accessible().set_name(item.title)
            button.set_tooltip_text(item.path)
            self.strip.reorder_child(button, index)
            button.show_all()
        self.set_current(self.current)

    def _button(self, path):
        button = Gtk.ToggleButton()
        button.bookmark_path = path
        button.add(Gtk.Label(ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=24))
        button.get_style_context().add_provider(self.button_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        button.open_handler = button.connect('clicked', self._open_bookmark)
        button.connect('button-press-event', self._pointer_menu)
        button.connect('popup-menu', self._keyboard_menu)
        button.connect('key-press-event', self._key)
        button.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, TARGETS, Gdk.DragAction.MOVE)
        button.drag_dest_set(Gtk.DestDefaults.MOTION, TARGETS, Gdk.DragAction.MOVE)
        button.connect('drag-motion', self._drag_motion)
        button.connect('drag-leave', self._drag_leave)
        button.connect('drag-drop', self._drag_drop)
        return button

    def set_current(self, path):
        self.current = path
        for name, button in self.buttons.items():
            # GTK can emit clicked when changing a toggle programmatically.
            with button.handler_block(button.open_handler):
                button.set_active(name == path)

    def _open_bookmark(self, button):
        self.extension.open(button.bookmark_path)
        self.set_current(self.current)

    def focus_bookmark(self, path):
        button = self.buttons.get(path)
        if button is not None:
            button.grab_focus()

    def _key(self, button, event):
        modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
        if modifiers == Gdk.ModifierType.CONTROL_MASK and event.keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            offset = -1 if event.keyval == Gdk.KEY_Left else 1
            if button.get_direction() == Gtk.TextDirection.RTL:
                offset = -offset
            self.extension.step(button.bookmark_path, offset)
            return True
        return False

    @staticmethod
    def _menu_item(menu, label, action, enabled=True):
        item = Gtk.MenuItem.new_with_label(label)
        item.connect('activate', lambda _item: action())
        item.set_sensitive(enabled)
        menu.append(item)

    def _pointer_menu(self, button, event):
        if event.triggers_context_menu():
            button.grab_focus()
            return self._popup(button, event)
        return False

    def _keyboard_menu(self, button):
        return self._popup(button, None)

    def _popup(self, button, event):
        path = button.bookmark_path
        order = [item.path for item in self.extension.bookmarks]
        if path not in order:
            return False
        index = order.index(path)
        menu = Gtk.Menu()
        self._menu_item(menu, 'Open', lambda: self.extension.open(path))
        self._menu_item(menu, 'Rename…', lambda: self._rename(path))
        self._menu_item(menu, 'Move Earlier', lambda: self.extension.step(path, -1), index > 0)
        self._menu_item(menu, 'Move Later', lambda: self.extension.step(path, 1), index + 1 < len(order))
        self._menu_item(menu, 'Remove', lambda: self._remove(path, index))
        menu.connect('selection-done', lambda item: item.destroy())
        menu.show_all()
        if event is not None:
            menu.popup_at_pointer(event)
        else:
            menu.popup_at_widget(button, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)
        return True

    def _remove(self, path, index):
        self.extension.remove(path)
        remaining = self.extension.bookmarks
        if remaining:
            self.focus_bookmark(remaining[min(index, len(remaining) - 1)].path)
        else:
            self.add_button.grab_focus()

    def _rename(self, path):
        bookmark = next((item for item in self.extension.bookmarks if item.path == path), None)
        if bookmark is None:
            return
        dialog = Gtk.Dialog(title='Rename Bookmark', transient_for=self.extension.window, modal=True)
        dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
        dialog.add_button('Save', Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        entry = Gtk.Entry(text=bookmark.label, placeholder_text=path.rsplit(':', 1)[-1],
                          activates_default=True, width_chars=32, margin=12)
        entry.get_accessible().set_name('Bookmark label')
        entry.set_tooltip_text('Leave blank to use the page name.')
        dialog.get_content_area().add(entry)
        dialog.show_all()
        entry.grab_focus()
        try:
            if dialog.run() == Gtk.ResponseType.OK:
                self.extension.rename(path, entry.get_text())
        finally:
            dialog.destroy()
        self.focus_bookmark(path)

    def _drag_source(self, button, context):
        source = Gtk.drag_get_source_widget(context)
        if source is not None and source is not button and source.get_parent() == self.strip:
            return source.bookmark_path
        return None

    def _drop_side(self, button, x):
        right = x >= button.get_allocated_width() / 2
        after = not right if button.get_direction() == Gtk.TextDirection.RTL else right
        return after, 'bookmark-drop-right' if right else 'bookmark-drop-left'

    def _clear_drop_marker(self):
        if self.drop_target is not None:
            button, side = self.drop_target
            button.get_style_context().remove_class(side)
            self.drop_target = None

    def _drag_motion(self, button, context, x, _y, time):
        self._clear_drop_marker()
        if self._drag_source(button, context) is None:
            Gdk.drag_status(context, Gdk.DragAction(0), time)
        else:
            _after, side = self._drop_side(button, x)
            button.get_style_context().add_class(side)
            self.drop_target = (button, side)
            Gdk.drag_status(context, Gdk.DragAction.MOVE, time)
        return True

    def _drag_leave(self, button, _context, _time):
        if self.drop_target is not None and self.drop_target[0] is button:
            self._clear_drop_marker()

    def _drag_drop(self, button, context, x, _y, time):
        self._clear_drop_marker()
        source = self._drag_source(button, context)
        after, _side = self._drop_side(button, x)
        success = source is not None and self.extension.drop(source, button.bookmark_path, after)
        Gtk.drag_finish(context, success, False, time)
        return True
