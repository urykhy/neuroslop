"""GTK/X11 panel and background rendering."""

import logging
import re
import signal
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

from integrations import (DEFAULT_GPU_TEMP_MAX_C, DiskActivity, DiskTemperature, MailCounts, Weather, WeatherRow,
                          disk_utilization_rows, gpu, hardware, mail, temporary_weather_cache, vram_processes)
from weather_icons import weather_icon_pixbuf
from linux_stats import LinuxStats, Meter, NetworkRow, ProcessUsage, format_rate

ORDER = ('Weather', 'Audacious', 'Kernel', 'Temperature', 'NVIDIA', 'CPU', 'Memory',
         'Free space', 'Drive temperatures', 'Disk utilization', 'Network', 'Mail', 'Clock')
HEADINGS = {'NVIDIA': 'GPU', 'Drive temperatures': 'Disk Temp',
            'Disk utilization': 'Utilization', 'Temperature': 'Nvidia', 'Free space': 'Space used', 'Clock': 'Today'}
COMPACT_SECTIONS = {'Mail', 'Disk utilization'}
SECTION_GAP = 14
PROCESS_HOVERS = {'CPU': (('Load ', 'CPU'),), 'Memory': (('RAM ', 'RAM'), ('ZRAM swap ', 'Swap')),
                  'NVIDIA': (('VRAM ', 'VRAM'),)}
PROCESS_UNITS = {'CPU': 'CPU %', 'RAM': 'RSS (MiB)', 'Swap': 'All swap (MiB)', 'VRAM': 'VRAM (MiB)'}
# Dark edges and a translucent center, painted at the panel's actual height.
PANEL_GRADIENT = ((0, 1.0), (18, 0.84), (37, 0.63), (51, 0.59), (69, 0.66), (84, 0.78), (100, 0.97))


def panel_gradient(opacity):
    if not opacity:
        return None
    stops = ', '.join(f'rgba(0, 0, 0, {opacity * alpha:.3f}) {position}%'
                      for position, alpha in PANEL_GRADIENT)
    return f'linear-gradient(to bottom, {stops})'

DEMO = {
    'Weather': [WeatherRow(('Now', 'Clear', '6°C', '4°C', '0.1 mm'), 'weather-clear-symbolic'),
                WeatherRow(('Today', 'Partly cloudy', '2…8°C', '0…6°C', '0.2 mm'), 'weather-few-clouds-symbolic'),
                WeatherRow(('Tomorrow', 'Rain', '1…7°C', '-2…4°C', '2.4 mm'), 'weather-showers-symbolic')],
    'Audacious': ['Playing', 'Example artist — Example track', Meter('1:26 / 4:32', 32, utilization=False)],
    'Kernel': ['6.12', 'Up 3d 5h', Meter('Load 0.41/0.72/0.60', 10.25)],
    'CPU': [Meter('Load 8%', 8), Meter('Temp 51°C', 51)],
    'CPU sensors': ['CPU fan: 550 rpm', 'CHA fan: 780 rpm'],
    'Temperature': [Meter('Load 78%', 78), Meter('Temp 49°C', 4900 / DEFAULT_GPU_TEMP_MAX_C), Meter('Fan 46%', 46)],
    'NVIDIA': [Meter('VRAM 21%', 21),
               Meter('Core 1500 MHz', 100 * 1500 / 1800), Meter('Mem 3800 MHz', 100 * 3800 / 4000)],
    'Memory': [Meter('RAM 19%', 19), Meter('Swap file 8%', 8),
               Meter('ZRAM swap 24%', 24), Meter('ZRAM cache 34%', 34)],
    'Free space': [Meter('/: 118 GiB free', 34), Meter('/u01: LOW 7.3 GiB', 97, True),
                   Meter('/u02: 415 GiB free', 58), ('/u03: not mounted', True)],
    'Disk busy': {'259:0': 11, '8:0': 78, '8:16': 4},
    'Drive temperatures': [DiskTemperature('Samsung 980', 39, ('259:0',)),
                           DiskTemperature('Samsung 850', 34, ('8:0',)), DiskTemperature('WD40EZRZ', 28, ('8:16',))],
    'Network': [NetworkRow('WiFi', (86.1 * 1024, 1.6 * 1024)),
                NetworkRow('VPN', (1.2 * 1024**2, 90.3 * 1024))],
    'Mail': [MailCounts(2, 42)],
    'CPU processes': [('firefox', 4, 21.3), ('Xorg', 1, 8.6), ('pipewire', 1, 3.2)],
    'RAM processes': [('firefox', 12, 1512), ('thunderbird', 3, 384), ('Xorg', 1, 136)],
    'Swap processes': [('thunderbird', 2, 128.5), ('firefox', 4, 80), ('Xorg', 1, 24)],
    'VRAM processes': [(1204, 'firefox', 304), (1401, 'Xorg', 121), (1671, 'mpv', 88)],
}


def audacious():
    try:
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = connection.call_sync('org.mpris.MediaPlayer2.audacious', '/org/mpris/MediaPlayer2',
                                     'org.freedesktop.DBus.Properties', 'GetAll',
                                     GLib.Variant('(s)', ('org.mpris.MediaPlayer2.Player',)),
                                     GLib.VariantType.new('(a{sv})'), Gio.DBusCallFlags.NO_AUTO_START, 1500, None)
        player, = reply.unpack()
        metadata = player.get('Metadata', {})
        lines = [player.get('PlaybackStatus', 'Idle')]
        title = metadata.get('xesam:title')
        if title:
            artists = ', '.join(metadata.get('xesam:artist', []))
            lines.append(f'{artists} — {title}' if artists else title)
        length = metadata.get('mpris:length', 0)
        if length > 0:
            def stamp(microseconds):
                seconds = max(0, microseconds) // 1_000_000
                return f'{seconds // 60}:{seconds % 60:02d}'
            position = player.get('Position', 0)
            lines.append(Meter(f'{stamp(position)} / {stamp(length)}', 100 * position / length, utilization=False))
        return {'Audacious': lines}
    except GLib.Error:
        return {'Audacious': ['Not running or MPRIS disabled']}


class Panel:
    def __init__(self, cfg, demo):
        self.cfg = cfg
        self.window = Gtk.Window(title='Flux Dashboard')
        self.window.set_wmclass('flux-dashboard', 'FluxDashboard')
        self.window.set_decorated(False)
        self.window.set_accept_focus(False)
        self.window.set_focus_on_map(False)
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        self.window.set_type_hint(Gdk.WindowTypeHint.DESKTOP)
        self.window.set_keep_below(True)
        self.window.set_gravity(Gdk.Gravity.SOUTH_WEST)
        if cfg['appearance']['sticky']:
            self.window.stick()
        self.window.connect('destroy', Gtk.main_quit)

        screen = self.window.get_screen()
        visual = screen.get_rgba_visual() if screen.is_composited() else None
        if visual:
            self.window.set_visual(visual)
        self.window.set_name('flux-dashboard')
        self.geometry = self.monitor_geometry()
        self.weather_icon_size = 20 if self.geometry.width >= 2560 else 18 if self.geometry.width >= 1920 else 16
        self.art_dir = None
        self.wallpaper_strip = None
        self.wallpaper = self.load_wallpaper()
        artwork = self.prepare_artwork()
        self.art_layer = (f'url("{artwork.as_uri()}")' if artwork
                          else panel_gradient(cfg['appearance']['background_image_opacity']))
        color = Gdk.RGBA()
        if not color.parse(cfg['appearance']['background_color']):
            raise ValueError('appearance.background_color is not a valid color')
        bg = 'transparent' if visual else color.to_string()
        popup_gradient = panel_gradient(cfg['appearance']['background_image_opacity']) or 'none'
        css = Gtk.CssProvider()
        css.load_from_data(f'''
            #flux-dashboard {{ background-color: {bg}; font-family: monospace; font-size: 10pt; }}
            #flux-hover-table {{
                background-color: {bg}; background-image: {popup_gradient};
                border: 1px solid rgba(114, 187, 255, 0.35);
                font-family: monospace; font-size: 10pt;
            }}
            #flux-hover-table label {{ color: #b7d5f1; }}
            #flux-dashboard .panel-section {{ padding: 0 {SECTION_GAP // 2}px; }}
            #flux-dashboard .section-divider {{
                background-image: linear-gradient(to bottom, rgba(114, 187, 255, 0.22),
                                                  transparent 50%, rgba(114, 187, 255, 0.22));
                background-size: 1px 100%; background-repeat: no-repeat; background-position: left top;
            }}
            #flux-dashboard label {{ color: #b7d5f1; }}
            #flux-dashboard .weather-grid label {{ font-family: sans-serif; font-size: 9pt; }}
            #flux-dashboard .weather-grid .weather-precipitation-label {{ font-size: 8pt; }}
            .weather-icon {{ color: #fff; }}
            #flux-dashboard .heading {{ color: #72bbff; font-weight: bold; }}
            #flux-dashboard .compact-heading {{ font-size: 9pt; }}
            #flux-dashboard .clock-time {{ font-size: 20pt; font-weight: bold; }}
            #flux-dashboard .warning {{ color: #ffb774; font-weight: bold; }}
            #flux-dashboard .disk-leader {{
                background-image: linear-gradient(to right, rgba(114, 187, 255, 0.6) 25%, transparent 25%);
                background-size: 5px 1px; background-repeat: repeat-x; background-position: left center;
            }}
            #flux-dashboard progressbar trough {{
                min-height: 5px; background: rgba(100, 150, 195, 0.25); border: none; border-radius: 0;
            }}
            #flux-dashboard progressbar progress {{
                min-height: 5px; background: #409dff; border: none; border-radius: 0;
            }}
            #flux-dashboard progressbar.high progress {{ background: #ffd447; }}
            #flux-dashboard progressbar.critical progress {{ background: #ff534d; }}
            #flux-dashboard progressbar.disk-activity trough,
            #flux-dashboard progressbar.disk-activity progress {{ min-width: 1px; }}
            #flux-dashboard progressbar.no-reading trough {{ background: rgba(100, 150, 195, 0.10); }}
        '''.encode())
        Gtk.StyleContext.add_provider_for_screen(screen, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.grid = Gtk.Grid(column_homogeneous=True, row_spacing=SECTION_GAP,
                             margin_top=SECTION_GAP // 2, margin_bottom=SECTION_GAP // 2)
        self.window.add(self.grid)

        self.art_cache = None
        self.position = None
        self.art_css = Gtk.CssProvider()
        self.window.get_style_context().add_provider(self.art_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        # GTK CSS paints the gradient (or custom art) over the wallpaper strip.
        self.window.connect('size-allocate', self.size_changed)
        self.window.set_default_size(self.geometry.width, 1)
        self.resize_pending = False

        self.data = {}
        self.rendered_disk_activity = None
        self.disk_row_heights = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.VERTICAL)
        self.widgets = {}
        optional = {'Weather': 'weather', 'Audacious': 'media', 'Temperature': 'gpu', 'NVIDIA': 'gpu', 'Mail': 'mail'}
        sections = [title for title in ORDER if demo or title not in optional or cfg[optional[title]]['enabled']]
        # A regular block spans two grid columns; compact blocks need only one.
        self.compact = cfg['appearance'].get('compact', self.geometry.height <= 600)
        section_width = 170 if self.compact else 190
        columns = 2 * min(len(sections), max(1, self.geometry.width // section_width))
        column = row = 0
        for title in sections:
            span = 1 if title in COMPACT_SECTIONS else 2
            if column + span > columns:
                column, row = 0, row + 1
            slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0 if title == 'Weather' else 1,
                           hexpand=True, valign=Gtk.Align.FILL)
            slot.get_style_context().add_class('panel-section')
            if column:
                slot.get_style_context().add_class('section-divider')
            section = slot
            if title == 'Mail' and cfg['mail']['click_command']:
                section = Gtk.EventBox(visible_window=False)
                section.add(slot)
                section.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK)
                section.connect('button-release-event', self.mail_clicked)
            self.grid.attach(section, column, row, span, 1)
            self.widgets[title] = slot
            column += span
        self.hover_targets = {}
        self.process_popups = {}
        for title in PROCESS_HOVERS.keys() & self.widgets.keys():
            slot = self.widgets[title]
            popup = self.create_hover_popup(visual, popup_gradient)
            popup.process_resource = None
            self.process_popups[title] = popup
            slot.set_tooltip_window(popup)
            slot.connect('query-tooltip', self.process_tooltip, title)
        if weather_slot := self.widgets.get('Weather'):
            self.weather_popup = self.create_hover_popup(visual, popup_gradient)
            weather_slot.set_tooltip_window(self.weather_popup)
            weather_slot.connect('query-tooltip', self.weather_tooltip)
        self.pool = None
        self.jobs = {}
        self.futures = {}
        self.due = {}
        if demo:
            self.update(DEMO)
        else:
            self.pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix='collector')
            weather = Weather(cfg['weather'], temporary_weather_cache() if cfg['weather']['enabled'] else None)
            self.jobs = {'Kernel': (cfg['refresh_seconds'], LinuxStats(cfg).sample),
                         'Drive temperatures': (30, lambda: hardware(cfg)),
                         'Processes': (cfg['refresh_seconds'], ProcessUsage().sample)}
            if cfg['gpu']['enabled']:
                self.jobs['VRAM processes'] = (max(10, cfg['refresh_seconds']),
                                               lambda: {'VRAM processes': vram_processes()})
            for section, key, interval, collector in (
                ('Weather', 'weather', cfg['weather']['refresh_seconds'], weather.fetch),
                ('NVIDIA', 'gpu', cfg['refresh_seconds'], lambda: gpu(cfg['gpu'])),
                ('Audacious', 'media', cfg['refresh_seconds'], audacious),
                ('Mail', 'mail', 30, lambda: mail(cfg['mail'])),
            ):
                if cfg[key]['enabled']:
                    self.jobs[section] = interval, collector
            self.update({section: ['Loading…'] for section in sections if section != 'Clock'})
            GLib.timeout_add(250, self.poll)
            self.poll()
        self.clock()
        GLib.timeout_add_seconds(1, self.clock)
        self.window.show_all()

    def load_image(self, name):
        path = self.cfg['appearance'].get(name)
        if path:
            try:
                return GdkPixbuf.Pixbuf.new_from_file(str(path))
            except GLib.Error as error:
                logging.warning('%s: %s', name, error)
        return None

    def load_wallpaper(self):
        path = self.cfg['appearance'].get('wallpaper')
        if not path:
            return None
        try:
            _, width, height = GdkPixbuf.Pixbuf.get_file_info(str(path))
            if width <= 0 or height <= 0:
                logging.warning('Cannot read wallpaper dimensions: %s', path)
                return None
            geo = self.geometry
            scale = max(geo.width / width, geo.height / height)
            scaled_width, scaled_height = round(width * scale), round(height * scale)
            if max(scaled_width, scaled_height) >= 32767:
                logging.warning('Wallpaper aspect ratio is too extreme for cover scaling; using solid background')
                return None
            return GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), scaled_width, scaled_height, False)
        except GLib.Error as error:
            logging.warning('Cannot load wallpaper: %s', error)
            return None

    def asset_path(self, name):
        if self.art_dir is None:
            self.art_dir = TemporaryDirectory(prefix='flux-dashboard-')
        return Path(self.art_dir.name) / name

    def prepare_artwork(self):
        opacity = self.cfg['appearance']['background_image_opacity']
        artwork = self.load_image('background_image') if opacity else None
        if not artwork:
            return None
        if opacity == 1:
            return self.cfg['appearance']['background_image']
        width, height = artwork.get_width(), artwork.get_height()
        faded = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
        faded.fill(0)
        artwork.composite(faded, 0, 0, width, height, 0, 0, 1, 1,
                          GdkPixbuf.InterpType.NEAREST, round(opacity * 255))
        try:
            path = self.asset_path('panel.png')
            faded.savev(str(path), 'png', [], [])
            return path
        except (OSError, GLib.Error) as error:
            logging.warning('Cannot prepare background artwork: %s', error)
            return None

    def monitor_geometry(self):
        display = self.window.get_display()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        return monitor.get_geometry()

    def crop_wallpaper(self, width, height, y, x=0, prefix='wallpaper'):
        geo = self.geometry
        sw, sh = self.wallpaper.get_width(), self.wallpaper.get_height()
        if x < 0 or y < 0:
            return None
        left, top = (sw - geo.width) // 2 + x, (sh - geo.height) // 2 + y
        width, height = min(width, sw - left), min(height, sh - top)
        if width <= 0 or height <= 0:
            return None
        try:
            path = self.asset_path(f'{prefix}-{width}x{height}-{left}-{top}.png')
            strip = self.wallpaper.new_subpixbuf(left, top, width, height)
            strip.savev(str(path), 'png', ['compression'], ['1'])
            return path
        except (OSError, GLib.Error) as error:
            logging.warning('Cannot prepare wallpaper strip: %s', error)
            return None

    def size_changed(self, _widget, rect):
        width, height = rect.width, rect.height
        geo = self.geometry
        y = max(0, geo.height - height)
        position = (geo.x, geo.y + y)
        if self.position != position:
            self.position = position
            self.window.move(*position)
        size = width, height
        if self.art_cache == size or not (self.art_layer or self.wallpaper):
            return
        self.art_cache = size
        layers, sizes, origins = [], [], []
        if self.art_layer:
            layers.append(self.art_layer)
            sizes.append('100% 100%')
            origins.append('0px 0px')
        wallpaper = self.crop_wallpaper(width, height, y) if self.wallpaper else None
        if wallpaper:
            layers.append(f'url("{wallpaper.as_uri()}")')
            sizes.append('auto')
            origins.append('0px 0px')
        css = (f'background-image: {", ".join(layers)}; background-size: {", ".join(sizes)}; '
               f'background-position: {", ".join(origins)}; background-repeat: no-repeat;') if layers else ''
        self.art_css.load_from_data(f'#flux-dashboard {{ {css} }}'.encode())
        if self.wallpaper_strip and self.wallpaper_strip != wallpaper:
            self.wallpaper_strip.unlink(missing_ok=True)
        self.wallpaper_strip = wallpaper

    def network_grid(self, rows):
        grid = Gtk.Grid(column_spacing=5, row_spacing=1)
        for index, row in enumerate(rows):
            name = Gtk.Label(label=f'{row.label}:', xalign=0)
            name.set_ellipsize(Pango.EllipsizeMode.END)
            grid.attach(name, 0, index, 1, 1)
            if row.rates is None:
                state = Gtk.Label(label=row.state, xalign=0)
                state.set_ellipsize(Pango.EllipsizeMode.END)
                grid.attach(state, 1, index, 2, 1)
                continue
            for col, (arrow, rate) in enumerate(zip(('↓', '↑'), row.rates), 1):
                speed = Gtk.Label(label=f'{arrow}{format_rate(rate)}', xalign=1)
                speed.set_width_chars(6 if self.compact else 7)
                grid.attach(speed, col, index, 1, 1)
        return grid

    def progress_bar(self, meter):
        bar = Gtk.ProgressBar()
        bar.set_fraction(max(0, min(1, meter.percent / 100)))
        bar.get_accessible().set_name(meter.text)
        bar.get_style_context().add_class(meter.level)
        return bar

    def mail_action_available(self):
        return bool(self.cfg['mail']['click_command']) and any(
            isinstance(row, MailCounts) and row.unseen > 0 for row in self.data.get('Mail', []))

    def mail_clicked(self, _widget, event):
        if event.button != Gdk.BUTTON_PRIMARY or not self.mail_action_available():
            return False
        try:
            Gio.Subprocess.new(self.cfg['mail']['click_command'], Gio.SubprocessFlags.NONE)
        except GLib.Error as error:
            logging.warning('Could not launch mail command: %s', error)
        return True

    def mail_grid(self, counts):
        grid = Gtk.Grid(column_spacing=4, row_spacing=1)
        for row, (name, count) in enumerate((('Unseen', counts.unseen), ('Total', counts.total))):
            label = Gtk.Label(label=name, xalign=0, hexpand=True)
            value = Gtk.Label(label=str(count), xalign=1)
            for cell in (label, value):
                cell.set_ellipsize(Pango.EllipsizeMode.END)
                cell.set_tooltip_text(f'{name}: {count}')
            grid.attach(label, 0, row, 1, 1)
            grid.attach(value, 1, row, 1, 1)
        return grid

    def weather_grid(self, rows):
        grid = Gtk.Grid(column_spacing=2 if self.compact else 3)
        precipitation = 'Precip' if self.compact else 'Rain/snow'
        grid.get_style_context().add_class('weather-grid')
        for index, row in enumerate(rows):
            start = index * 2
            when, _, temperature, feels, precip = row.details
            icon = Gtk.Image(width_request=self.weather_icon_size)
            if row.icon:
                pixbuf = weather_icon_pixbuf(row.icon, self.weather_icon_size)
                if pixbuf:
                    icon.set_from_pixbuf(pixbuf)
                else:
                    icon.set_from_icon_name(row.icon, Gtk.IconSize.MENU)
                    icon.set_pixel_size(self.weather_icon_size)
                    icon.get_style_context().add_class('weather-icon')
            grid.attach(icon, 0, start, 1, 1)
            for offset, (name, value) in enumerate(((when, f'{temperature} ({feels})'), (precipitation, precip))):
                for column, text in enumerate((name, value), start=1):
                    cell = Gtk.Label(label=text, xalign=column - 1)
                    cell.set_ellipsize(Pango.EllipsizeMode.END)
                    if column == 2 and offset == 0:
                        cell.set_hexpand(True)
                        cell.temperature_colors = self.weather_temperature_colors(text)
                        cell.set_attributes(cell.temperature_colors)
                        cell.temperature_scale = 1.0
                        cell.connect('size-allocate', self.fit_weather_temperature)
                    elif column == 1 and offset == 1:
                        cell.get_style_context().add_class('weather-precipitation-label')
                    grid.attach(cell, column, start + offset, 1, 1)
        return grid

    @staticmethod
    def weather_temperature_colors(text):
        attrs = Pango.AttrList()
        # Pango indexes UTF-8 bytes. Color each range endpoint independently.
        for match in re.finditer(rb'(-?[0-9]+)(?:\xc2\xb0C)?', text.encode('utf-8')):
            value = int(match[1])
            if value == 0:
                continue
            color = (0xffff, 0xaaaa, 0xaaaa) if value > 0 else (0x9999, 0xc0c0, 0xffff)
            attr = Pango.attr_foreground_new(*color)
            attr.start_index, attr.end_index = match.span()
            attrs.insert(attr)
        return attrs

    def fit_weather_temperature(self, label, allocation):
        # Fit longer ranges without wrapping or letting the panel grow taller.
        layout = label.get_layout().copy()
        layout.set_width(-1)
        for scale in (1.0, 0.95, 0.9, 0.85, 0.8, 0.75, 0.72):
            attrs = Pango.AttrList()
            attrs.insert(Pango.attr_scale_new(scale))
            layout.set_attributes(attrs)
            if layout.get_pixel_size()[0] <= allocation.width:
                break
        if label.temperature_scale != scale:
            label.temperature_scale = scale
            attrs = label.temperature_colors.copy()
            attrs.insert(Pango.attr_scale_new(scale))
            label.set_attributes(attrs)

    def weather_details(self):
        rows = [row.details for row in self.data.get('Weather', []) if isinstance(row, WeatherRow)]
        if not rows:
            return None
        table = self.hover_table(('When', 'Conditions', 'Temp', 'Feels like', 'Rain/snow'), rows)
        for y, row in enumerate(rows, start=1):
            for x in (2, 3):
                table.get_child_at(x, y).set_attributes(self.weather_temperature_colors(row[x]))
        return table

    def hover_table(self, headers, rows, numeric=()):
        grid = Gtk.Grid(column_spacing=12, row_spacing=3, margin=8)
        for y, row in enumerate([headers, *rows]):
            for x, text in enumerate(row):
                right_aligned = x in numeric
                cell = Gtk.Label(label=text, xalign=1 if right_aligned else 0)
                cell.set_halign(Gtk.Align.FILL if right_aligned else Gtk.Align.START)
                if y == 0:
                    attrs = Pango.AttrList()
                    attrs.insert(Pango.attr_weight_new(Pango.Weight.BOLD))
                    cell.set_attributes(attrs)
                grid.attach(cell, x, y, 1, 1)
        grid.show_all()
        return grid

    def create_hover_popup(self, visual, gradient):
        popup = Gtk.Window(type=Gtk.WindowType.POPUP, transient_for=self.window,
                           destroy_with_parent=True, accept_focus=False)
        popup.set_name('flux-hover-table')
        popup.set_type_hint(Gdk.WindowTypeHint.TOOLTIP)
        popup.table_data = None
        if visual:
            popup.set_visual(visual)
        elif self.wallpaper:
            popup.gradient = gradient
            popup.backdrop_css = Gtk.CssProvider()
            popup.get_style_context().add_provider(popup.backdrop_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
            popup.crop = None
            popup.crop_geometry = None
            popup.crop_pending = False
            popup.connect('map', self.queue_hover_background)
            popup.connect('configure-event', self.queue_hover_background)
        return popup

    def queue_hover_background(self, popup, *_args):
        if not popup.crop_pending:
            popup.crop_pending = True
            GLib.idle_add(self.update_hover_background, popup)
        return False

    def update_hover_background(self, popup):
        popup.crop_pending = False
        if not popup.get_mapped():
            return False
        window = popup.get_window()
        _, x, y = window.get_origin()
        rect = (window.get_width(), window.get_height(), y - self.geometry.y, x - self.geometry.x)
        if rect == popup.crop_geometry:
            return False
        popup.crop_geometry = rect
        crop = self.crop_wallpaper(*rect, prefix=f'hover-{id(popup)}')
        css = ''
        if crop:
            css = (f'background-image: {popup.gradient}, url("{crop.as_uri()}"); '
                   'background-size: 100% 100%, auto; background-position: left top; '
                   'background-origin: border-box; background-repeat: no-repeat;')
        popup.backdrop_css.load_from_data(f'#flux-hover-table {{ {css} }}'.encode())
        if popup.crop and popup.crop != crop:
            popup.crop.unlink(missing_ok=True)
        popup.crop = crop
        return False

    def weather_tooltip(self, _widget, _x, _y, _keyboard_mode, _tooltip):
        rows = self.data.get('Weather', [])
        if self.weather_popup.table_data != rows:
            table = self.weather_details()
            if table is None:
                return False
            self.set_hover_table(self.weather_popup, table, rows)
        return True

    def set_hover_table(self, popup, table, rows):
        old = popup.get_child()
        if old:
            popup.remove(old)
        popup.add(table)
        popup.table_data = rows

    def render_process_table(self, title, resource):
        unit = PROCESS_UNITS[resource]
        processes = self.data.get(f'{resource} processes')
        def display_name(name):
            return ''.join(c if c.isprintable() else ' ' for c in name)[:32]

        if resource != 'VRAM':
            headers = ('Process', 'Count', unit)
            precision = 1 if resource in ('CPU', 'Swap') else 0
            rows = [(display_name(name), str(count), f'{usage:.{precision}f}')
                    for name, count, usage in (processes or [])]
        else:
            headers = ('Process', 'PID', unit)
            rows = [(display_name(name), str(pid), f'{usage:.0f}')
                    for pid, name, usage in (processes or [])]
        if not rows:
            message = 'No active processes' if processes == [] else 'Sampling…' if resource == 'CPU' else 'Unavailable'
            if resource == 'Swap' and processes == []:
                message = 'No swapped processes'
            rows = [(message, '—', '—')]
        popup = self.process_popups[title]
        if popup.process_resource != resource or popup.table_data != rows:
            self.set_hover_table(popup, self.hover_table(headers, rows, (1, 2)), rows)
            popup.process_resource = resource

    def process_tooltip(self, widget, x, y, keyboard_mode, tooltip, title):
        for resource, label, bar in self.hover_targets.get(title, []):
            origin = label.translate_coordinates(widget, 0, 0)
            end = bar.translate_coordinates(widget, 0, bar.get_allocated_height())
            if origin is None or end is None:
                continue
            if keyboard_mode or (0 <= x < widget.get_allocated_width() and origin[1] <= y < end[1]):
                rect = Gdk.Rectangle()
                rect.x, rect.y, rect.width, rect.height = 0, origin[1], widget.get_allocated_width(), end[1] - origin[1]
                tooltip.set_tip_area(rect)
                self.render_process_table(title, resource)
                return True
        return False

    def update(self, results):
        changed = set()
        for title, lines in results.items():
            if self.data.get(title) != lines:
                self.data[title] = lines
                changed.add('CPU' if title == 'CPU sensors' else title)
                if title in ('Drive temperatures', 'Disk busy'):
                    changed.add('Disk utilization')
        for title in changed & self.widgets.keys():
            box = self.widgets[title]
            lines = self.data.get(title, [])
            weather_rows = []
            if title == 'Weather':
                weather_rows = [row for row in lines if isinstance(row, WeatherRow)]
                box.set_has_tooltip(bool(weather_rows))
                # Keep tomorrow in self.data for the popup, but not in the panel.
                weather_rows = [row for row in weather_rows if row.details[0] != 'Tomorrow']
                lines = [row for row in lines if not isinstance(row, WeatherRow)]
            if title in PROCESS_HOVERS:
                self.hover_targets[title] = []
            if title == 'CPU':
                lines = [*lines, *self.data.get('CPU sensors', [])]
            elif title == 'Disk utilization' and 'Drive temperatures' in self.data:
                lines = disk_utilization_rows(self.data['Drive temperatures'], self.data.get('Disk busy'))
                if lines == self.rendered_disk_activity:
                    continue
                self.rendered_disk_activity = lines
            grouped = self.disk_row_heights.get_widgets() if title in ('Drive temperatures', 'Disk utilization') else ()
            for child in box.get_children():
                if child in grouped:
                    self.disk_row_heights.remove_widget(child)
                box.remove(child)
            if not lines and not weather_rows:
                if title in PROCESS_HOVERS:
                    box.set_has_tooltip(False)
                continue
            network_rows = title == 'Network' and all(isinstance(row, NetworkRow) for row in lines)
            heading = 'Disk busy' if self.compact and title == 'Disk utilization' else HEADINGS.get(title, title)
            for index, row in enumerate([heading, *([] if network_rows else lines)]):
                if isinstance(row, MailCounts):
                    box.pack_start(self.mail_grid(row), False, False, 0)
                    continue
                if isinstance(row, DiskTemperature):
                    columns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                    name = Gtk.Label(label=row.label, xalign=0)
                    name.set_ellipsize(Pango.EllipsizeMode.END)
                    leader = Gtk.Box()
                    leader.get_style_context().add_class('disk-leader')
                    value = Gtk.Label(label=row.reading, xalign=1)
                    columns.pack_start(name, False, False, 0)
                    columns.pack_start(leader, True, True, 0)
                    columns.pack_end(value, False, False, 0)
                    self.disk_row_heights.add_widget(columns)
                    box.pack_start(columns, False, False, 0)
                    continue
                if isinstance(row, DiskActivity):
                    line = Gtk.Box()
                    bar = self.progress_bar(Meter(row.caption, row.percent or 0))
                    bar.set_valign(Gtk.Align.CENTER)
                    bar.set_tooltip_text(row.caption)
                    bar.get_style_context().add_class('disk-activity')
                    if row.percent is None:
                        bar.get_style_context().add_class('no-reading')
                    line.pack_start(bar, True, True, 0)
                    self.disk_row_heights.add_widget(line)
                    box.pack_start(line, False, False, 0)
                    continue
                meter = row if isinstance(row, Meter) else None
                warning = meter.warning if meter else isinstance(row, tuple) and row[1]
                style = 'heading' if index == 0 else 'warning' if warning else None
                caption = meter.text if meter else row[0] if isinstance(row, tuple) else row
                resource = next((resource for prefix, resource in PROCESS_HOVERS.get(title, ())
                                 if meter and caption.startswith(prefix)), None)
                label = Gtk.Label(label=caption, xalign=0)
                # Shrink the mount path, never the capacity or warning.
                if title == 'Free space' and index and ': ' in caption:
                    path, _, reading = caption.rpartition(': ')
                    line = Gtk.Box(spacing=4)
                    line.set_tooltip_text(caption)
                    mount = Gtk.Label(label=path + ':', xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE)
                    label.set_text(reading)
                    line.pack_start(mount, False, False, 0)
                    line.pack_start(label, False, False, 0)
                    if warning:
                        mount.get_style_context().add_class('warning')
                        label.get_style_context().add_class('warning')
                    box.pack_start(line, False, False, 0)
                    if meter:
                        box.pack_start(self.progress_bar(meter), False, False, 0)
                    continue
                if title == 'Kernel' and meter:
                    label.set_line_wrap(True)
                    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                else:
                    label.set_ellipsize(Pango.EllipsizeMode.END)
                if index and not resource:
                    label.set_tooltip_text(caption)
                if style:
                    label.get_style_context().add_class(style)
                if index == 0 and title in COMPACT_SECTIONS:
                    label.get_style_context().add_class('compact-heading')
                if index == 0 and title == 'Mail' and self.mail_action_available():
                    label.set_tooltip_text('Click to open mail')
                if index == 0 and title in ('Drive temperatures', 'Disk utilization'):
                    self.disk_row_heights.add_widget(label)
                if title == 'Clock' and index == 2:
                    label.get_style_context().add_class('clock-time')
                box.pack_start(label, False, False, 0)
                if meter:
                    bar = self.progress_bar(meter)
                    box.pack_start(bar, False, False, 0)
                    if resource:
                        self.hover_targets[title].append((resource, label, bar))
            if network_rows:
                box.pack_start(self.network_grid(lines), False, False, 0)
            if weather_rows:
                box.pack_start(self.weather_grid(weather_rows), False, False, 0)
            if title in PROCESS_HOVERS:
                box.set_has_tooltip(bool(self.hover_targets[title]))
            box.show_all()
        for title, popup in self.process_popups.items():
            resource = popup.process_resource
            if f'{resource} processes' in changed and popup.get_mapped():
                self.render_process_table(title, resource)
        if changed and not self.resize_pending:
            self.resize_pending = True
            GLib.idle_add(self.resize)

    def resize(self):
        self.resize_pending = False
        width = self.geometry.width
        _, height = self.grid.get_preferred_height_for_width(width)
        self.window.resize(width, max(1, height))
        return False

    def clock(self):
        now = datetime.now()
        date = now.strftime('%a, %d %b' if self.compact else '%A, %d %B')
        self.update({'Clock': [date, now.strftime('%H:%M')]})
        return True

    def poll(self):
        now = time.monotonic()
        for name, (interval, collector) in self.jobs.items():
            future = self.futures.get(name)
            if future is not None and future.done():
                try:
                    self.update(future.result())
                except Exception:
                    logging.exception('%s collector failed', name)
                    failed = {name: ['Unavailable']}
                    if name == 'NVIDIA':
                        failed['Temperature'] = []
                    elif name == 'Kernel':
                        failed['Disk busy'] = {}
                    elif name == 'Processes':
                        failed = {'CPU processes': None, 'RAM processes': None, 'Swap processes': None}
                    elif name == 'VRAM processes':
                        failed[name] = None
                    self.update(failed)
                del self.futures[name]
            if name not in self.futures and now >= self.due.get(name, 0):
                self.due[name] = now + interval
                self.futures[name] = self.pool.submit(collector)
        return True


def run(cfg, demo=False):
    ok, _ = Gtk.init_check()
    if not ok:
        raise ValueError('no graphical display; start from your Fluxbox session')
    panel = Panel(cfg, demo)
    def stop():
        Gtk.main_quit()
        return False
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, stop)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, stop)
    try:
        Gtk.main()
    finally:
        if panel.pool:
            panel.pool.shutdown(wait=False, cancel_futures=True)
    return 0
