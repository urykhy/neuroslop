import os
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from itertools import groupby
from math import ceil, pi
from concurrent.futures import CancelledError, ThreadPoolExecutor
from threading import Event
from pathlib import Path
import subprocess
import sys

import cairo
import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango, PangoCairo

import images
import background
import geography
from indexing import Indexer
import crop
import panels
from playback import GifPlayer
from sphere import SphereView


CSS = b'''
#viewer .palette {background: @theme_base_color; border: 1px solid alpha(@theme_fg_color,.13);
  border-radius: 12px; padding: 5px; box-shadow: 0 2px 5px alpha(black,.08);}
#viewer .palette button {color: @theme_text_color; border: none; background: none;
  box-shadow: none; border-radius: 7px; padding: 4px 7px; min-height: 24px; min-width: 20px;}
#viewer .palette button:disabled {color: alpha(@theme_text_color,.32);}
#viewer .palette button:hover {background: alpha(@theme_fg_color,.09);}
#viewer .palette button.active {background: #e5e1ff; color: #473bb0;}
#viewer .palette button:checked {background: #e5e1ff; color: #473bb0;}
#viewer .sidebar-tabs button {min-width: 36px; min-height: 36px; padding: 0; border: 0;
  border-radius: 9px; background: none; box-shadow: none; color: @theme_fg_color;}
#viewer .sidebar-tabs button:hover {background: alpha(@theme_fg_color,.08);}
#viewer .sidebar-tabs button:checked {background: #e5e1ff; color: #473bb0;}
#viewer treeview:selected {background: #e5e1ff; color: #473bb0;}
#viewer .cache-usage {padding: 1px 6px; min-height: 18px; border-radius: 6px;}
'''


def paint(cr, pixbuf, x, y, width, height, *, cover=False, quality=cairo.FILTER_BEST):
    scale = (max if cover else min)(width / pixbuf.get_width(), height / pixbuf.get_height())
    cr.save()
    if cover:
        cr.rectangle(x, y, width, height)
        cr.clip()
    cr.translate(x + (width - pixbuf.get_width() * scale) / 2,
                 y + (height - pixbuf.get_height() * scale) / 2)
    cr.scale(scale, scale)
    Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
    cr.get_source().set_extend(cairo.EXTEND_PAD)
    if cover:
        cr.get_source().set_filter(quality)
    cr.rectangle(0, 0, pixbuf.get_width(), pixbuf.get_height())
    cr.fill()
    cr.restore()


def thumbnail_priority():
    # On Linux, pid 0 targets only the calling thread. Never raise an
    # inherited lower priority or change the process on other platforms.
    if sys.platform == 'linux':
        try:
            if os.getpriority(os.PRIO_PROCESS, 0) < 5:
                os.setpriority(os.PRIO_PROCESS, 0, 5)
        except OSError:
            pass  # Scheduling is optional; the worker must still start.


def prepare_image(key, photo, size):
    """Worker-only rendering. Publish the surface after all writes finish."""
    if photo is None:
        result = images.decode(*key)
        if result is None:
            return False, None
        w, h, data = result
        photo = GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, True, 8, w, h, w * 4)
    tile = None
    if size:
        width, height, scale = size
        tile = cairo.ImageSurface(cairo.FORMAT_ARGB32, width * scale, height * scale)
        tile.set_device_scale(scale, scale)
        paint(cairo.Context(tile), photo, 0, 0, width, height, cover=True)
        tile.flush()
    return photo, tile


def grid_photo(cr, thumb, x, y, width, height, selected, color, tile=None):
    # Round shared edges, not individual widths, so every gutter is two pixels.
    left, top = round(x) + 1, round(y) + 1
    w, h = round(x + width) - left - 1, round(y + height) - top - 1
    if w <= 0 or h <= 0:
        return
    cr.save()
    cr.set_source_rgba(color.red, color.green, color.blue, .07)
    cr.rectangle(left, top, w, h)
    cr.fill()
    if tile is not None:
        cr.set_source_surface(tile, left, top)
        cr.rectangle(left, top, w, h)
        cr.fill()
    elif thumb:
        # Temporary preview while a resized tile is being prepared.
        paint(cr, thumb, left, top, w, h, cover=True, quality=cairo.FILTER_BILINEAR)
    if selected:
        for inset, stroke, rgb in [(2, 4, (1, 1, 1)), (1.5, 3, (.39, .33, .85))]:
            cr.set_source_rgb(*rgb)
            cr.set_line_width(stroke)
            cr.rectangle(left + inset, top + inset, w - 2 * inset, h - 2 * inset)
            cr.stroke()
    cr.restore()


def selection(cr, x, y, width, height):
    cr.new_sub_path()
    cr.arc(x + width - 14, y + 14, 10, -pi / 2, 0)
    cr.arc(x + width - 14, y + height - 14, 10, 0, pi / 2)
    cr.arc(x + 14, y + height - 14, 10, pi / 2, pi)
    cr.arc(x + 14, y + 14, 10, pi, 1.5 * pi)
    cr.close_path()
    cr.set_source_rgb(.9, .88, 1)
    cr.fill_preserve()
    cr.set_source_rgb(.39, .33, .8)
    cr.set_line_width(2)
    cr.stroke()
    cr.set_source_rgb(.28, .23, .69)


def bookmark_flag(cr, x, y):
    cr.save()
    cr.translate(x, y)
    cr.move_to(0, 0)
    for point in ((13, 0), (13, 18), (6.5, 14), (0, 18)):
        cr.line_to(*point)
    cr.close_path()
    cr.set_source_rgb(.39, .33, .8)
    cr.fill_preserve()
    cr.set_source_rgb(1, 1, 1)
    cr.set_line_width(1.5)
    cr.stroke()
    cr.restore()


def folder_tile(cr, preview, x, y, cell):
    cr.save()
    scale = min(1., (cell - 18) / 168)
    cr.translate(x + (cell - 168 * scale) / 2, y + 124 - 114 * scale)
    cr.scale(scale, scale)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_line_width(6)
    cr.move_to(4, 4)
    for point in ((55, 4), (65, 14), (164, 14), (164, 110), (4, 110)):
        cr.line_to(*point)
    cr.close_path()
    cr.set_source_rgb(.55, .50, .85)
    cr.fill_preserve()
    cr.stroke()
    cr.rectangle(4, 14, 160, 96)
    cr.set_source_rgb(.80, .77, .97)
    cr.fill_preserve()
    cr.stroke()
    if preview:
        paint(cr, preview, 4, 14, 160, 96)
    cr.restore()


class SearchGrid:
    """Row offsets shared by painting, hit testing and keyboard navigation."""

    header = 32

    def __init__(self, items, cols, row_height):
        self.items = items
        self.cols = cols
        self.count = len(items)
        self.starts = []
        self.tops = []
        self.headings = {}
        self.height = 0
        start = 0
        for folder, matches in groupby(items, key=lambda item: item[0].parent):
            count = sum(1 for _ in matches)
            self.headings[len(self.starts)] = (folder, count)
            self.height += self.header
            for i in range(start, start + count, cols):
                self.starts.append(i)
                self.tops.append(self.height)
                self.height += row_height
            start += count
        self.starts.append(start)

    def row_for(self, index):
        return bisect_right(self.starts, index) - 1

    def hit(self, y, col):
        row = bisect_right(self.tops, y) - 1
        if row < 0 or y >= self.height:
            return None
        if row + 1 in self.headings and y >= self.tops[row + 1] - self.header:
            return None
        index = self.starts[row] + col
        return index if index < self.starts[row + 1] else None

    def vertical(self, index, step):
        row = self.row_for(index)
        target = row + step
        if not 0 <= target < len(self.tops):
            return index
        col = index - self.starts[row]
        return min(self.starts[target] + col, self.starts[target + 1] - 1)


def preload_indices(first, last, direction, cols, count, grid):
    """Photo rows outside [first, last), nearest first, favoring travel."""
    for step in (direction, -direction, 2 * direction, 3 * direction):
        row = first + step if step < 0 else last + step - 1
        if row < 0:
            continue  # Folder rows aren't speculative photo reads.
        if grid:
            if row < len(grid.tops):
                yield from range(grid.starts[row], grid.starts[row + 1])
        else:
            yield from range(row * cols, min((row + 1) * cols, count))


def tile_bytes(tile):
    return tile.get_stride() * tile.get_height() if tile is not None else 0


class RecentImages:
    """Byte-limited LRU for decoded images outside the active viewport."""

    def __init__(self, budget):
        self.budget = budget
        self.size = 0
        self.entries = OrderedDict()

    def put(self, key, photo, tile=None):
        self.take(key)
        if not photo or photo.get_byte_length() > self.budget:
            return
        if photo.get_byte_length() + tile_bytes(tile) > self.budget:
            tile = None
        self.entries[key] = photo, tile
        self.size += photo.get_byte_length() + tile_bytes(tile)
        while self.size > self.budget:
            _, (oldest, surface) = self.entries.popitem(last=False)
            self.size -= oldest.get_byte_length() + tile_bytes(surface)

    def take(self, key):
        photo, tile = self.entries.pop(key, (None, None))
        if photo:
            self.size -= photo.get_byte_length() + tile_bytes(tile)
        return photo

    def peek(self, key):
        return self.entries.get(key, (None, None))[0]

    def peek_tile(self, key):
        return self.entries.get(key, (None, None))[1]


class Viewer(Gtk.Window):
    GRID_WORKERS = 4

    def __init__(self, path):
        super().__init__(title='Image Viewer')
        self.set_name('viewer')
        screen = self.get_display().get_primary_monitor() or self.get_display().get_monitor(0)
        area = screen.get_workarea()
        self.set_default_size(min(1100, int(area.width * .9)), min(760, int(area.height * .9)))
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(), css, 600)
        self.pool = ThreadPoolExecutor(max_workers=3)
        self.thumbnail_pool = ThreadPoolExecutor(max_workers=self.GRID_WORKERS,
                                                 initializer=thumbnail_priority)
        self.closed = self.busy = self.view = False
        self.folder = None
        self.browse_root = None
        self.folder_root = None
        self.bookmark_root = None
        self.query = None
        self.place = None
        self.search_root = self.search_items = None
        self.search_timer = None
        self.search_again = False
        self.search_grid = None
        self.grid_pos = None
        self.grid_direction = 1
        self.status_timer = None
        self.copy_request = None
        self.sphere = self.tagged_sphere = self.flat_sphere = None
        self.folders = []
        self.folder_index = None
        self.items = []
        self.index = 0
        self.selected = set()
        self.anchor = 0
        prefs = images.preferences()
        self.sort = prefs['sort']
        self.descending = prefs['descending']
        self.wheel = prefs['wheel']
        self.editor_path = prefs['editor']
        self.auto_sphere = prefs['auto_sphere']
        self.locations = prefs['locations']
        self.index_locations = prefs['index_locations']
        self.backdrop = background.Background()
        self.background = prefs['background']
        self.preview_background = None
        self.scan_cancel = None
        self.shutdown = Event()
        self.sphere_filter = False
        self.full = self.reveal = False
        self.reset_zoom()
        self.bookmark_names, self.indexed = images.load_bookmarks()
        self.saved = list(self.bookmark_names)
        self.indexer = Indexer(self)
        self.loaded = {}
        self.cells = {}
        self.tile_sizes = {}
        self.tiles = {}
        self.photos = RecentImages(128 * 1024**2)
        self.thumbs = RecentImages(128 * 1024**2)
        self.direction = 1
        self.pending = set()
        self.wanted = []
        self.message = 'Opening…'
        self.connect('destroy', self.close_viewer)
        self.connect('key-press-event', self.key)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
        self.root = root
        self.add(root)
        bar = Gtk.Box(spacing=3)
        self.bar = bar
        bar.get_style_context().add_class('palette')
        root.pack_start(bar, False, False, 0)

        def button(icon, hint, callback):
            if icon == 'crop':
                widget = Gtk.Button()
                symbol = Gtk.DrawingArea(width_request=16, height_request=16, halign=Gtk.Align.CENTER,
                                         valign=Gtk.Align.CENTER)
                symbol.connect('draw', crop.icon)
                widget.add(symbol)
            else:
                widget = Gtk.Button.new_from_icon_name(icon + '-symbolic', Gtk.IconSize.BUTTON)
            widget.set_tooltip_text(hint)
            widget.get_accessible().set_name(hint)
            widget.connect('clicked', lambda b: callback())
            bar.pack_start(widget, False, False, 0)
            return widget

        button('document-open', 'Open folder (Ctrl+O)', self.choose)
        self.star = button('user-bookmarks', 'Bookmarks (Ctrl+B)', self.bookmark_menu)
        self.sort_button = button('view-sort-ascending', 'Sort images', self.sort_menu)
        self.find = button('edit-find', 'Search this folder and subfolders (Ctrl+F)', self.toggle_search)
        self.spheres = Gtk.ToggleButton(tooltip_text='Photo Spheres only')
        self.spheres.get_accessible().set_name('Photo Spheres only')
        globe = Gtk.DrawingArea(width_request=18, height_request=18, halign=Gtk.Align.CENTER,
                                valign=Gtk.Align.CENTER)
        globe.connect('draw', self.draw_filter_icon)
        self.spheres.add(globe)
        self.spheres.connect('toggled', self.toggle_filter)
        bar.pack_start(self.spheres, False, False, 0)
        self.title = Gtk.Label(xalign=0, margin_start=6, selectable=True, ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.title.connect('button-press-event', self.path_clicked)
        self.path_bar = Gtk.EventBox(visible_window=False)
        self.path_bar.add(self.title)
        self.path_bar.connect('button-press-event', self.path_clicked)
        bar.pack_start(self.path_bar, True, True, 0)
        self.copy_bar = button('edit-copy', 'Copy full path', lambda: self.copy_path(self.bar_path))
        self.search_entry = Gtk.SearchEntry(placeholder_text='Search folder and subfolders…', width_chars=8,
                                            margin_end=6)
        self.search_entry.connect('changed', self.search_changed)
        self.search_entry.connect('activate', lambda _: self.run_search())
        self.search_entry.connect('stop-search', lambda _: self.close_search())
        self.search_entry.set_tooltip_text('Search paths, dates or places · Rome May 2026 · gps:yes · Esc to close')
        bar.pack_start(self.search_entry, True, True, 0)
        self.count = Gtk.Label(margin_end=6)
        self.count.get_style_context().add_class('dim-label')
        bar.pack_start(self.count, False, False, 0)
        self.grid = button('view-grid', 'Brief view (Escape)', lambda: self.mode(False))
        self.single = button('image-x-generic', 'View image (Enter)', lambda: self.mode(True))
        self.player = GifPlayer(self.submit, self.playback_changed)
        self.play_button = button('media-playback-pause', 'Pause GIF (P)', self.player.toggle)
        self.expand = button('view-fullscreen', 'Fullscreen (F or F11)', self.fullscreen_view)
        self.rotate = button('object-rotate-right', 'Rotate (R)', lambda: panels.edit_image(self))
        self.crop = button('crop', 'Crop (C)', lambda: panels.edit_image(self, crop=True))
        self.edit = button('document-edit', 'Open in Image Editor (E)', self.editor)
        self.settings = button('preferences-system', 'Preferences (Ctrl+,)', lambda: panels.preferences(self))

        self.canvas = Gtk.DrawingArea(can_focus=True)
        self.canvas.get_accessible().set_name('Images')
        self.canvas.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.SCROLL_MASK |
                               Gdk.EventMask.SMOOTH_SCROLL_MASK | Gdk.EventMask.POINTER_MOTION_MASK |
                               Gdk.EventMask.BUTTON_RELEASE_MASK)
        self.canvas.connect('draw', self.draw)
        self.canvas.connect('button-press-event', self.click)
        self.canvas.connect('motion-notify-event', self.motion)
        self.canvas.connect('button-release-event', self.release)
        self.canvas.connect('scroll-event', self.scroll)
        self.canvas.connect('event', self.canvas_activity)
        self.canvas.connect('size-allocate', lambda *_: self.layout(False))
        self.side = panels.Sidebar(self)
        self.side_visible = True
        self.sidebar_tab = prefs['sidebar_tab']
        workspace = Gtk.Box(spacing=6)
        root.pack_start(workspace, True, True, 0)
        workspace.pack_start(self.side.rail, False, False, 0)
        self.pane = pane = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        workspace.pack_start(pane, True, True, 0)
        pane.pack1(self.side, False, True)
        # Leave room for the image if the previous session used a wider screen.
        self.sidebar_width = min(prefs['sidebar_width'], max(196, self.get_default_size()[0] - 200))
        pane.set_position(self.sidebar_width)
        row = Gtk.Box()
        pane.pack2(row, True, False)
        stage = Gtk.Overlay()
        stage.add(self.canvas)
        row.pack_start(stage, True, True, 0)
        self.film_offset = Gtk.Adjustment()
        self.film_offset.connect('value-changed', lambda *_: self.canvas.queue_draw())
        self.film_scroll = Gtk.Scrollbar(orientation=Gtk.Orientation.HORIZONTAL, adjustment=self.film_offset,
                                         valign=Gtk.Align.END)
        self.film_scroll.set_round_digits(0)
        self.film_scroll.get_accessible().set_name('Scroll filmstrip')
        self.film_context = None
        self.grid_return = None
        stage.add_overlay(self.film_scroll)
        self.offset = Gtk.Adjustment()
        self.offset.connect('value-changed', lambda *_: self.canvas.queue_draw())
        self.scrollbar = Gtk.Scrollbar(orientation=Gtk.Orientation.VERTICAL, adjustment=self.offset)
        row.pack_end(self.scrollbar, False, False, 0)
        self.status = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, margin_start=6)
        self.status.get_style_context().add_class('dim-label')
        self.status_bar = Gtk.Box(spacing=8)
        self.status_bar.pack_start(self.status, True, True, 0)
        self.sphere_status = Gtk.Label(no_show_all=True, tooltip_text='Show flat image (S)')
        self.sphere_status.get_style_context().add_class('dim-label')
        self.status_bar.pack_start(self.sphere_status, False, False, 0)
        self.cache_usage = panels.CacheUsage(self)
        self.status_bar.pack_end(self.cache_usage, False, False, 0)
        root.pack_end(self.status_bar, False, False, 0)
        self.show_all()
        self.side.tabs[self.sidebar_tab].set_active(True)
        self.film_scroll.hide()
        self.play_button.hide()
        self.search_entry.hide()
        self.canvas.grab_focus()
        self.open(path)
        self.indexer.sync()

    def canvas_activity(self, widget, event):
        if event.type in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.SCROLL) or (
                event.type == Gdk.EventType.MOTION_NOTIFY and event.state & Gdk.ModifierType.BUTTON1_MASK):
            self.indexer.activity()
        return False

    @property
    def current(self):
        return self.items[self.index][0] if self.items and self.folder_index is None else None

    def close_viewer(self, *_):
        self.closed = True
        self.indexer.close()
        # Save once rather than writing to disk throughout a drag.
        width = self.pane.get_position()
        tab = self.side.get_visible_child_name()
        if width != self.sidebar_width or tab != self.sidebar_tab:
            try:
                images.save_setting('preferences.json', dict(images.preferences(), sidebar_width=width, sidebar_tab=tab))
            except OSError as exc:
                print(f'Cannot save sidebar settings: {exc}', file=sys.stderr)
        self.shutdown.set()
        self.side.stop_counts()
        self.cancel_search_timer()
        self.player.stop()
        if self.status_timer:
            GLib.source_remove(self.status_timer)
        if self.scan_cancel:
            self.scan_cancel.set()
        self.thumbnail_pool.shutdown(wait=False, cancel_futures=True)
        self.pool.shutdown(wait=False, cancel_futures=True)
        if Gtk.main_level():
            Gtk.main_quit()

    def submit(self, job, done, *, interactive=True, thumbnail=False):
        if interactive:
            self.indexer.activity()

        def deliver(future):
            if not self.closed:
                done(future)
        pool = self.thumbnail_pool if thumbnail else self.pool
        pool.submit(job).add_done_callback(lambda future: GLib.idle_add(deliver, future))

    def error(self, text):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.ERROR,
                                   buttons=Gtk.ButtonsType.CLOSE, text=str(text))
        dialog.run()
        dialog.destroy()

    def path_clicked(self, widget, event):
        if event.button == 1 and event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
            self.show_search()
            return True
        return False

    def toggle_search(self):
        if self.search_entry.get_visible():
            self.close_search()
        else:
            self.show_search()

    def set_search_visible(self, visible):
        self.path_bar.set_visible(not visible)
        self.copy_bar.set_visible(not visible)
        self.search_entry.set_visible(visible)
        style = self.find.get_style_context()
        (style.add_class if visible else style.remove_class)('active')
        if not visible:
            self.cancel_search_timer()
            self.search_entry.set_text('')

    def show_search(self):
        if self.full:
            self.fullscreen_view()
        self.set_search_visible(True)
        self.search_entry.grab_focus()
        self.search_entry.select_region(0, -1)

    def cancel_search_timer(self):
        if self.search_timer:
            GLib.source_remove(self.search_timer)
            self.search_timer = None

    def search_changed(self, entry):
        if not entry.get_visible():
            return
        self.cancel_search_timer()
        self.search_again = False
        if self.scan_cancel:
            self.scan_cancel.set()

        def delayed():
            self.search_timer = None
            self.run_search()

        self.search_timer = GLib.timeout_add(220, delayed)

    def run_search(self):
        self.cancel_search_timer()
        if self.busy:
            self.search_again = True
            return
        text = self.search_entry.get_text().strip()
        query = text if len(text) >= 3 else None
        if self.folder and query != self.query:
            self.open(self.folder, query=query, live=True)

    def close_search(self):
        self.set_search_visible(False)
        if self.scan_cancel:
            self.scan_cancel.set()
            self.search_again = True
        else:
            self.canvas.grab_focus()
            self.run_search()

    def draw_filter_icon(self, widget, cr):
        Gdk.cairo_set_source_rgba(cr, widget.get_style_context().get_color(widget.get_state_flags()))
        if self.scan_cancel and self.spheres.is_sensitive():
            cr.rectangle(3, 3, 12, 12)
            cr.fill()
            return
        cr.set_line_width(1.5)
        cr.arc(9, 9, 7.5, 0, 2 * pi)
        cr.stroke()
        cr.save()
        cr.translate(9, 9)
        cr.scale(.45, 1)
        cr.arc(0, 0, 7.5, 0, 2 * pi)
        cr.restore()
        cr.move_to(1.5, 9)
        cr.line_to(16.5, 9)
        cr.stroke()

    def toggle_filter(self, button):
        if self.scan_cancel:
            self.scan_cancel.set()
            self.title.set_text('Stopping scan…')
            button.set_sensitive(False)
        elif not self.busy:
            self.refresh(recheck=False)

    def scan_controls(self, scanning, can_stop=False, live=False):
        # A disabled parent would also prevent clicks on the Stop button.
        if scanning:
            controls = [w for w in self.root.get_children() if w != self.bar]
            keep = (self.spheres, self.search_entry, self.find) if live else (self.spheres,)
            controls.extend(w for w in self.bar.get_children() if w not in keep)
            self.scan_disabled = [w for w in controls if w.get_sensitive()]
            for widget in self.scan_disabled:
                widget.set_sensitive(False)
        else:
            for widget in self.scan_disabled:
                widget.set_sensitive(True)
        self.spheres.set_sensitive(can_stop if scanning else bool(self.folder))
        hint = 'Stop Photo Sphere scan (Esc)' if can_stop else 'Photo Spheres only (including subfolders)'
        self.spheres.set_tooltip_text(hint)
        self.spheres.get_accessible().set_name(hint)
        self.spheres.queue_draw()

    def open_branch(self, path, **origin):
        text = self.search_entry.get_text().strip()
        query = text if len(text) >= 3 else None
        self.open(path, query=query, branch=True, **origin)

    def open(self, path, selected=None, view=None, recheck=False, new_root=False, query=None,
             bookmark_root=None, from_folders=False, live=False, branch=False, place=None):
        if self.busy:
            return
        if place is None and query and query == self.query:
            place = self.place
        # Grid navigation, refresh and search stay in the originating tree.
        # A path alone cannot identify it: both trees can contain the same folder.
        if bookmark_root is None and not (from_folders or new_root):
            bookmark_root = self.bookmark_root
        self.busy = True
        self.side.stop_counts()
        self.cancel_search_timer()
        cancel = self.scan_cancel = Event()
        sphere_filter = self.spheres.get_active()
        self.scan_controls(True, sphere_filter, live)
        children = []
        if self.search_entry.get_visible():
            self.count.set_text('Searching…')
        self.title.set_text('Scanning 360°…  Esc to stop' if sphere_filter else 'Scanning…  Esc to cancel')

        def read():
            nonlocal query
            # Keep the original match set: a directory's own name may have
            # matched, and selecting a sibling must not require another scan.
            if query and branch and path == bookmark_root and path.is_file():
                query = None
            if query:
                same = query == self.query and place == self.place and path.is_relative_to(self.search_root)
                root = self.search_root if same else path
                if branch and same and sphere_filter == self.sphere_filter:
                    matches = self.search_items
                    counts = self.side.filtered_counts
                else:
                    # A Places row shows a friendly name but filters by settlement ID,
                    # not a substring that might also occur in an unrelated file path.
                    terms = (place[1] or '') if place else query
                    matches = images.search(root, terms,
                                            self.sort, self.descending, cancel, sphere_filter,
                                            refresh=recheck, cached=(root == self.search_root or bool(place)) and not recheck,
                                            locations=self.locations, city_id=place[0] if place else None)
                    counts = images.match_counts(root, matches)
                items = matches if root == path else [it for it in matches if it[0].is_relative_to(path)]
                return path, items, selected, bool(view), root, matches, counts
            directory = path.is_dir()
            if not directory:
                path.stat()
                if path.suffix.lower() not in images.FORMATS:
                    raise ValueError(f'Unsupported image: {path}')
            folder = path if directory else path.parent
            items = images.scan(folder, sort=self.sort, descending=self.descending, cancelled=cancel,
                                subfolders=children, sphere_filter=sphere_filter, refresh=recheck or not sphere_filter)
            counts = images.match_counts(folder, items) if sphere_filter else None
            return folder, items, selected if directory else path, bool(view) or not directory, None, None, counts

        def ready(future):
            self.scan_cancel = None
            if future.exception() or cancel.is_set():
                self.spheres.set_active(self.sphere_filter)
                if cancel.is_set() or isinstance(future.exception(), CancelledError):
                    if not self.folder:
                        self.message = 'Scan cancelled. Choose a folder (Ctrl+O).'
                else:
                    self.message = 'Cannot open location. Choose another folder (Ctrl+O).'
                    self.error(future.exception())
            else:
                folder, items, target, show, self.search_root, self.search_items, counts = future.result()
                if recheck or new_root:
                    self.side.counts.clear()
                if not query and not sphere_filter and not children:
                    self.side.counts[folder] = len(items)
                self.side.show_counts(counts)
                self.bookmark_root = bookmark_root
                if bookmark_root is not None:
                    self.browse_root = bookmark_root if folder.is_relative_to(bookmark_root) else bookmark_root.parent
                else:
                    if new_root or not self.folder_root or not folder.is_relative_to(self.folder_root):
                        self.folder_root = folder
                    self.browse_root = self.folder_root
                same_results = folder == self.folder and sphere_filter == self.sphere_filter and query == self.query
                fallback = self.index if same_results else 0
                self.query = query
                self.place = place if query else None
                if not live:
                    self.set_search_visible(bool(query))
                self.sphere_filter = sphere_filter
                self.items, self.folder = items, folder
                self.grid_return = None
                self.grid_pos = None
                self.grid_direction = 1
                self.folders = [] if sphere_filter else [images.FolderPreview(p, self.shutdown) for p in children]
                self.folder_index = 0 if self.folders and not items else None
                if target is None:
                    self.offset.set_value(0)
                self.index = next((i for i, item in enumerate(items) if item[0] == target),
                                  max(0, min(fallback, len(items) - 1)))
                self.view = bool(items and show)
                self.anchor = self.index
                self.direction = 1
                self.selected = {self.index} if items else set()
                self.reset_zoom()
                if query:
                    self.message = 'No matching photos in this folder or its subfolders.'
                    if not items and any(t.startswith(('city:', 'country:')) for t in query.casefold().split()) and not geography.DATABASE.exists():
                        self.message = 'Install offline locations in Preferences to search by city or country.'
                else:
                    if bookmark_root is not None:
                        self.side.select_bookmark(bookmark_root, folder, children, recheck)
                    else:
                        self.side.folders(folder, children, recheck, new_root)
                    self.message = 'No images here. Open another folder (Ctrl+O).'
                if sphere_filter and not query:
                    self.message = 'No tagged Photo Spheres found. Click the globe to show all images.'
                if self.full and not self.view:
                    self.fullscreen_view()
            self.scan_controls(False)
            if self.search_entry.get_visible() and not (self.search_timer or self.search_again):
                # Keep the field in sync after a cancelled scan or refresh, without
                # replacing newer input that is still waiting for its debounce.
                if self.search_entry.get_text().strip() != (self.query or '') and (not live or cancel.is_set()):
                    self.search_entry.set_text(self.query or '')
                    self.cancel_search_timer()
            if not live or not self.search_entry.get_visible():
                self.canvas.grab_focus()
            self.busy = False
            self.side.schedule_counts()
            self.side.places.refresh()
            self.update(reveal=selected is not None and not cancel.is_set())
            if self.search_again:
                self.search_again = False
                self.run_search()

        self.submit(read, ready)

    def refresh(self, recheck=True):
        if self.folder:
            self.open(self.folder, self.current, self.view, recheck, query=self.query)

    def show_edit(self, item):
        # A rescan would move a freshly edited photo to the front under
        # newest-first sorting. Keep the browsing order until the next refresh.
        if item[0] == self.current:
            self.items[self.index] = item
        else:
            self.items.insert(self.index, item)
            self.side.stop_counts()
            self.side.counts.clear()
            self.side.schedule_counts()
        self.anchor = self.index
        self.selected = {self.index}
        self.canvas.grab_focus()
        self.update(reveal=False)

    def toggle_side(self):
        if not self.full:
            self.side_visible = not self.side_visible
            self.side.show_sidebar()
            self.update()

    def set_preferences(self, **changes):
        prefs = dict(sort=self.sort, descending=self.descending, wheel=self.wheel, editor=self.editor_path,
                     auto_sphere=self.auto_sphere, sidebar_width=self.pane.get_position(),
                     sidebar_tab=self.side.get_visible_child_name(), background=self.background,
                     locations=self.locations, index_locations=self.index_locations)
        prefs.update(changes)
        try:
            images.save_setting('preferences.json', prefs)
        except OSError as exc:
            self.error(exc)
            return False
        self.editor_path = prefs['editor']
        self.sidebar_width = prefs['sidebar_width']
        self.sidebar_tab = prefs['sidebar_tab']
        self.wheel = prefs['wheel']
        self.auto_sphere = prefs['auto_sphere']
        self.locations = prefs['locations']
        self.index_locations = prefs['index_locations']
        if 'background' in changes:
            self.background = prefs['background']
            self.preview_background = None
            self.canvas.queue_draw()
        if (self.sort, self.descending) != (prefs['sort'], prefs['descending']):
            self.sort, self.descending = prefs['sort'], prefs['descending']
            self.refresh(recheck=False)
        return True

    def sort_menu(self):
        entries = [(('✓  ' if name == self.sort else '     ') + name, lambda n=name: self.set_preferences(sort=n))
                   for name in images.SORTS]
        entries += [None, (('✓  ' if self.descending else '     ') + 'Descending',
                           lambda: self.set_preferences(descending=not self.descending))]
        self.popup(self.sort_button, entries)

    def fullscreen_view(self):
        if not self.full:
            if not self.current:
                return
            self.mode(True)
            self.full = True
            self.fullscreen()
        else:
            self.full = False
            self.unfullscreen()
        self.reveal = False
        self.bar.set_visible(not self.full)
        self.status_bar.set_visible(not self.full)
        self.root.props.margin = 0 if self.full else 10
        self.side.show_sidebar()
        self.layout(True)

    def reset_zoom(self):
        self.zoom = 1.
        self.pan_x = self.pan_y = 0.
        self.drag = None

    def toggle_sphere(self):
        if not self.current:
            return
        item = self.items[self.index]
        # A manual switch to flat (including a failed projection) lasts until
        # the user leaves this photo, even if a metadata read is still pending.
        self.flat_sphere = item if self.sphere else None
        self.sphere = None if self.sphere else SphereView(item)
        if not self.view:
            self.mode(True)
            return
        self.reset_zoom()
        self.update()

    def update_projection(self, item):
        if not self.view or item != self.flat_sphere:
            self.flat_sphere = None
        if self.sphere and (not self.view or self.sphere.item != item):
            self.sphere = None
        tagged = item is not None and (self.sphere_filter or item == self.tagged_sphere)
        if self.view and tagged and self.auto_sphere and not self.sphere and not self.flat_sphere:
            self.sphere = SphereView(item)
            self.reset_zoom()
            self.canvas.queue_draw()
        self.update_sphere_status()

    def update_sphere_status(self):
        if not self.sphere:
            self.sphere_status.hide()
            return
        text = '360°'
        if self.sphere.texture is not None:
            text += ' · Vulkan' if self.sphere.gpu else ' · CPU'
        if self.sphere_status.get_text() != text:
            self.sphere_status.set_text(text)
        self.sphere_status.show()

    def zoom_at(self, factor, x=None, y=None):
        if not self.view:
            return
        if self.sphere:
            self.sphere.zoom(factor)
            self.canvas.queue_draw()
            return
        zoom = min(32., max(1., self.zoom * factor))
        cx, cy = self.bounds[0] / 2, self.bounds[1] / 2
        dx = 0 if x is None else x - cx
        dy = 0 if y is None else y - cy
        self.pan_x = dx + (self.pan_x - dx) * zoom / self.zoom
        self.pan_y = dy + (self.pan_y - dy) * zoom / self.zoom
        self.zoom = zoom
        if zoom == 1:
            self.reset_zoom()
        self.canvas.queue_draw()

    @property
    def bounds(self):
        h = self.canvas.get_allocated_height() if self.full else self.strip - 8
        return self.canvas.get_allocated_width(), max(1, h)

    def motion(self, widget, event):
        if self.drag:
            x, y = self.drag
            if self.sphere:
                self.sphere.drag(event.x - x, event.y - y, self.bounds[0])
            else:
                self.pan_x += event.x - x
                self.pan_y += event.y - y
            self.drag = (event.x, event.y)
            widget.queue_draw()
        elif self.full:
            reveal = event.y >= widget.get_allocated_height() - (104 if self.reveal else 40)
            if reveal != self.reveal:
                self.reveal = reveal
                self.layout(False)

    def release(self, widget, event):
        self.drag = None

    def cycle_background(self):
        if self.view:
            self.preview_background = background.next_mode(self.preview_background or self.background)
            self.canvas.queue_draw()

    def draw_photo(self, cr, photo):
        w, h = self.bounds
        scale = min(w / photo.get_width(), h / photo.get_height()) * self.zoom
        limit_x = max(0, (photo.get_width() * scale - w) / 2)
        limit_y = max(0, (photo.get_height() * scale - h) / 2)
        self.pan_x = min(limit_x, max(-limit_x, self.pan_x))
        self.pan_y = min(limit_y, max(-limit_y, self.pan_y))
        cr.save()
        cr.rectangle(0, 0, w, h)
        cr.clip()
        if not self.sphere:
            item = self.items[self.index]
            source = self.loaded.get((item, self.bounds)) or photo
            self.backdrop.draw(cr, item, source, w, h, self.zoom, self.preview_background or self.background)
        paint(cr, photo, w * (1 - self.zoom) / 2 + self.pan_x, h * (1 - self.zoom) / 2 + self.pan_y,
              w * self.zoom, h * self.zoom)
        cr.restore()

    def choose(self, action=None):
        dialog = Gtk.FileChooserDialog(title=f'{action} to…' if action else 'Open folder',
            transient_for=self, action=Gtk.FileChooserAction.SELECT_FOLDER)
        dialog.add_buttons('Cancel', Gtk.ResponseType.CANCEL, action or 'Open', Gtk.ResponseType.OK)
        if self.folder:
            dialog.set_current_folder(str(self.folder))
        ok = dialog.run() == Gtk.ResponseType.OK
        name = dialog.get_filename()
        dialog.destroy()
        if ok and name:
            if action:
                self.change(action, Path(name))
            else:
                self.open(Path(name), new_root=True)

    def mode(self, view):
        if self.folder_index is not None:
            if view:
                self.open(self.folders[self.folder_index].path)
            return
        if self.items:
            if view and not self.view:
                self.grid_return = (self.current, self.offset.get_value())
            if self.full and not view:
                self.fullscreen_view()
            self.canvas.grab_focus()
            self.view = view
            self.reset_zoom()
            if view:
                self.selected = {self.index}
                self.anchor = self.index
            self.update()

    def select(self, index, state=0, *, reveal=True):
        if self.items:
            self.folder_index = None
            self.canvas.grab_focus()
            index = max(0, min(index, len(self.items) - 1))
            if not self.view and state & Gdk.ModifierType.SHIFT_MASK:
                self.selected = set(range(min(index, self.anchor), max(index, self.anchor) + 1))
            elif not self.view and state & Gdk.ModifierType.CONTROL_MASK:
                if index in self.selected and len(self.selected) > 1:
                    self.selected.remove(index)
                    index = min(self.selected, key=lambda n: abs(n - index))
                else:
                    self.selected.add(index)
                self.anchor = index
            else:
                self.selected = {index}
                self.anchor = index
            if index != self.index:
                self.direction = 1 if index > self.index else -1
            self.index = index
            self.reset_zoom()
            self.update(reveal=reveal)

    def select_all(self):
        if not self.view and self.items:
            self.folder_index = None
            self.selected = set(range(len(self.items)))
            self.update()

    def select_folder(self, index):
        self.folder_index = max(0, min(index, len(self.folders) - 1))
        self.selected.clear()
        self.update()

    def display_path(self, path):
        root = self.browse_root
        if not path.is_relative_to(root):
            roots = (p for p in self.saved if p != path and path.is_relative_to(p))
            root = max(roots, key=lambda p: len(p.parts), default=path.parent)
        return ' / '.join((root.name or '/', *path.relative_to(root).parts))

    def update_status(self):
        if self.status_timer:
            GLib.source_remove(self.status_timer)
            self.status_timer = None
        if not self.current:
            text = self.folders[self.folder_index].path.name if self.folder_index is not None else ''
            self.status.set_text(text)
            self.status.set_tooltip_text(None)
            return
        item = self.items[self.index]
        name = item[0].name
        size = GLib.format_size(item[2])
        self.status.set_text(f'{name}   ·   {size}')
        self.status.set_tooltip_text(str(item[0]))

        def ready(future):
            if future.exception() or not self.current or self.items[self.index] != item:
                return
            rows, _ = future.result()
            data = dict(rows)
            if 'Projection' in data:
                self.tagged_sphere = item
                self.update_projection(item)
            parts = [name, data['Dimensions'], data['Format'], size, data.get('Taken', data['Modified'])]
            parts.extend(data[k] for k in ('Camera', 'Lens', 'Location' if 'Location' in data else 'GPS') if k in data)
            self.status.set_text('   ·   '.join(parts))
            self.status.set_tooltip_text('\n'.join(f'{k}: {v}' for k, v in rows))

        def read():
            self.status_timer = None
            self.submit(lambda: images.details(item[0]), ready)

        # Don't seek for every intermediate file while holding an arrow key.
        self.status_timer = GLib.timeout_add(180, read)

    def playback_changed(self):
        self.canvas.queue_draw()
        self.play_button.set_visible(self.player.frame is not None)
        play = self.player.paused or self.player.finished
        hint = 'Play GIF (P)' if play else 'Pause GIF (P)'
        if self.play_button.get_tooltip_text() != hint:
            icon = 'media-playback-start-symbolic' if play else 'media-playback-pause-symbolic'
            self.play_button.get_image().set_from_icon_name(icon, Gtk.IconSize.BUTTON)
            self.play_button.set_tooltip_text(hint)
            self.play_button.get_accessible().set_name(hint)

    def update(self, reveal=True):
        path = self.current if self.view else self.folder
        self.bar_path = path
        self.copy_bar.set_sensitive(bool(path))
        item = self.items[self.index] if self.current else None
        self.update_projection(item)
        animated = self.view and self.current and self.current.suffix.lower() == '.gif'
        self.player.select(self.items[self.index] if animated else None)
        title = self.display_path(path) if path else 'Image Viewer'
        if self.title.get_text() != title:
            self.title.set_text(title)
        self.path_bar.set_tooltip_text(f'{path}\nDouble-click to search (Ctrl+F)' if path else None)
        self.update_status()
        self.count.set_text(f'{self.index + 1} / {len(self.items)}' if self.items else '')
        if self.sphere_filter:
            self.count.set_text('360°  ' + (self.count.get_text() or '0'))
        if len(self.selected) > 1:
            self.count.set_text(f'{len(self.selected)} selected')
        if self.folder_index is not None:
            self.count.set_text('1 folder' if len(self.folders) == 1 else f'{len(self.folders)} folders')
        self.set_title(f'{self.current.name} — Image Viewer' if self.current else 'Image Viewer')
        for button in (self.single, self.edit, self.expand, self.rotate, self.crop):
            button.set_sensitive(bool(self.current))
        for button, active in ((self.grid, not self.view), (self.single, self.view),
                               (self.star, path in self.saved)):
            style = button.get_style_context()
            (style.add_class if active else style.remove_class)('active')
        self.scrollbar.set_visible(not self.view)
        self.layout(reveal)

    @property
    def first(self):
        return round(self.film_offset.get_value())

    def layout(self, reveal):
        w, h = self.canvas.get_allocated_width(), self.canvas.get_allocated_height()
        self.cols = max(1, w // (104 if self.view else 174))
        self.cell = w / self.cols
        self.row = 160
        visible = self.view and (not self.full or self.reveal)
        scrollable = visible and len(self.items) > self.cols
        self.film_scroll.set_visible(scrollable)
        height = self.film_scroll.get_preferred_height().natural_height if scrollable else 0
        self.strip = max(1, h - 88 - height) if visible else h
        # Dragging the scrollbar only moves the strip. Recenter it on a new
        # selection, not on unrelated redraws or fullscreen hover changes.
        context = (self.current, self.index, self.cols, len(self.items)) if self.view else None
        if context != self.film_context:
            self.film_context = context
            page = min(len(self.items), self.cols)
            self.film_offset.configure(max(0, self.index - page // 2), 0, len(self.items), 1,
                                       max(1, page - 1), page)
        # Filmstrip columns have no bearing on the vertical grid adjustment.
        if self.view:
            self.folder_rows = 0
            self.search_grid = None
            self.canvas.queue_draw()
            return
        self.folder_rows = (len(self.folders) + self.cols - 1) // self.cols
        pos = self.offset.get_value()
        if self.grid_return:
            # GTK may allocate the canvas again as the scrollbar reappears.
            # Use the original offset until the first grid frame is drawn.
            previous, pos = self.grid_return
            reveal = previous != self.current
        if self.query and self.items:
            grid = self.search_grid
            if not grid or grid.items is not self.items or grid.cols != self.cols or grid.count != len(self.items):
                grid = self.search_grid = SearchGrid(self.items, self.cols, self.row)
            if reveal:
                row = grid.row_for(self.index)
                top = grid.tops[row]
                header = grid.header if row in grid.headings else 0
                pos = min(top - header, max(pos, top + self.row - h))
            self.offset.configure(pos, 0, max(h, grid.height), 48, h, h)
            self.canvas.queue_draw()
            return
        self.search_grid = None
        rows = self.folder_rows + (len(self.items) + self.cols - 1) // self.cols
        row = self.folder_index // self.cols if self.folder_index is not None else self.folder_rows + self.index // self.cols
        top = row * self.row
        if reveal:
            pos = min(top, max(pos, top + self.row - h))
        self.offset.configure(pos, 0, max(h, rows * self.row), 48, h, h)
        self.canvas.queue_draw()

    def load_visible(self, keys):
        if keys != self.wanted:
            self.cache_usage.memory_changed()
            self.wanted = keys
            for key in self.loaded.keys() - set(keys):
                cache = self.photos if key[1] else self.thumbs
                cache.put(key, self.loaded.pop(key), self.tiles.pop(key, None))
            for key in keys:
                if key not in self.loaded:
                    cache = self.photos if key[1] else self.thumbs
                    tile = cache.peek_tile(key)
                    if tile is not None:
                        self.tiles[key] = tile
                    photo = cache.take(key)
                    if photo:
                        self.loaded[key] = photo

        # A cached tile may have been rendered in another column (one pixel
        # wider), at another window size or on a different scale monitor.
        for key, tile in list(self.tiles.items()):
            size = self.tile_sizes.get(key)
            if size:
                w, h, scale = size
                if (tile.get_width() != w * scale or tile.get_height() != h * scale or
                        tile.get_device_scale()[0] != scale):
                    del self.tiles[key]
                    self.cache_usage.memory_changed()
        self.fill_workers()

    def fill_workers(self):
        keys = self.wanted
        if self.busy or not keys:
            return
        # Grid reads must not block opening a full-size photo (or vice versa).
        thumbnails = sum(bounds is None for _, bounds in self.pending)
        photos = len(self.pending) - thumbnails
        for key in keys:
            thumbnail = key[1] is None
            limit = self.GRID_WORKERS
            if self.view:
                # Keep a slot free for a newly selected photo during preloading.
                limit = 2 if key == keys[0] else 1
            if (thumbnails if thumbnail else photos) >= limit:
                continue
            if key in self.pending:
                continue
            photo = self.loaded.get(key)
            size = self.tile_sizes.get(key)
            if photo is not None and (not photo or not size or key in self.tiles):
                continue
            self.pending.add(key)
            if thumbnail:
                thumbnails += 1
            else:
                photos += 1
            self.submit(lambda k=key, p=photo, s=size: prepare_image(k, p, s),
                        lambda f, k=key, s=size: self.decoded(k, s, f), thumbnail=thumbnail)

    def decoded(self, key, size, future):
        self.pending.remove(key)
        if key in self.wanted:
            photo, tile = (False, None) if future.exception() else future.result()
            self.loaded[key] = photo
            if tile is not None and size == self.tile_sizes.get(key):
                self.tiles[key] = tile
            self.cache_usage.memory_changed()
            if not self.view and key in self.cells:
                self.canvas.queue_draw_area(*self.cells[key])
            elif not self.view:
                self.canvas.queue_draw()
        if self.view:
            self.canvas.queue_draw()
        # Refill even when a scrolled-away thumbnail freed the slot. GTK can
        # coalesce redraws without pacing disk reads at the display frame rate.
        if (not self.view and self.wanted and self.wanted[0][1] is None and
                self.grid_pos == self.offset.get_value()):
            self.fill_workers()

    def grid_cells(self, indices, pos, scale):
        """Share rounded geometry between worker sizing, damage and drawing."""
        cells = {}
        sizes = {}
        grid = self.search_grid
        for i in indices:
            if grid:
                row = grid.row_for(i)
                col = i - grid.starts[row]
                y = grid.tops[row] - pos
            else:
                col = i % self.cols
                y = (self.folder_rows + i // self.cols) * self.row - pos
            x = round(col * self.cell)
            width = round((col + 1) * self.cell) - x
            key = (self.items[i], None)
            cells[key] = (x, round(y), width, self.row)
            if width > 2:
                sizes[key] = (width - 2, self.row - 2, scale)
        return cells, sizes

    def draw(self, widget, cr):
        if not self.view:
            self.grid_return = None
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        color = widget.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        layout = widget.create_pango_layout('')
        layout.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        layout.set_alignment(Pango.Alignment.CENTER)

        def label(text, x, y, width):
            layout.set_width(int(width * Pango.SCALE))
            layout.set_text(text, -1)
            cr.move_to(x, y - layout.get_pixel_size()[1] / 2)
            PangoCairo.show_layout(cr, layout)

        Gdk.cairo_set_source_rgba(cr, color)
        if not self.items and not self.folders:
            self.cells.clear()
            self.tile_sizes.clear()
            self.load_visible([])
            label(self.message, 0, h / 2, w)
            return
        keys = []
        grid = self.search_grid
        if self.view:
            bounds = self.bounds
            for i in (self.index, self.index + self.direction, self.index - self.direction):
                if 0 <= i < len(self.items):
                    keys.append((self.items[i], bounds))
            fitted = keys[0]
            if self.zoom > 1 and not self.player.frame:
                detail = (self.items[self.index], (4096, 4096))
                keys.insert(0, detail)
            start = self.first
            end = start if self.full and not self.reveal else start + self.cols
        elif grid:
            pos = self.offset.get_value()
            first_row = bisect_right(grid.tops, pos - self.row)
            last_row = bisect_left(grid.tops, pos + h)
            start = grid.starts[first_row]
            end = grid.starts[last_row]
            keys.extend((item, None) for item in self.items[start:end])
        else:
            pos = self.offset.get_value()
            first = int(pos // self.row) * self.cols
            last = ceil((pos + h) / self.row) * self.cols
            visible_folders = self.folders[first:last]
            first_row = first // self.cols - self.folder_rows
            last_row = last // self.cols - self.folder_rows
            photo_start = self.folder_rows * self.cols
            start = max(0, first - photo_start)
            end = max(0, last - photo_start)
            keys.extend((item, None) for item in self.items[start:end])
            keys.extend((folder, None) for folder in visible_folders)
        if self.view:
            keys.extend((item, None) for item in self.items[start:end])
            self.cells, self.tile_sizes = {}, {}
        else:
            if self.grid_pos is not None and pos != self.grid_pos:
                self.grid_direction = 1 if pos > self.grid_pos else -1
            self.grid_pos = pos
            extra = list(preload_indices(first_row, last_row, self.grid_direction,
                                         self.cols, len(self.items), grid))
            keys.extend((self.items[i], None) for i in extra)
            indices = list(range(start, min(end, len(self.items)))) + extra
            self.cells, self.tile_sizes = self.grid_cells(indices, pos, widget.get_scale_factor())
        self.load_visible(keys)
        if self.view:
            photo = self.player.frame or self.loaded.get(keys[0]) or self.loaded.get(fitted)
            if photo is None:
                preview = (self.items[self.index], None)
                photo = self.loaded.get(preview) or self.thumbs.peek(preview)
            if self.sphere:
                photo = self.sphere.request_frame(self) or photo
            if photo:
                self.draw_photo(cr, photo)
            else:
                label('Loading…' if photo is None else 'Cannot display this image', 0, self.strip / 2, w)
            if self.full and self.reveal:
                Gtk.render_background(self.get_style_context(), cr, 0, self.strip, w, h - self.strip)
            if not self.full or self.reveal:
                # Center a theme-aware hairline in the gap above the filmstrip.
                divider = self.strip + .5 if self.full else self.strip - 3.5
                cr.save()
                cr.set_source_rgba(color.red, color.green, color.blue, .20)
                cr.set_line_width(1)
                cr.set_line_cap(cairo.LINE_CAP_ROUND)
                cr.move_to(12, divider)
                cr.line_to(w - 12, divider)
                cr.stroke()
                cr.restore()
        elif grid:
            layout.set_alignment(Pango.Alignment.LEFT)
            # A heading can be visible before its first photo enters the viewport.
            heading_end = bisect_left(grid.tops, pos + h + grid.header)
            for row in range(first_row, heading_end):
                if row not in grid.headings:
                    continue
                folder, count = grid.headings[row]
                y = grid.tops[row] - pos - grid.header
                cr.set_source_rgba(color.red, color.green, color.blue, .065)
                cr.rectangle(4, y + 2, w - 8, grid.header - 4)
                cr.fill()
                Gdk.cairo_set_source_rgba(cr, color)
                label(self.display_path(folder), 12, y + grid.header / 2, w - 88)
                layout.set_alignment(Pango.Alignment.RIGHT)
                label(str(count), w - 76, y + grid.header / 2, 64)
                layout.set_alignment(Pango.Alignment.LEFT)
            layout.set_alignment(Pango.Alignment.CENTER)
        else:
            for i, folder in enumerate(visible_folders, first):
                x = (i % self.cols) * self.cell
                y = i // self.cols * self.row - pos
                if i == self.folder_index:
                    selection(cr, x, y, self.cell, self.row)
                else:
                    Gdk.cairo_set_source_rgba(cr, color)
                folder_tile(cr, self.loaded.get((folder, None)), x, y, self.cell)
                label(folder.path.name, x + 10, y + 139, self.cell - 20)
                if folder.path in self.saved:
                    bookmark_flag(cr, x + self.cell - 29, y + 10)
            pos -= self.folder_rows * self.row
        clip = cr.clip_extents()
        for i in range(start, min(end, len(self.items))):
            item = self.items[i]
            key = (item, None)
            if self.view:
                x = ((i - start) % self.cols) * self.cell
                y = self.strip
                width = self.cell
            else:
                x, y, width, height = self.cells[key]
                if x >= clip[2] or y >= clip[3] or x + width <= clip[0] or y + height <= clip[1]:
                    continue
            thumb = self.loaded.get(key)
            if self.view:
                if i in self.selected:
                    selection(cr, x, y, self.cell, 88)
                else:
                    Gdk.cairo_set_source_rgba(cr, color)
                if thumb:
                    paint(cr, thumb, x + 12, y + 12, self.cell - 24, 64)
                elif thumb is None:
                    label('…', x, y + 40, self.cell)
            else:
                grid_photo(cr, thumb, x, y, width, height, i in self.selected, color, self.tiles.get(key))
            if thumb is False:
                Gdk.cairo_set_source_rgba(cr, color)
                label('Unreadable', x, y + (44 if self.view else self.row / 2), self.cell)
            if item[0] in self.saved:
                bookmark_flag(cr, x + width - 29, y + 10)

    def click(self, widget, event):
        widget.grab_focus()
        if self.view and event.y < self.strip:
            if event.button == 1 and event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
                self.mode(False)
            elif event.button == 1 and (self.zoom > 1 or self.sphere):
                self.drag = (event.x, event.y)
        else:
            col = int(event.x / self.cell)
            if self.view:
                i = self.first + col
            elif self.search_grid:
                i = self.search_grid.hit(event.y + self.offset.get_value(), col)
                if i is None:
                    return
            else:
                row = int((event.y + self.offset.get_value()) // self.row)
                if row < self.folder_rows:
                    i = row * self.cols + col
                    if i < len(self.folders) and event.button == 3:
                        self.folder_menu(self.folders[i].path, event)
                        return
                    if i < len(self.folders) and event.button == 1:
                        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
                            self.open(self.folders[i].path)
                        else:
                            self.select_folder(i)
                    return
                i = (row - self.folder_rows) * self.cols + col
            if i >= len(self.items):
                return
            if event.type == Gdk.EventType.BUTTON_PRESS:
                if event.button != 3 or i not in self.selected:
                    # A click already targets a visible tile. Don't shift a
                    # partially visible row between the two clicks of a double-click.
                    self.select(i, event.state, reveal=False)
            elif event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1 and not self.view:
                self.mode(True)
        if event.button == 3 and self.current:
            self.file_menu(event)

    def scroll(self, widget, event):
        if event.direction == Gdk.ScrollDirection.SMOOTH:
            _, dx, dy = event.get_scroll_deltas()
            amount = dy or dx
        else:
            amount = -1 if event.direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.LEFT) else 1
        zoom = (self.wheel == 'zoom') != bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        if self.view and amount and event.y < self.strip and zoom:
            self.zoom_at(1.25 ** max(-4, min(4, -amount)), event.x, event.y)
        elif self.view and amount:
            self.select(self.index + (1 if amount > 0 else -1))
        elif not self.view:
            self.offset.set_value(self.offset.get_value() + amount * 80)
        return True

    def popup(self, anchor, entries, event=None):
        menu = Gtk.Menu()
        menu.attach_to_widget(anchor, None)
        for entry in entries:
            if entry is None:
                menu.append(Gtk.SeparatorMenuItem())
                continue
            text, callback, *shortcut = entry
            item = Gtk.MenuItem.new_with_label(text)
            item.connect('activate', lambda _, fn=callback: fn())
            label = item.get_child()
            label.set_max_width_chars(55)
            label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            if shortcut:
                label.set_accel(*Gtk.accelerator_parse(shortcut[0]))
            item.set_tooltip_text(text)
            menu.append(item)
        menu.connect('selection-done', lambda m: m.detach())
        menu.show_all()
        if event:
            menu.popup_at_pointer(event)
        elif anchor is self.canvas:
            menu.popup_at_widget(anchor, Gdk.Gravity.CENTER, Gdk.Gravity.CENTER, Gtk.get_current_event())
        else:
            menu.popup_at_widget(anchor, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST,
                                 Gtk.get_current_event())

    def toggle(self, path):
        if not path:
            return
        saved = self.saved.copy()
        if path in saved:
            saved.remove(path)
        else:
            saved.append(path)
        self.store(saved)
        self.update()

    def toggle_index(self, path):
        self.store(self.saved, indexed=self.indexed ^ {path})

    def store(self, saved, names=None, indexed=None):
        if names is None:
            names = self.bookmark_names
        names = {p: names[p] for p in saved if names.get(p)}
        indexed = (self.indexed if indexed is None else indexed).intersection(saved)
        try:
            images.save_bookmarks(saved, names, indexed)
            for path in self.indexed - indexed:
                self.indexer.remove(path)
            self.indexed = indexed
            self.bookmark_names = names
            self.saved = saved
            self.indexer.sync()
            self.side.bookmarks()
            self.side.schedule_counts()
        except OSError as exc:
            self.error(exc)

    def rename_bookmark(self, path):
        default = path.name or '/'
        dialog = Gtk.Dialog(title='Rename bookmark', transient_for=self, modal=True)
        dialog.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save', Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.props.margin = 12
        box.set_spacing(8)
        entry = Gtk.Entry(text=self.bookmark_names.get(path) or default, placeholder_text=default,
                          activates_default=True, width_chars=32)
        box.add(entry)
        box.add(Gtk.Label(label='Leave blank to restore the original name.', xalign=0))
        dialog.show_all()
        entry.grab_focus()
        entry.select_region(0, -1)
        response = dialog.run()
        label = entry.get_text().strip()
        dialog.destroy()
        if response == Gtk.ResponseType.OK:
            self.store(self.saved, {**self.bookmark_names, path: label if label != default else ''})

    def bookmark_label(self, path):
        return self.bookmark_names.get(path) or str(path)

    def bookmark_menu(self):
        entries = []
        for path, kind in ((self.folder, 'folder'), (self.current, 'image')):
            if path:
                text = f'Remove {kind} bookmark' if path in self.saved else f'Bookmark {kind}'
                entries.append((text, lambda p=path: self.toggle(p)))
        if self.saved:
            entries.append(('Remove bookmark…', self.remove_menu))
            entries.append(None)
            entries.extend((self.bookmark_label(p), lambda p=p: self.open(p, bookmark_root=p)) for p in self.saved)
        if entries:
            self.popup(self.star, entries)

    def remove_menu(self):
        self.popup(self.star, [(self.bookmark_label(p), lambda p=p: self.toggle(p)) for p in self.saved])

    def bookmark_action(self, path):
        name = 'Remove folder bookmark' if path in self.saved else 'Bookmark folder'
        return name, lambda: self.toggle(path)

    def folder_menu(self, path, event=None, open_folder=None):
        self.popup(self.star, [('Open folder', open_folder or (lambda: self.open(path))),
                              self.bookmark_action(path), ('Copy path', lambda: self.copy_path(path))], event)

    def copy_path(self, path=None):
        if path is not None:
            text = str(path)
        elif self.folder_index is not None:
            text = str(self.folders[self.folder_index].path)
        else:
            text = '\n'.join(str(self.items[i][0]) for i in sorted(self.selected))
        if text:
            self.copy_request = None
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)

    def copy_image(self):
        if not self.current:
            return
        item = self.items[self.index]
        request = self.copy_request = object()

        def ready(future):
            if self.copy_request is not request:
                return
            self.copy_request = None
            if future.exception():
                self.error(future.exception())
                return
            w, h, data = future.result()
            photo = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB,
                                                   True, 8, w, h, w * 4)
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_image(photo)

        self.submit(lambda: images.decode(item, images.dimensions(item[0])), ready)

    def file_menu(self, event=None):
        entries = [
            ('Image details…', lambda: panels.details(self), 'i'),
            ('Rotate', lambda: panels.edit_image(self), 'r'),
            ('Crop', lambda: panels.edit_image(self, crop=True), 'c'),
            ('Flat image' if self.sphere else 'Photo Sphere', self.toggle_sphere, 's'),
            ('Open in Image Editor', self.editor, 'e'),
            self.bookmark_action(self.current.parent),
            ('Rename…', lambda: self.confirm('Rename'), 'F2'),
        ] if len(self.selected) == 1 else []
        if self.player.frame:
            text = 'Play GIF' if self.player.paused or self.player.finished else 'Pause GIF'
            entries.insert(0, (text, self.player.toggle, 'p'))
        count = f' {len(self.selected)} images' if len(self.selected) > 1 else ''
        if self.current:
            if len(self.selected) == 1:
                entries.append(('Copy image', self.copy_image, '<Control>c'))
            entries.extend([
                ('Copy path' if len(self.selected) == 1 else 'Copy paths', self.copy_path, '<Control><Shift>c'),
                (f'Copy{count} to…', lambda: self.choose('Copy')),
                (f'Move{count} to…', lambda: self.choose('Move')),
                (f'Move{count} to Trash…', lambda: self.confirm('Trash'), 'Delete'), None,
            ])
        self.popup(self.canvas, entries + [('Refresh', self.refresh, 'F5')], event)

    def confirm(self, action):
        if self.busy or not self.current:
            return
        if action == 'Trash':
            self.check_trash()
            return
        if action != 'Rename' or len(self.selected) > 1:
            return
        dialog = Gtk.Dialog(title=action, transient_for=self, modal=True)
        dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
        accept = dialog.add_button('Rename', Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.set_border_width(12)
        entry = Gtk.Entry(text=self.current.name, width_chars=36, activates_default=True)
        entry.get_accessible().set_name('New file name')
        box.add(entry)

        def validate(widget):
            name = widget.get_text()
            accept.set_sensitive(name not in ('', '.', '..', self.current.name) and '/' not in name
                                 and Path(name).suffix.lower() in images.FORMATS)

        entry.connect('changed', validate)
        validate(entry)
        dialog.show_all()
        entry.select_region(0, len(self.current.stem))
        ok = dialog.run() == Gtk.ResponseType.OK
        target = self.current.with_name(entry.get_text()) if ok else None
        dialog.destroy()
        if ok:
            self.change(action, target)

    def check_trash(self):
        items = [self.items[i] for i in sorted(self.selected)]
        self.busy = True
        self.root.set_sensitive(False)
        self.title.set_text('Checking Trash availability…')

        def ready(future):
            self.busy = False
            self.root.set_sensitive(True)
            self.canvas.grab_focus()
            self.update(reveal=False)
            if future.exception():
                self.error(future.exception())
                return
            normal, unavailable = future.result()
            if normal:
                if panels.confirm_removal(self, normal, skipped=len(unavailable)):
                    self.change('Trash', None, normal, unavailable)
            elif unavailable:
                self.offer_delete(unavailable)

        self.submit(lambda: images.trash_groups(items), ready)

    def offer_delete(self, items):
        if not panels.confirm_removal(self, items, permanent=True):
            return False
        self.change('Delete permanently', None, items)
        return True

    def change(self, action, target, items=None, unavailable=()):
        path = self.current
        if items is None:
            items = [self.items[i] for i in sorted(self.selected)]
        self.busy = True
        self.title.set_text(f'{action} · {len(items)}…')
        self.set_sensitive(False)

        def done(future):
            self.busy = False
            self.set_sensitive(True)
            if future.exception():
                self.error(future.exception())
                return
            changed, errors, unsupported = future.result()
            if changed.keys() & set(self.saved):
                saved = [changed.get(p, p) for p in self.saved]
                names = {changed.get(p, p): name for p, name in self.bookmark_names.items() if name}
                self.store(list(dict.fromkeys(p for p in saved if p)), names)
            if errors:
                self.error(f'{action} failed for {len(errors)} of {len(items)} files.\n' + '\n'.join(errors[:3]))
            if action == 'Trash' and (unsupported or unavailable):
                if self.offer_delete([*unavailable, *unsupported]):
                    return
            self.open(self.folder, changed.get(path, path), self.view, recheck=True, query=self.query)

        self.submit(lambda: images.batch(action, items, target), done)

    def editor(self):
        executable = images.find_editor(self.editor_path)
        if not executable:
            if not panels.preferences(self, missing=True):
                return
            executable = images.find_editor(self.editor_path)
            if not executable:
                self.error('Image editor not found. Choose an executable in Preferences.')
                return
        if not self.editor_path and self.current.suffix.lower() not in {'.png', '.jpeg', '.jpg', '.webp', '.bmp'}:
            self.error('Image Editor opens PNG, JPEG, WebP and BMP images.')
            return
        try:
            process = subprocess.Popen([executable, str(self.current)])
        except OSError as exc:
            self.error(exc)
            return

        def watch():
            if self.closed:
                return False
            if process.poll() is None:
                return True
            if self.busy or Gtk.main_level() > 1:
                return True
            self.refresh()
            return False
        GLib.timeout_add(500, watch)

    def key(self, widget, event):
        self.indexer.activity()
        key = Gdk.keyval_name(event.keyval)
        if self.scan_cancel and key == 'q' and event.state & Gdk.ModifierType.CONTROL_MASK:
            self.destroy()
            return True
        if key == 'Escape' and self.search_entry.get_visible() and not self.full and not self.view:
            self.close_search()
            return True
        if key == 'Escape' and self.scan_cancel:
            self.scan_cancel.set()
            return True
        if key == 'F2' and self.get_focus() == self.side.saved and not self.busy:
            model, node = self.side.saved.get_selection().get_selected()
            if node and model.get_path(node).get_depth() == 1 and model[node][1]:
                self.rename_bookmark(Path(model[node][1]))
            return True
        if self.get_focus() == self.search_entry:
            if key == 'F5' and not self.busy and self.folder:
                text = self.search_entry.get_text().strip()
                self.open(self.folder, query=text if len(text) >= 3 else None, recheck=True, live=True)
                return True
            if key == 'Escape':
                self.close_search()
                return True
            if key == 'Down' and not self.busy and self.current:
                self.canvas.grab_focus()
                return True
            return False
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            if (self.get_focus() == self.title and key in ('a', 'A', 'c', 'C')
                    and not event.state & Gdk.ModifierType.SHIFT_MASK):
                return False
            if key in ('c', 'C') and not self.busy:
                if event.state & Gdk.ModifierType.SHIFT_MASK:
                    self.copy_path()
                else:
                    self.copy_image()
                return True
            target = self.current if self.folder_index is None else self.folders[self.folder_index].path
            actions = {'o': self.choose, 'b': self.bookmark_menu, 'd': lambda: self.toggle(target),
                       'q': self.destroy, 'a': self.select_all, 'f': self.show_search,
                       'comma': lambda: panels.preferences(self)}
        else:
            actions = {'F5': self.refresh, 'F9': self.toggle_side, 'F11': self.fullscreen_view,
                       'f': self.fullscreen_view,
                       'Escape': self.fullscreen_view if self.full else lambda: self.mode(False)}
            if self.folder and self.folder != self.browse_root and self.get_focus() == self.canvas:
                actions['BackSpace'] = lambda: self.open_branch(self.folder.parent)
            if self.folder_index is not None and self.get_focus() == self.canvas:
                i = self.folder_index
                actions.update({
                    'Home': lambda: self.select_folder(0),
                    'End': lambda: self.select(len(self.items) - 1) if self.items else self.select_folder(len(self.folders) - 1),
                    'Left': lambda: self.select_folder(i - 1),
                    'Right': lambda: self.select(0) if self.items and i + 1 == len(self.folders) else self.select_folder(i + 1),
                    'Up': lambda: self.select_folder(i - self.cols),
                    'Down': lambda: self.select(i % self.cols) if self.items and i // self.cols == self.folder_rows - 1 else self.select_folder(i + self.cols),
                    'Return': lambda: self.mode(True),
                    'Menu': lambda: self.folder_menu(self.folders[i].path),
                })
            if self.current and self.get_focus() not in (self.side.tree, self.side.saved, self.side.places.tree):
                step = 1 if self.view else self.cols
                actions.update({
                    'Right': lambda: self.select(self.index + 1, event.state),
                    'Left': lambda: self.select(self.index - 1, event.state),
                    'Down': lambda: self.select(self.index + step, event.state),
                    'Up': lambda: self.select(self.index - step, event.state),
                    'Home': lambda: self.select(0, event.state),
                    'End': lambda: self.select(len(self.items) - 1, event.state),
                    'i': lambda: panels.details(self), 'plus': lambda: self.zoom_at(1.25),
                    'equal': lambda: self.zoom_at(1.25), 'minus': lambda: self.zoom_at(.8),
                    '0': lambda: self.zoom_at(0),
                    'e': self.editor, 'r': lambda: panels.edit_image(self), 'p': self.player.toggle,
                    'c': lambda: panels.edit_image(self, crop=True),
                    's': self.toggle_sphere,
                    'b': self.cycle_background,
                    'F2': lambda: self.confirm('Rename'),
                    'Delete': lambda: self.confirm('Trash'), 'Menu': self.file_menu,
                })
                if event.state & Gdk.ModifierType.SHIFT_MASK:
                    actions['F10'] = self.file_menu
                if self.search_grid:
                    actions['Up'] = lambda: self.select(self.search_grid.vertical(self.index, -1), event.state)
                    actions['Down'] = lambda: self.select(self.search_grid.vertical(self.index, 1), event.state)
                if self.get_focus() == self.canvas:
                    actions.update({'Return': lambda: self.mode(True), 'space': lambda: self.mode(not self.view)})
                    if self.folder_rows and not event.state & Gdk.ModifierType.SHIFT_MASK:
                        actions['Home'] = lambda: self.select_folder(0)
                        if self.index < self.cols:
                            actions['Up'] = lambda: self.select_folder((self.folder_rows - 1) * self.cols + self.index)
                        if not self.index:
                            actions['Left'] = lambda: self.select_folder(len(self.folders) - 1)
        if key in actions and not self.busy:
            actions[key]()
            return True
        return False


def main():
    if len(sys.argv) > 1:
        path = Path(os.path.abspath(os.path.expanduser(sys.argv[1])))
    else:
        pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
        path = Path(pictures) if pictures and Path(pictures).is_dir() else Path.cwd()
    Viewer(path)
    Gtk.main()
