from concurrent.futures import CancelledError
from pathlib import Path
from threading import Event

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

import images
import geography
import background
from crop import CropArea


def size_label(size):
    return GLib.format_size_full(size, GLib.FormatSizeFlags.IEC_UNITS)


class CacheUsage(Gtk.MenuButton):
    def __init__(self, viewer):
        super().__init__(relief=Gtk.ReliefStyle.NONE)
        self.viewer = viewer
        self.pending = False
        self.counting = False
        self.geo_pending = self.geo_again = False
        self.memory_label = ''
        self.index_label = ''
        self.set_tooltip_text('Image cache in RAM — click for memory and disk usage')
        self.get_style_context().add_class('cache-usage')
        self.set_direction(Gtk.ArrowType.UP)
        popover = Gtk.Popover.new(self)
        self.set_popover(popover)
        grid = Gtk.Grid(row_spacing=8, column_spacing=20, margin=12)
        popover.add(grid)
        self.values = []
        for i, title in enumerate(('Active and preloaded', 'Recent photos', 'Recent thumbnails',
                                   'Total in RAM', 'Thumbnails on disk', 'Search index on disk')):
            grid.attach(Gtk.Label(label=title, xalign=0), 0, i, 1, 1)
            value = Gtk.Label(xalign=1)
            grid.attach(value, 1, i, 1, 1)
            self.values.append(value)
        self.index_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, no_show_all=True)
        grid.attach(self.index_box, 0, len(self.values), 2, 1)
        self.index_box.add(Gtk.Separator())
        self.index_box.add(Gtk.Label(label='Background indexing', xalign=0))
        self.progress = Gtk.Label(xalign=0, max_width_chars=42, ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.index_box.add(self.progress)
        self.meter = Gtk.ProgressBar()
        self.index_box.add(self.meter)
        self.controls = Gtk.Box(spacing=6, homogeneous=True)
        self.pause = Gtk.Button(label='Pause')
        self.pause.connect('clicked', lambda _: viewer.indexer.toggle_pause())
        self.now = Gtk.Button(label='Index now')
        self.now.connect('clicked', lambda _: viewer.indexer.resume())
        self.controls.add(self.pause)
        self.controls.add(self.now)
        self.index_box.add(self.controls)
        for child in self.index_box.get_children():
            child.show_all()
        geo = Gtk.Grid(row_spacing=3, column_spacing=12)
        grid.attach(geo, 0, len(self.values) + 1, 2, 1)
        geo.attach(Gtk.Separator(), 0, 0, 2, 1)
        geo.attach(Gtk.Label(label='Geographic index', xalign=0, margin_top=3), 0, 1, 2, 1)
        geo.set_tooltip_text('All cached photos checked for GPS. Resolved locations have a known country.')
        self.geo_values = []
        for i, title in enumerate(('Photos with GPS', 'Locations resolved', 'Without GPS', 'Countries', 'Cities'), 2):
            key = Gtk.Label(label=title, xalign=0, hexpand=True)
            key.get_style_context().add_class('dim-label')
            value = Gtk.Label(label='…', xalign=1)
            geo.attach(key, 0, i, 1, 1)
            geo.attach(value, 1, i, 1, 1)
            self.geo_values.append(value)
        grid.show_all()
        popover.connect('show', self.measure_disk)
        self.refresh_memory()

    def memory_changed(self):
        if not self.pending:
            self.pending = True
            GLib.timeout_add(150, self.refresh_memory)

    def refresh_memory(self):
        self.pending = False
        if self.viewer.closed:
            return
        active = sum(image.get_byte_length() for image in self.viewer.loaded.values() if image)
        active += sum(tile.get_stride() * tile.get_height() for tile in self.viewer.tiles.values())
        photos, thumbs = self.viewer.photos, self.viewer.thumbs
        total = size_label(active + photos.size + thumbs.size)
        self.memory_label = f'Cache · {total}'
        self.set_label(self.index_label + self.memory_label)
        self.values[0].set_text(size_label(active))
        for label, cache in zip(self.values[1:3], (photos, thumbs)):
            label.set_text(f'{size_label(cache.size)} / {size_label(cache.budget)}')
        self.values[3].set_text(total)

    def update_index(self, indexer):
        job = indexer.active or next(iter(indexer.queue), None)
        self.index_box.set_visible(bool(job or indexer.message))
        self.controls.set_visible(bool(job))
        self.meter.set_visible(bool(job and not job.discovering))
        label = ''
        if job:
            name = self.viewer.bookmark_names.get(job.root) or job.root.name or '/'
            if indexer.paused:
                state = 'Paused'
            elif not job.allowed.is_set():
                state = 'Waiting for inactivity'
            elif job.discovering:
                state = f'Scanning · {job.total:,} photos'
                label = 'Indexing…  ·  '
            else:
                state = f'{job.done:,} / {job.total:,} photos'
                label = f'Indexing {job.done * 100 // max(1, job.total)}%  ·  '
            waiting = len(indexer.queue) - int(not indexer.active)
            self.meter.set_fraction(job.done / max(1, job.total))
            self.pause.set_label('Resume' if indexer.paused else 'Pause')
            self.now.set_sensitive(not job.allowed.is_set() and not indexer.paused)
            text = f'{name} · {state}' + (f' · {waiting} waiting' if waiting else '')
        else:
            text = indexer.message
        self.progress.set_text(text)
        self.progress.set_tooltip_text(text)
        if label != self.index_label:
            self.index_label = label
            self.set_label(label + self.memory_label)

    def refresh_geography(self):
        if not self.get_popover().get_visible():
            return
        if self.geo_pending:
            self.geo_again = True
            return
        self.geo_pending = True

        def ready(future):
            self.geo_pending = False
            values = ['—'] * len(self.geo_values) if future.exception() else [f'{n:,}' for n in future.result()]
            for label, text in zip(self.geo_values, values):
                label.set_text(text)
            if self.geo_again:
                self.geo_again = False
                self.refresh_geography()

        self.viewer.submit(images.geographic_stats, ready, interactive=False)

    def measure_disk(self, popover):
        self.refresh_geography()
        if self.counting:
            return
        self.counting = True
        disk = self.values[4]
        disk.set_text('Counting…')
        disk.set_tooltip_text(str(images.CACHE))
        index = self.values[5]
        index.set_text('Counting…')
        index.set_tooltip_text(str(images.CACHE / 'index.db'))

        def measure():
            count, size = images.thumbnail_usage()
            try:
                db_size = (images.CACHE / 'index.db').stat().st_size
            except FileNotFoundError:
                db_size = 0
            return count, size, db_size

        def ready(future):
            self.counting = False
            if future.exception():
                disk.set_text('Unavailable')
                index.set_text('Unavailable')
                disk.set_tooltip_text(str(future.exception()))
            else:
                count, size, db_size = future.result()
                unit = 'file' if count == 1 else 'files'
                disk.set_text(f'{size_label(size)} · {count:,} {unit}')
                index.set_text(size_label(db_size))

        self.viewer.submit(measure, ready, interactive=False)


class Places(Gtk.Box):
    def __init__(self, viewer):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.viewer = viewer
        self.cancel = None
        self.scope = None
        self.matches = None
        self.refresh_again = False
        self.model = Gtk.ListStore(str, str, str, str, str)
        self.tree = Gtk.TreeView(model=self.model, headers_visible=False, activate_on_single_click=True)
        self.tree.get_accessible().set_name(f'Top {images.PLACES_LIMIT} places')
        self.tree.connect('row-activated', self.activate)
        title = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END, xpad=6, ypad=5)
        count = Gtk.CellRendererText(xalign=1, scale=.88, xpad=6)
        column = Gtk.TreeViewColumn('Place')
        column.pack_start(title, True)
        column.add_attribute(title, 'markup', 3)
        column.pack_end(count, False)
        column.add_attribute(count, 'text', 4)
        self.tree.append_column(column)
        self.tree.connect('style-updated', lambda tree: count.set_property('foreground',
            '#b5a4ff' if tree.get_style_context().get_color(Gtk.StateFlags.NORMAL).red > .5 else '#7660bc'))
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.tree)
        self.pack_start(scroll, True, True, 0)
        self.note = Gtk.Label(xalign=0, wrap=True, max_width_chars=24, margin_start=6)
        self.note.get_style_context().add_class('dim-label')
        self.add(self.note)
        self.action = Gtk.Button(no_show_all=True)
        self.action.connect('clicked', self.perform)
        self.add(self.action)
        self.connect('map', lambda *_: self.refresh())
        self.connect('unmap', lambda *_: self.stop())

    def stop(self):
        self.refresh_again = False
        self.action.set_sensitive(True)
        if self.cancel:
            self.cancel.set()
            self.cancel = None

    def perform(self, *_):
        if self.cancel:
            self.stop()
            self.refresh()
        elif not geography.DATABASE.is_file():
            offline_locations(self.viewer, self.viewer)
        elif self.viewer.place:
            self.viewer.open(self.viewer.folder, query=self.viewer.place[1])
        else:
            self.refresh(scan=True)

    def activate(self, tree, row, column):
        key, city, country = self.model[row][:3]
        viewer = self.viewer
        base = viewer.place[1] if viewer.place else viewer.query
        if viewer.place and viewer.place[0] == key:
            viewer.open(viewer.folder, query=base)
            return
        label = f'{city}, {country}'
        viewer.open(viewer.folder, query=f'{base} {label}' if base else label, place=(key, base))

    def refresh(self, scan=False, *, progressive=False):
        viewer = self.viewer
        if viewer.closed or viewer.busy or not viewer.folder or not self.get_mapped():
            return
        if progressive and self.cancel:
            # Never interrupt an explicit scan. Coalesce updates while SQLite is busy.
            self.refresh_again = True
            return
        self.stop()
        folder = viewer.folder
        scope = (folder, viewer.place[1] if viewer.place else viewer.query, viewer.sphere_filter)
        if not progressive and viewer.place and self.scope == scope and len(self.model) and geography.DATABASE.is_file():
            # Keep the other ranked places available when switching between cities.
            for row in self.model:
                if row[0] == viewer.place[0]:
                    self.tree.get_selection().select_path(row.path)
                    break
            self.note.set_text(f'Top {images.PLACES_LIMIT} · {folder.name}')
            self.action.set_label('All places')
            self.action.show()
            return
        if not progressive:
            self.model.clear()
        if not viewer.place or scope != self.scope:
            self.matches = viewer.items if viewer.query or viewer.sphere_filter else None
        self.scope = scope
        if not geography.DATABASE.is_file():
            self.note.set_text('Install offline locations to see nearby cities and towns.')
            self.action.set_label('Offline locations…')
            self.action.show()
            return
        matches = self.matches
        if not progressive:
            self.note.set_text('Reading GPS tags…' if scan else 'Finding places…')
            self.action.set_label('Stop scan')
            self.action.set_visible(scan)
        self.action.set_sensitive(not progressive)
        cancel = self.cancel = Event()

        def ready(future):
            if cancel.is_set():
                return
            self.cancel = None
            self.action.set_sensitive(True)
            if self.refresh_again:
                self.refresh(progressive=True)
                return
            if future.exception() or future.result() is None:
                if not progressive:
                    self.action.hide()
                    self.note.set_text('Could not read places.')
                return
            self.action.hide()
            rows, missing = future.result()
            # Keep the existing model and scroll offset stable while ranks change.
            for i, (key, city, country, count) in enumerate(rows):
                markup = GLib.markup_escape_text(city) + '\n<small>' + GLib.markup_escape_text(country) + '</small>'
                values = (key, city, country, markup, f'({count:,})')
                if i < len(self.model):
                    self.model[i] = values
                else:
                    self.model.append(values)
            while len(self.model) > len(rows):
                self.model.remove(self.model[len(rows)].iter)
            if missing:
                self.note.set_text(f'{missing:,} photos not checked for GPS.')
                self.action.set_label('Scan for places')
                self.action.show()
            else:
                self.note.set_text(f'Top {images.PLACES_LIMIT} · {folder.name}' if rows else 'No matching places found.')
            if viewer.place:
                self.tree.get_selection().unselect_all()
                self.action.set_label('All places')
                self.action.show()
                for row in self.model:
                    if row[0] == viewer.place[0]:
                        self.tree.get_selection().select_path(row.path)
                        break

        viewer.submit(lambda: images.top_places(folder, matches, cancel, scan, cache_only=progressive),
                      ready, interactive=not progressive)


class Sidebar(Gtk.Stack):
    def __init__(self, viewer):
        super().__init__()
        self.viewer = viewer
        # The rail sits outside the paned widget so collapsing the tree also
        # hides its divider without changing the user's preferred tree width.
        self.rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.rail.get_style_context().add_class('sidebar-tabs')
        self.tabs = {}
        self.collapsed = False
        self.counts = {}
        self.folder_bookmarks = set()
        self.filtered_counts = None
        self.count_timer = self.count_cancel = None
        self.saved = self.make_tree('Bookmarks')
        self.saved.set_model(Gtk.TreeStore(str, str))
        self.tree = self.make_tree('Folders')
        self.places = Places(viewer)
        for name, tree, icon in [('Folders', self.tree, 'folder-symbolic'),
                                 ('Bookmarks', self.saved, 'user-bookmarks-symbolic'),
                                 ('Places', self.places, 'mark-location-symbolic')]:
            tab = Gtk.ToggleButton(tooltip_text=name, focus_on_click=False)
            tab.add(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
            tab.get_accessible().set_name(name)
            self.rail.pack_start(tab, False, False, 0)
            self.tabs[name] = tab
            tab.connect('toggled', self.switch_tab, name)
            section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            section.pack_start(Gtk.Label(label=name, xalign=0, margin_start=6, margin_top=6), False, False, 0)
            if tree == self.places:
                section.pack_start(tree, True, True, 0)
            else:
                scroll = Gtk.ScrolledWindow()
                scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
                scroll.add(tree)
                section.pack_start(scroll, True, True, 0)
            self.add_named(section, name)
        self.bookmarks()
        self.connect('map', lambda *_: self.schedule_counts())
        self.connect('unmap', lambda *_: self.stop_counts())

    def switch_tab(self, button, name):
        if not button.get_active() and name != self.get_visible_child_name():
            return  # Deselected by the other tab.
        self.collapsed = not button.get_active()
        self.set_visible_child_name(name)
        for key, tab in self.tabs.items():
            if key != name:
                tab.set_active(False)
        self.show_sidebar()

    def show_sidebar(self):
        visible = self.viewer.side_visible and not self.viewer.full
        self.rail.set_visible(visible)
        self.set_visible(visible and not self.collapsed)

    def stop_counts(self):
        self.places.stop()
        if self.count_timer:
            GLib.source_remove(self.count_timer)
            self.count_timer = None
        if self.count_cancel:
            self.count_cancel.set()
            self.count_cancel = None

    def schedule_counts(self):
        if (self.viewer.closed or self.viewer.busy or not self.get_mapped() or self.filtered_counts is not None
                or self.count_timer or self.count_cancel or not self.viewer.folder):
            return
        self.count_timer = GLib.timeout_add(500, self.count_next)

    def count_next(self):
        self.count_timer = None
        roots = [self.viewer.folder_root, *self.viewer.saved]
        root = next((p for p in roots if p and p not in self.counts), None)
        if not root:
            return
        cancel = self.count_cancel = Event()

        def ready(future):
            if cancel.is_set():
                return
            self.count_cancel = None
            # Remember inaccessible paths and individual photo bookmarks too.
            self.counts[root] = None
            if not future.exception():
                self.counts.update(future.result())
            self.redraw_counts()
            self.schedule_counts()

        self.viewer.submit(lambda: images.directory_counts(root, cancel), ready)

    def redraw_counts(self):
        for tree in (self.saved, self.tree):
            tree.get_column(0).queue_resize()
            tree.queue_draw()

    def show_counts(self, matches=None):
        self.filtered_counts = matches
        self.redraw_counts()
        self.schedule_counts()

    def make_tree(self, name):
        tree = Gtk.TreeView(headers_visible=False, activate_on_single_click=True)
        tree.get_accessible().set_name(name)
        renderer = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.MIDDLE)
        count = Gtk.CellRendererText(xalign=1, scale=.88, xpad=5)
        column = Gtk.TreeViewColumn(name)
        column.pack_start(renderer, True)
        column.add_attribute(renderer, 'text', 0)
        column.pack_end(count, False)

        def render(col, cell, model, node, data):
            path = model[node][1]
            filtered = self.filtered_counts is not None
            counts = self.filtered_counts if filtered else self.counts
            value = counts.get(Path(path)) if path else None
            selected = tree.get_selection().iter_is_selected(node)
            renderer.set_property('sensitive', not (filtered and path and not value and not selected))
            count.set_property('text', f'({value:,})' if value else '')
            if selected:
                count.set_property('foreground-set', False)
            elif value:
                color = tree.get_style_context().get_color(Gtk.StateFlags.NORMAL)
                count.set_property('foreground', '#b5a4ff' if color.red > .5 else '#7660bc')

        column.set_cell_data_func(count, render, None)
        tree.append_column(column)
        tree.set_tooltip_column(1)
        tree.connect('row-expanded', self.expand)
        tree.connect('row-activated', self.activate)
        tree.connect('button-press-event', self.context_menu)
        tree.connect('popup-menu', self.context_menu)
        return tree

    def bookmarks(self):
        model = self.saved.get_model()
        if not self.viewer.saved:
            model.clear()
            model.append(None, ['Ctrl+D to save a photo', ''])
            return
        # Preserve existing expanded bookmarks when another one is added.
        keep = set(map(str, self.viewer.saved))
        for row in list(model):
            if row[1] not in keep:
                model.remove(row.iter)
        existing = {row[1] for row in model}
        self.add_folders(model, None, [p for p in self.viewer.saved if str(p) not in existing])
        for row in model:
            path = Path(row[1])
            row[0] = self.viewer.bookmark_names.get(path) or path.name or '/'

    def add_folders(self, model, parent, paths):
        # A GTK expander appears as soon as a row has a child. Don't insert
        # the lazy-load placeholder until the directory actually has one.
        nodes = [(model.append(parent, [p.name or '/', str(p)]), p) for p in paths]
        self.check_branches(model, nodes)

    def check_branches(self, model, nodes):
        tree = self.saved if model == self.saved.get_model() else self.tree

        def probe(start):
            batch = nodes[start:start + 16]
            if not batch or self.viewer.closed or model != tree.get_model():
                return

            def ready(future):
                if model != tree.get_model():
                    return
                for (node, path), (has_children, directory) in zip(batch, future.result()):
                    if not model.iter_is_valid(node):
                        continue
                    if directory:
                        self.folder_bookmarks.add(path)
                    first = model.iter_children(node)
                    if has_children and not first:
                        model.append(node, ['Loading…', ''])
                    elif not has_children and first:
                        while model.remove(first):
                            pass
                probe(start + len(batch))

            saved = tree == self.saved

            def inspect():
                return [(images.has_subfolders(p, self.viewer.shutdown), saved and p.is_dir())
                        for _, p in batch]

            self.viewer.submit(inspect, ready)

        probe(0)

    def sync_children(self, model, node, children, recheck=False):
        rows = list(model[node].iterchildren())
        if [row[1] for row in rows] == list(map(str, children)):
            if recheck:
                self.check_branches(model, [(row.iter, path) for row, path in zip(rows, children)])
            return
        tree = self.saved if model == self.saved.get_model() else self.tree
        expanded = tree.row_expanded(model.get_path(node))
        for row in rows:
            model.remove(row.iter)
        self.add_folders(model, node, children)
        if expanded:
            tree.expand_row(model.get_path(node), False)

    def select_bookmark(self, root, folder, children, recheck):
        model = self.saved.get_model()
        row = next((r for r in model if r[1] == str(root)), None)
        if row is None:
            return  # The bookmark was removed while browsing it.
        if folder.is_relative_to(root):
            # Follow only this bookmark's branch, even for nested bookmarks.
            path = root
            for name in folder.relative_to(root).parts:
                path /= name
                child = next((r for r in row.iterchildren() if r[1] == str(path)), None)
                if child is None:
                    return
                self.saved.expand_row(row.path, False)
                row = child
            self.sync_children(model, row.iter, children, recheck)
        # An individual image bookmark remains a leaf.
        if not self.saved.get_selection().path_is_selected(row.path):
            self.saved.set_cursor(row.path)

    def folders(self, folder, children, recheck=False, new_root=False):
        # A tree click already selected the right row. Keep its expansion,
        # siblings and scroll position instead of re-rooting at that folder.
        selection = self.tree.get_selection()
        model, current = selection.get_selected()
        if model is not None and not new_root:
            target = str(folder)
            if current is not None and model[current][1] == target:
                self.sync_children(model, current, children, recheck)
                return

            # A folder tile or Backspace can also target a loaded row.
            matches = []

            def find(store, path, node):
                if store[node][1] == target:
                    matches.append(path.copy())
                    return True
                return False

            model.foreach(find)
            if matches:
                path = matches[0]
                parent = path.copy()
                if parent.get_depth() > 1:
                    parent.up()
                    self.tree.expand_to_path(parent)
                self.tree.set_cursor(path)
                self.sync_children(model, model.get_iter(path), children)
                return

        model = Gtk.TreeStore(str, str)
        self.tree.set_model(model)
        current = model.append(None, [folder.name or '/', str(folder)])
        self.add_folders(model, current, children)
        self.tree.get_selection().select_iter(current)
        self.tree.expand_row(model.get_path(current), False)

    def expand(self, tree, node, treepath):
        model = tree.get_model()
        first = model.iter_children(node)
        if not first or model[first][0] != 'Loading…' or model[first][1]:
            return
        model[first][0] = 'Reading…'
        folder = Path(model[node][1])

        def ready(future):
            if model != tree.get_model() or not model.iter_is_valid(first):
                return
            if future.exception():
                model.remove(first)
                return
            self.add_folders(model, node, future.result())
            model.remove(first)

        self.viewer.submit(lambda: images.subdirectories(folder, cancelled=self.viewer.shutdown), ready)

    def activate(self, tree, row, column):
        path = tree.get_model()[row][1]
        if path:
            if tree == self.saved:
                root = Path(tree.get_model()[row.get_indices()[0]][1])
                self.viewer.open_branch(Path(path), bookmark_root=root)
            else:
                self.viewer.open_branch(Path(path), from_folders=True)

    def context_menu(self, tree, event=None):
        if event:
            if event.button != 3 or event.type != Gdk.EventType.BUTTON_PRESS:
                return False
            hit = tree.get_path_at_pos(int(event.x), int(event.y))
            if not hit:
                return False
            row = hit[0]
        else:
            row = tree.get_cursor()[0]
        if row is not None:
            path = tree.get_model()[row][1]
            if path:
                if tree == self.saved and row.get_depth() == 1:
                    path = Path(path)
                    entries = [('Open bookmark', lambda: self.viewer.open_branch(path, bookmark_root=path)),
                               ('Rename bookmark…', lambda: self.viewer.rename_bookmark(path))]
                    if path in self.folder_bookmarks or path in self.viewer.indexed:
                        mark = '✓  ' if path in self.viewer.indexed else '     '
                        entries.extend([None, (mark + 'Index in background', lambda: self.viewer.toggle_index(path)),
                                        ('Index now', lambda: self.viewer.indexer.enqueue(path, now=True)),
                                        ('Rebuild index', lambda: self.viewer.indexer.enqueue(path, now=True, rebuild=True)),
                                        None])
                    entries.extend([('Copy path', lambda: self.viewer.copy_path(path)),
                                    ('Remove bookmark', lambda: self.viewer.toggle(path))])
                    self.viewer.popup(tree, entries, event)
                else:
                    self.viewer.folder_menu(Path(path), event, lambda: self.activate(tree, row, None))
                return True
        return False


def confirm_removal(viewer, items, permanent=False, skipped=0):
    action = 'Delete Permanently' if permanent else 'Move to Trash'
    title = 'Trash unavailable' if permanent else action
    dialog = Gtk.Dialog(title=title, transient_for=viewer, modal=True, destroy_with_parent=True)
    cancel = dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
    accept = dialog.add_button(action, Gtk.ResponseType.OK)
    dialog.set_default_response(Gtk.ResponseType.CANCEL)
    box = dialog.get_content_area()
    box.set_border_width(14)
    box.set_spacing(10)
    what = f'“{items[0][0].name}”' if len(items) == 1 else f'{len(items)} images'
    if permanent:
        accept.get_style_context().add_class('destructive-action')
        subject = 'this file' if len(items) == 1 else 'these files'
        text = f'Trash is unavailable for {what}.\n\nPermanently delete {subject}? This cannot be undone.'
    else:
        text = f'Move {what} to Trash?'
        if skipped:
            other = 'one other file' if skipped == 1 else f'{skipped} other files'
            text += f'\n\nTrash is unavailable for {other}. You will be asked separately.'
    box.add(Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=50))
    if permanent:
        # Show the exact paths, especially for recursive searches and mixed mounts.
        scroll = Gtk.ScrolledWindow(max_content_height=120, propagate_natural_height=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(Gtk.Label(label='\n'.join(str(item[0]) for item in items), xalign=0, selectable=True,
                             max_width_chars=50, wrap=True, wrap_mode=Pango.WrapMode.CHAR))
        box.add(scroll)
    dialog.show_all()
    cancel.grab_focus()
    try:
        return dialog.run() == Gtk.ResponseType.OK
    finally:
        dialog.destroy()


class BackgroundControls(Gtk.Box):
    def __init__(self, viewer):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.viewer = viewer
        self.options = (viewer.preview_background or viewer.background).copy()
        self.mode = Gtk.ComboBoxText()
        for key, name in background.MODES.items():
            self.mode.append(key, name)
        self.mode.set_active_id(self.options['mode'])
        row = Gtk.Box(spacing=12)
        row.pack_start(Gtk.Label(label='Photo background', xalign=0, mnemonic_widget=self.mode), True, True, 0)
        row.add(self.mode)
        self.add(row)

        self.palette = Gtk.Box(spacing=5)
        self.swatches = {}
        for name, value in background.COLORS.items():
            button = Gtk.Button(tooltip_text=name)
            button.get_accessible().set_name(name)
            style = Gtk.CssProvider()
            style.load_from_data(('button {min-width: 24px; min-height: 24px; padding: 0; border-radius: 6px;'
                                  f'background: {value}; border: 1px solid alpha(@theme_fg_color,.3);}}'
                                  'button:hover {border-color: #7965ef;}'
                                  'button.active {box-shadow: inset 0 0 0 2px #7965ef;}').encode())
            button.get_style_context().add_provider(style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            button.connect('clicked', lambda _, color=value: self.choose(color))
            self.palette.add(button)
            self.swatches[value] = button
        self.custom = Gtk.ColorButton(title='Photo background', tooltip_text='Custom color', use_alpha=False)
        self.custom.connect('color-set', self.custom_color)
        self.palette.pack_end(self.custom, False, False, 0)
        self.add(self.palette)

        self.adjustments = Gtk.Grid(column_spacing=12)
        for row, key in enumerate(('brightness', 'diffusion')):
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
            scale.set_value(self.options[key])
            scale.set_value_pos(Gtk.PositionType.RIGHT)
            scale.set_hexpand(True)
            scale.connect('format-value', lambda _, value: f'{value:.0f}%')
            scale.connect('value-changed', self.adjust, key)
            self.adjustments.attach(Gtk.Label(label=key.title(), xalign=0, mnemonic_widget=scale), 0, row, 1, 1)
            self.adjustments.attach(scale, 1, row, 1, 1)
        self.add(self.adjustments)
        self.mode.connect('changed', self.changed)
        self.show_all()
        self.palette.set_no_show_all(True)
        self.adjustments.set_no_show_all(True)
        self.changed()

    def custom_color(self, button):
        color = button.get_rgba()
        self.choose('#' + ''.join(f'{round(c * 255):02x}' for c in (color.red, color.green, color.blue)))

    def choose(self, value):
        self.options['color'] = value
        self.changed()

    def adjust(self, scale, key):
        self.options[key] = round(scale.get_value())
        self.viewer.canvas.queue_draw()

    def changed(self, *_):
        mode = self.options['mode'] = self.mode.get_active_id()
        self.palette.set_visible(mode == 'solid')
        self.adjustments.set_visible(mode in ('ambient', 'blur'))
        if mode == 'solid':
            color = Gdk.RGBA()
            color.parse(self.options['color'])
            self.custom.set_rgba(color)
            for value, button in self.swatches.items():
                style = button.get_style_context()
                (style.add_class if value == self.options['color'] else style.remove_class)('active')
        self.viewer.preview_background = self.options
        self.viewer.canvas.queue_draw()


def offline_locations(viewer, parent):
    dialog = Gtk.Dialog(title='Offline locations', transient_for=parent, modal=True, destroy_with_parent=True)
    close = dialog.add_button('Close', Gtk.ResponseType.CLOSE)
    box = dialog.get_content_area()
    box.set_border_width(14)
    box.set_spacing(10)
    status = Gtk.Label(xalign=0, wrap=True, max_width_chars=50)
    box.add(status)
    progress = Gtk.ProgressBar(no_show_all=True, show_text=True)
    box.add(progress)
    box.add(Gtk.Label(label='Download worldwide cities and borders (about 24 MB). '
                            'Your photos and GPS coordinates stay on this computer.',
                      xalign=0, wrap=True, max_width_chars=50))
    actions = Gtk.Box(spacing=8)
    install = Gtk.Button()
    remove = Gtk.Button(label='Remove database…')
    actions.add(install)
    actions.add(remove)
    box.add(actions)
    locations = Gtk.CheckButton(label='Include locations in normal searches', active=viewer.locations)
    indexing = Gtk.CheckButton(label='Resolve locations during background indexing', active=viewer.index_locations)
    box.add(locations)
    box.add(indexing)
    tip = Gtk.Label(label='Try Rome, Италия май 2026 or gps:yes.\nCities are approximate. Data: GeoNames (CC BY 4.0)\nand Natural Earth (public domain).', xalign=0)
    tip.get_style_context().add_class('dim-label')
    box.add(tip)
    cancel = Event()
    running = changed = False
    pulse_timer = None

    def update():
        present = geography.DATABASE.is_file()
        status.set_text('Installed · ' + size_label(geography.DATABASE.stat().st_size) if present else 'Not installed')
        install.set_label('Update database' if present else 'Download and install')
        actions.set_sensitive(True)
        remove.set_visible(present)
        close.set_label('Close')

    def pulse():
        if progress.get_fraction() == 0:
            progress.pulse()
        return True

    def report(message, received=0, total=0):
        def display():
            if running and not cancel.is_set() and dialog.get_visible():
                status.set_text(message)
                if total:
                    fraction = min(1, received / total)
                    progress.set_fraction(fraction)
                    progress.set_text(f'{size_label(received)} / {size_label(total)} · {fraction:.0%}')
                else:
                    progress.set_fraction(0)
                    progress.set_text(size_label(received) if received else '')
        GLib.idle_add(display)

    def finished(future):
        nonlocal running, changed, pulse_timer
        running = False
        GLib.source_remove(pulse_timer)
        pulse_timer = None
        if not dialog.get_visible():
            return
        progress.hide()
        update()
        error = future.exception()
        if not error:
            changed = True
        elif not isinstance(error, CancelledError):
            status.set_text(f'Installation failed: {error}')

    def download(_):
        nonlocal running, pulse_timer
        running = True
        cancel.clear()
        actions.set_sensitive(False)
        close.set_label('Cancel download')
        status.set_text('Connecting…')
        progress.set_fraction(0)
        progress.set_text('')
        progress.show()
        pulse_timer = GLib.timeout_add(100, pulse)
        viewer.submit(lambda: geography.install(cancel, report), finished)

    def delete(_):
        nonlocal changed
        confirm = Gtk.MessageDialog(transient_for=dialog, modal=True, text='Remove the offline location database?')
        confirm.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Remove', Gtk.ResponseType.OK)
        confirm.set_default_response(Gtk.ResponseType.CANCEL)
        response = confirm.run()
        confirm.destroy()
        if response == Gtk.ResponseType.OK:
            try:
                geography.DATABASE.unlink(missing_ok=True)
                changed = True
                update()
            except OSError as exc:
                status.set_text(str(exc))

    install.connect('clicked', download)
    remove.connect('clicked', delete)
    dialog.show_all()
    update()
    while True:
        dialog.run()
        if not running or viewer.closed:
            break
        cancel.set()
        status.set_text('Cancelling…')
    cancel.set()
    if pulse_timer:
        GLib.source_remove(pulse_timer)
    options = dict(locations=locations.get_active(), index_locations=indexing.get_active())
    dialog.destroy()
    if viewer.closed:
        return
    if options != dict(locations=viewer.locations, index_locations=viewer.index_locations):
        changed = viewer.set_preferences(**options) or changed
    if changed:
        viewer.indexer.refresh_locations()
        viewer.side.places.scope = None
        if viewer.query:
            viewer.refresh(recheck=False)
        else:
            viewer.update_status()
            viewer.side.places.refresh()


def preferences(viewer, missing=False):
    dialog = Gtk.Dialog(title='Preferences', transient_for=viewer, modal=True,
                        destroy_with_parent=True)
    dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
    save = dialog.add_button('Save and open' if missing else 'Save', Gtk.ResponseType.OK)
    save.get_style_context().add_class('suggested-action')
    dialog.set_default_response(Gtk.ResponseType.OK)
    box = dialog.get_content_area()
    box.set_border_width(12)
    box.set_spacing(8)
    wheel = Gtk.ComboBoxText()
    wheel.append('zoom', 'Zoom')
    wheel.append('browse', 'Browse images')
    wheel.set_active_id(viewer.wheel)
    wheel_row = Gtk.Box(spacing=12)
    label = Gtk.Label(label='Mouse wheel over photo', xalign=0)
    label.set_mnemonic_widget(wheel)
    wheel_row.pack_start(label, True, True, 0)
    wheel_row.add(wheel)
    box.add(wheel_row)
    tip = Gtk.Label(label='Ctrl+wheel temporarily switches to the other action.', xalign=0)
    tip.get_style_context().add_class('dim-label')
    box.add(tip)
    auto_sphere = Gtk.CheckButton(label='Open tagged Photo Spheres in 360° view', active=viewer.auto_sphere)
    box.add(auto_sphere)
    previous = viewer.preview_background
    backgrounds = BackgroundControls(viewer)
    box.add(backgrounds)
    places = Gtk.Button(label='Offline locations…', halign=Gtk.Align.START)
    places.connect('clicked', lambda _: offline_locations(viewer, dialog))
    box.add(places)
    box.add(Gtk.Separator(margin_top=4, margin_bottom=4))
    entry = Gtk.Entry(text=viewer.editor_path, placeholder_text='Automatic', width_chars=36,
                      activates_default=True)
    label = Gtk.Label(label='Image editor executable or command on PATH', xalign=0)
    label.set_mnemonic_widget(entry)
    box.add(label)
    row = Gtk.Box(spacing=6)
    row.pack_start(entry, True, True, 0)
    browse = Gtk.Button(label='Browse…')
    row.add(browse)
    box.add(row)
    auto = images.find_editor() or 'No image editor found'
    hint = Gtk.Label(label=f'Leave empty for automatic detection.\nAutomatic: {auto}', xalign=0,
                     max_width_chars=52, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
    hint.get_style_context().add_class('dim-label')
    box.add(hint)
    error = Gtk.Label(label='Editor not found. Choose an executable.', xalign=0)
    error.get_style_context().add_class('error')
    box.add(error)

    def choose(_):
        picker = Gtk.FileChooserDialog(title='Choose image editor', transient_for=dialog,
                                       action=Gtk.FileChooserAction.OPEN)
        picker.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Choose', Gtk.ResponseType.OK)
        current = images.find_editor(entry.get_text().strip())
        if current:
            picker.set_filename(current)
        if picker.run() == Gtk.ResponseType.OK and picker.get_filename():
            entry.set_text(picker.get_filename())
        picker.destroy()

    browse.connect('clicked', choose)
    entry.connect('changed', lambda _: error.hide())
    dialog.show_all()
    error.set_visible(missing)
    try:
        while dialog.run() == Gtk.ResponseType.OK:
            preferred = entry.get_text().strip()
            if (preferred or missing) and not images.find_editor(preferred):
                error.show()
                entry.grab_focus()
            elif viewer.set_preferences(editor=preferred, wheel=wheel.get_active_id(),
                                        auto_sphere=auto_sphere.get_active(), background=backgrounds.options):
                return True
        return False
    finally:
        if viewer.preview_background is backgrounds.options:
            viewer.preview_background = previous
            viewer.canvas.queue_draw()
        dialog.destroy()


def edit_image(viewer, crop=False):
    item = viewer.items[viewer.index]
    path = item[0]
    dialog = Gtk.Dialog(title='Crop' if crop else 'Rotate', transient_for=viewer, modal=True, destroy_with_parent=True)
    dialog.add_button('Cancel', Gtk.ResponseType.CANCEL)
    replace = dialog.add_button('Replace original', Gtk.ResponseType.APPLY)
    replace.get_style_context().add_class('destructive-action')
    copy = dialog.add_button('Save copy', Gtk.ResponseType.OK)
    copy.get_style_context().add_class('suggested-action')
    box = dialog.get_content_area()
    box.set_spacing(8)
    box.set_border_width(12)
    box.add(Gtk.Label(label=path.name, ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=42))
    if crop:
        picture = CropArea(lambda: show())
        area = viewer.get_display().get_monitor_at_window(viewer.get_window()).get_workarea()
        dialog.set_default_size(min(850, int(area.width * .86)), min(700, int(area.height * .86)))
    else:
        picture = Gtk.Image()
        picture.set_size_request(340, 220)
    box.pack_start(picture, True, True, 0)
    controls = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
    angle = Gtk.Label(width_chars=6)
    if crop:
        controls.add(Gtk.Label(label='Drag to select or resize'))
        controls.add(angle)
        reset = Gtk.Button(label='Reset')
        reset.connect('clicked', lambda _: picture.reset())
        controls.add(reset)
    else:
        left, right = Gtk.Button(label='↶  Left'), Gtk.Button(label='Right  ↷')
        controls.add(left)
        controls.add(angle)
        controls.add(right)
        left.connect('clicked', lambda _: show(-1))
        right.connect('clicked', lambda _: show(1))
    box.add(controls)
    note = Gtk.Label(label='Loading preview…', wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                     max_width_chars=48, xalign=0)
    box.add(note)
    turns = 1
    preview = None

    def show(delta=0):
        nonlocal turns
        if crop:
            valid = False
            if picture.box:
                x, y, r, b = picture.box
                angle.set_text(f'{r - x} × {b - y} px')
                valid = (r - x, b - y) != (picture.width, picture.height)
        else:
            turns = (turns + delta) % 4
            angle.set_text(f'{90 * turns}°')
            valid = bool(preview and turns)
        copy.set_sensitive(valid)
        replace.set_sensitive(valid)
        controls.set_sensitive(bool(preview))
        if preview and not crop:
            picture.set_from_pixbuf(preview.rotate_simple(GdkPixbuf.PixbufRotation((-90 * turns) % 360)))

    def ready(future):
        nonlocal preview
        if not dialog.get_visible():
            return
        if future.exception():
            note.set_text(str(future.exception()))
            return
        size, (w, h, data) = future.result()
        preview = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB,
                                                 True, 8, w, h, w * 4)
        name = images.cropped_path(path) if crop else images.rotated_path(path)
        note.set_text(f'Copy: {name.name}\nReplacing overwrites the original. '
                      'JPEGs are re-encoded and some metadata may be lost.')
        if crop:
            picture.set_preview(preview, size)
        show()

    show()
    dialog.show_all()
    bounds = (1500, 1000) if crop else (220, 220)
    viewer.submit(lambda: (images.dimensions(path), images.decode(item, bounds)), ready)
    response = dialog.run()
    if response not in (Gtk.ResponseType.OK, Gtk.ResponseType.APPLY):
        dialog.destroy()
        return
    dialog.set_sensitive(False)
    dialog.set_deletable(False)
    note.set_text('Saving…')
    viewer.busy = True
    edit = images.save_crop if crop else images.save_rotation
    value = picture.box if crop else turns

    def save():
        target = edit(item, value, response == Gtk.ResponseType.APPLY)
        stat = target.stat()
        return target, stat.st_mtime_ns, stat.st_size, stat.st_ino

    def saved(future):
        viewer.busy = False
        dialog.destroy()
        if future.exception():
            viewer.error(future.exception())
        else:
            viewer.show_edit(future.result())

    viewer.submit(save, saved)


def details(viewer):
    path = viewer.current
    dialog = Gtk.Dialog(title='Image details', transient_for=viewer, modal=True, destroy_with_parent=True)
    dialog.add_button('Close', Gtk.ResponseType.CLOSE)
    area = viewer.get_display().get_monitor_at_window(viewer.get_window()).get_workarea()
    width = min(680, int(area.width * .9))
    max_height = int(area.height * .9)
    dialog.set_default_size(width, min(540, max_height))
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    grid = Gtk.Grid(row_spacing=6, column_spacing=18, margin=16)
    scroll.add(grid)
    dialog.get_content_area().pack_start(scroll, True, True, 0)
    status = Gtk.Label(label='Reading metadata…', wrap=True, xalign=0)
    grid.attach(status, 0, 0, 2, 1)

    def ready(future):
        if not dialog.get_visible():
            return
        if future.exception():
            status.set_text(str(future.exception()))
            return
        status.destroy()
        rows, gps = future.result()
        for i, (name, value) in enumerate(rows):
            label = Gtk.Label(label=name, xalign=0, valign=Gtk.Align.START)
            label.get_style_context().add_class('dim-label')
            grid.attach(label, 0, i, 1, 1)
            grid.attach(Gtk.Label(label=value, selectable=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                  max_width_chars=64, xalign=0, hexpand=True), 1, i, 1, 1)
        if gps and not geography.DATABASE.is_file():
            grid.attach(Gtk.Label(label='For place names, install Offline locations in Preferences.',
                                  wrap=True, max_width_chars=42, xalign=0), 0, len(rows), 2, 1)
        grid.show_all()
        # Metadata arrives after the dialog opens. Grow for wrapped values,
        # keeping the scrollbar as a fallback on short displays.
        w, h = dialog.get_size()
        content = grid.get_preferred_height_for_width(scroll.get_allocated_width()).natural_height
        needed = content + h - scroll.get_allocated_height()
        if h < min(needed, max_height):
            dialog.resize(w, min(needed, max_height))

    viewer.submit(lambda: images.details(path), ready)
    dialog.show_all()
    dialog.run()
    dialog.destroy()
