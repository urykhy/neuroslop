"""Run from the repo root: xvfb-run -a .venv/bin/python -m tests.smoke_panel."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dashboard import DEFAULTS, load_config
from integrations import MailCounts, WeatherRow
from panel import Gdk, GdkPixbuf, Gio, GLib, Gtk, Panel, Pango, SECTION_GAP
from weather_icons import SHAPES, weather_icon_pixbuf


def main():
    with TemporaryDirectory() as folder:
        check_panel(Path(folder) / 'wallpaper.png')


def check_panel(wallpaper):
    settings = load_config(DEFAULTS)
    # Exercise the wallpaper CSS without needing a live wallpaper or compositor.
    image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 320, 180)
    image.fill(0x3B4D60FF)
    image.new_subpixbuf(0, 0, 320, 90).fill(0x902010FF)
    image.savev(str(wallpaper), 'png', [], [])
    settings['appearance']['wallpaper'] = wallpaper
    settings['mail']['click_command'] = ['mail-client', 'profile name']
    panel = Panel(settings, demo=True)

    def stop():
        Gtk.main_quit()
        return False

    GLib.timeout_add(500, stop)
    Gtk.main()
    width, height = panel.window.get_size()
    x, y = panel.window.get_position()
    geo = panel.geometry
    assert width == geo.width and 0 < height < geo.height, (width, height)
    assert (x, y + height) == (geo.x, geo.y + geo.height), (x, y, height)
    assert panel.window.get_type_hint() == Gdk.WindowTypeHint.DESKTOP
    rows = {}
    for title, slot in panel.widgets.items():
        section = slot.get_parent() if title == 'Mail' else slot
        row = panel.grid.child_get_property(section, 'top-attach')
        rows.setdefault(row, []).append(slot)
    previous_bottom = None
    for slots in rows.values():
        slots.sort(key=lambda slot: slot.get_allocation().x)
        assert not slots[0].get_style_context().has_class('section-divider')
        headings = [slot.get_children()[0] for slot in slots]
        for left, right in zip(headings, headings[1:]):
            lx, _ = left.translate_coordinates(panel.window, 0, 0)
            rx, _ = right.translate_coordinates(panel.window, 0, 0)
            assert rx - (lx + left.get_allocated_width()) == SECTION_GAP
        top = slots[0].get_allocation().y
        if previous_bottom is not None:
            assert top - previous_bottom == SECTION_GAP
        previous_bottom = max(slot.get_allocation().y + slot.get_allocated_height() for slot in slots)
    strip = GdkPixbuf.Pixbuf.new_from_file(str(panel.wallpaper_strip))
    assert (strip.get_width(), strip.get_height()) == (width, height)
    assert tuple(strip.get_pixels()[:3]) == (59, 77, 96)  # The panel crops the bottom half.
    assert panel.widgets['NVIDIA'] and panel.widgets['Mail']
    weather = panel.widgets['Weather']
    heading, weather_grid = weather.get_children()
    assert heading.get_text() == 'Weather'
    assert isinstance(weather_grid, Gtk.Grid)
    precipitation = 'Precip' if geo.height <= 600 else 'Rain/snow'
    expected_rows = [('Now', '6°C (4°C)'), (precipitation, '0.1 mm'),
                     ('Today', '2…8°C (0…6°C)'), (precipitation, '0.2 mm')]
    assert weather_grid.get_child_at(1, len(expected_rows)) is None
    origins = []
    for row, expected in enumerate(expected_rows):
        name, value = (weather_grid.get_child_at(column, row) for column in (1, 2))
        assert (name.get_text(), value.get_text()) == expected
        assert not name.get_layout().is_ellipsized() and not value.get_layout().is_ellipsized()
        assert value.get_layout().get_line_count() == 1
        assert name.get_xalign() == 0 and value.get_xalign() == 1
        origins.append(name.translate_coordinates(panel.window, 0, 0))
    assert len({x for x, _ in origins}) == 1
    assert all(top < bottom for (_, top), (_, bottom) in zip(origins, origins[1:]))
    assert temperature_tints(weather_grid.get_child_at(2, 2)) == [('2', 'red'), ('8°C', 'red'), ('6°C', 'red')]
    icon_size = 20 if geo.width >= 2560 else 18 if geo.width >= 1920 else 16
    for row, name in ((0, 'weather-clear-symbolic'), (2, 'weather-few-clouds-symbolic')):
        icon = weather_grid.get_child_at(0, row)
        assert icon.get_pixbuf() == weather_icon_pixbuf(name, icon_size)
    drawings = set()
    for name in SHAPES:
        image = weather_icon_pixbuf(f'weather-{name}-symbolic', icon_size)
        assert image.get_width() == image.get_height() == icon_size and image.get_has_alpha()
        pixels = image.get_pixels()
        colors = {tuple(pixels[i:i+3]) for i in range(0, len(pixels), 4) if pixels[i+3] >= 128}
        assert colors == {(255, 255, 255)}
        drawings.add(pixels)
    assert len(drawings) == len(SHAPES)
    assert weather.get_has_tooltip()
    assert weather.get_tooltip_window() == panel.weather_popup
    assert weather.emit('query-tooltip', 5, 5, False, Gtk.Tooltip())
    table = panel.weather_popup.get_child()
    assert [[table.get_child_at(x, y).get_text() for x in range(5)] for y in range(4)] == [
        ['When', 'Conditions', 'Temp', 'Feels like', 'Rain/snow'],
        ['Now', 'Clear', '6°C', '4°C', '0.1 mm'],
        ['Today', 'Partly cloudy', '2…8°C', '0…6°C', '0.2 mm'],
        ['Tomorrow', 'Rain', '1…7°C', '-2…4°C', '2.4 mm'],
    ]
    assert temperature_tints(table.get_child_at(3, 3)) == [('-2', 'blue'), ('4°C', 'red')]
    _, date, local_time = panel.widgets['Clock'].get_children()
    assert local_time.get_style_context().has_class('clock-time')
    assert local_time.get_allocated_height() > date.get_allocated_height()
    mail_heading, mail = panel.widgets['Mail'].get_children()
    assert mail_heading.get_text() == 'Mail'
    assert panel.widgets['Mail'].get_allocated_width() < panel.widgets['Kernel'].get_allocated_width()
    assert [[mail.get_child_at(c, r).get_text() for c in range(2)] for r in range(2)] == [['Unseen', '2'], ['Total', '42']]
    assert all(mail.get_child_at(1, r).get_xalign() == 1 for r in range(2))
    assert not any(mail.get_child_at(c, r).get_layout().is_ellipsized() for c in range(2) for r in range(2))
    load = next(w for w in panel.widgets['Kernel'].get_children() if isinstance(w, Gtk.Label) and w.get_text().startswith('Load'))
    assert load.get_text() == 'Load 0.41/0.72/0.60'
    assert not load.get_layout().is_ellipsized() and load.get_layout().get_line_count() == 1
    assert list(panel.widgets).index('NVIDIA') + 1 == list(panel.widgets).index('CPU')
    storage = panel.widgets['Free space'].get_children()
    assert storage[0].get_text() == 'Space used'
    warning = next(row for row in storage if isinstance(row, Gtk.Box) and 'LOW' in row.get_tooltip_text())
    mount, reading = warning.get_children()
    assert mount.get_text() == '/u01:' and reading.get_text() == 'LOW 7.3 GiB'
    assert not reading.get_layout().is_ellipsized()
    assert reading.get_allocated_width() >= reading.get_layout().get_pixel_size()[0]
    bars = [widget for widget in storage if isinstance(widget, Gtk.ProgressBar)]
    assert [round(bar.get_fraction(), 2) for bar in bars] == [0.34, 0.97, 0.58]
    assert bars[1].get_style_context().has_class('critical')
    utilization = panel.widgets['Disk utilization'].get_children()
    assert [w.get_text() for w in utilization if isinstance(w, Gtk.Label)] == ['Disk busy' if geo.height <= 600 else 'Utilization']
    assert not utilization[0].get_layout().is_ellipsized()
    busy_bars = [row.get_children()[0] for row in utilization[1:]]
    assert [round(w.get_fraction(), 2) for w in busy_bars] == [0.11, 0.78, 0.04]
    assert [w.get_tooltip_text() for w in busy_bars] == ['Samsung 980: 11% busy', 'Samsung 850: 78% busy', 'WD40EZRZ: 4% busy']
    disk_temp_slot, utilization_slot = (panel.widgets[k] for k in ('Drive temperatures', 'Disk utilization'))
    assert utilization_slot.get_allocated_width() < disk_temp_slot.get_allocated_width()
    assert panel.grid.child_get_property(disk_temp_slot, 'top-attach') == panel.grid.child_get_property(utilization_slot, 'top-attach')
    assert (panel.grid.child_get_property(disk_temp_slot, 'left-attach') + panel.grid.child_get_property(disk_temp_slot, 'width')
            == panel.grid.child_get_property(utilization_slot, 'left-attach'))
    nvidia = panel.widgets['NVIDIA'].get_children()
    gpu_bars = [widget for widget in nvidia if isinstance(widget, Gtk.ProgressBar)]
    assert [round(bar.get_fraction(), 2) for bar in gpu_bars] == [0.21, 0.83, 0.95]
    assert [widget.get_text() for widget in nvidia if isinstance(widget, Gtk.Label)] == [
        'GPU', 'VRAM 21%', 'Core 1500 MHz', 'Mem 3800 MHz']
    memory = panel.widgets['Memory'].get_children()
    assert [round(w.get_fraction(), 2) for w in memory if isinstance(w, Gtk.ProgressBar)] == [0.19, 0.08, 0.24, 0.34]
    assert [w.get_text() for w in memory if isinstance(w, Gtk.Label)] == [
        'Memory', 'RAM 19%', 'Swap file 8%', 'ZRAM swap 24%', 'ZRAM cache 34%']
    fans = panel.widgets['Temperature'].get_children()
    assert [w.get_text() for w in fans if isinstance(w, Gtk.Label)] == [
        'Nvidia', 'Load 78%', 'Temp 49°C', 'Fan 46%']
    nvidia_bars = [w for w in fans if isinstance(w, Gtk.ProgressBar)]
    assert [round(w.get_fraction(), 2) for w in nvidia_bars] == [0.78, 0.52, 0.46]
    assert nvidia_bars[0].get_style_context().has_class('high')
    cpu = panel.widgets['CPU'].get_children()
    assert [w.get_text() for w in cpu if isinstance(w, Gtk.Label)] == [
        'CPU', 'Load 8%', 'Temp 51°C', 'CPU fan: 550 rpm', 'CHA fan: 780 rpm']
    assert [w.get_fraction() for w in cpu if isinstance(w, Gtk.ProgressBar)] == [0.08, 0.51]
    disk_rows = panel.widgets['Drive temperatures'].get_children()[1:]
    assert [row.translate_coordinates(panel.window, 0, 0)[1] for row in disk_rows] == [
        row.translate_coordinates(panel.window, 0, 0)[1] for row in utilization[1:]]
    disk_names, leaders, temperatures = zip(*(row.get_children() for row in disk_rows))
    assert [w.get_text() for w in disk_names] == ['Samsung 980', 'Samsung 850', 'WD40EZRZ']
    assert [w.get_text() for w in temperatures] == ['39°C', '34°C', '28°C']
    assert len({rect.x + rect.width for rect in (w.get_allocation() for w in temperatures)}) == 1
    assert all(w.get_style_context().has_class('disk-leader') and w.get_allocated_width() > 5 for w in leaders)
    network = panel.widgets['Network'].get_children()[1]
    assert [network.get_child_at(c, 0).get_text() for c in range(3)] == ['WiFi:', '↓86.1 K', '↑1.6 K']
    assert [network.get_child_at(c, 1).get_text() for c in range(3)] == ['VPN:', '↓1.2 M', '↑90.3 K']
    for col in (1, 2):
        cells = [network.get_child_at(col, index) for index in (0, 1)]
        assert all(w.get_xalign() == 1 for w in cells)
        assert len({rect.x + rect.width for rect in (w.get_allocation() for w in cells)}) == 1
    def pixel(x, y):
        image = Gdk.pixbuf_get_from_window(panel.window.get_window(), x, y, 1, 1)
        return tuple(image.get_pixels()[:3])

    # Sample the generated gradient at the unoccupied left margin. The
    # wallpaper should be brightest through the translucent center.
    assert panel.art_layer.startswith('linear-gradient(')
    edge = pixel(2, 5)
    body = pixel(2, height // 2)
    bottom = pixel(2, height - 3)
    assert max(edge) <= 5, edge
    assert all(a < b < c for a, b, c in zip(edge, body, (59, 77, 96))), (edge, body)
    assert all(a < b for a, b in zip(bottom, body)), (bottom, body)

    # Dividers meet both ends of a row, even when its blocks have different amounts of text.
    divider = rows[0][1].get_allocation()
    assert len({slot.get_allocated_height() for slot in rows[0]}) == 1
    def divider_contrast(y):
        return pixel(divider.x, y)[2] - pixel(divider.x - 1, y)[2]

    assert divider_contrast(divider.y + 1) > 15
    assert divider_contrast(divider.y + divider.height - 2) > 15
    assert abs(divider_contrast(divider.y + divider.height // 2)) <= 5

    slots = dict(panel.widgets)
    coordinates = {title: (slot.get_allocation().x, slot.get_allocation().y) for title, slot in slots.items()}
    panel.update({'Audacious': ['Playing', 'Very long track title ' * 60, panel.data['Audacious'][2]]})
    GLib.timeout_add(200, stop)
    Gtk.main()
    assert panel.widgets == slots
    assert {title: (slot.get_allocation().x, slot.get_allocation().y) for title, slot in slots.items()} == coordinates

    window = panel.window.get_window()
    _, x, y = window.get_origin()
    pointer = window.get_display().get_default_seat().get_pointer()
    pointer.warp(window.get_screen(), x + 25, y + 28)
    GLib.timeout_add(850, stop)
    Gtk.main()
    assert panel.weather_popup.get_visible()
    popup = panel.weather_popup.get_window()
    _, px, py = popup.get_origin()
    crop = GdkPixbuf.Pixbuf.new_from_file(str(panel.weather_popup.crop))
    left = (panel.wallpaper.get_width() - geo.width) // 2 + px - geo.x
    top = (panel.wallpaper.get_height() - geo.height) // 2 + py - geo.y
    source = panel.wallpaper.new_subpixbuf(left, top, 1, 1)
    assert crop.get_pixels()[:3] == source.get_pixels()[:3]
    for title, resource, header, first in (('CPU', 'CPU', 'CPU %', 'firefox'),
                                           ('Memory', 'RAM', 'RSS (MiB)', 'firefox'),
                                           ('Memory', 'Swap', 'All swap (MiB)', 'thunderbird'),
                                           ('NVIDIA', 'VRAM', 'VRAM (MiB)', 'firefox')):
        if resource != 'Swap':  # Move directly from RAM to ZRAM swap.
            pointer.warp(window.get_screen(), geo.x, geo.y)
            GLib.timeout_add(100, stop)
            Gtk.main()
        slot = panel.widgets[title]
        assert not slot.emit('query-tooltip', 5, 0, False, Gtk.Tooltip())  # Heading is not a meter.
        bar = next(bar for key, _, bar in panel.hover_targets[title] if key == resource)
        bx, by = bar.translate_coordinates(panel.window, 0, 0)
        pointer.warp(window.get_screen(), x + bx + 8, y + by + bar.get_allocated_height() // 2)
        if resource == 'Swap':
            # GTK dismisses the previous tip on the first motion out of its area.
            GLib.timeout_add(50, stop)
            Gtk.main()
            pointer.warp(window.get_screen(), x + bx + 9, y + by + bar.get_allocated_height() // 2)
        GLib.timeout_add(850, stop)
        Gtk.main()
        process_popup = panel.process_popups[title]
        assert process_popup.get_visible() and process_popup.crop, (title, process_popup.get_visible(), process_popup.crop)
        table = process_popup.get_child()
        assert table.get_child_at(2, 0).get_text() == header
        assert table.get_child_at(0, 1).get_text() == first
        for column in (1, 2):
            cells = [table.get_child_at(column, row) for row in range(4)]
            assert all(cell.get_xalign() == 1 for cell in cells)
            assert len({cell.get_layout_offsets()[0] + cell.get_layout().get_pixel_size()[0]
                        for cell in cells}) == 1
        if resource == 'CPU':
            assert table.get_child_at(1, 0).get_text() == 'Count'
            assert table.get_child_at(1, 1).get_text() == '4'
            assert table.get_child_at(2, 1).get_text() == '21.3'
        elif resource == 'RAM':
            assert table.get_child_at(1, 0).get_text() == 'Count'
            assert table.get_child_at(1, 1).get_text() == '12'
            assert table.get_child_at(2, 1).get_text() == '1512'
        elif resource == 'Swap':
            assert table.get_child_at(1, 0).get_text() == 'Count'
            assert table.get_child_at(1, 1).get_text() == '2'
            assert table.get_child_at(2, 1).get_text() == '128.5'
        assert len(table.get_children()) == 12
        if resource == 'Swap':
            panel.update({'Swap processes': []})
            assert process_popup.get_child().get_child_at(0, 1).get_text() == 'No swapped processes'
    check_mail_click(panel)
    forecast = WeatherRow(('Today', 'Snow', '-24…-12°C', '-31…-19°C', '12.8 mm'), 'weather-snow-symbolic')
    current, _, tomorrow = panel.data['Weather']
    panel.update({'Weather': [current, forecast, tomorrow]})
    GLib.timeout_add(200, stop)
    Gtk.main()
    _, weather_grid = weather.get_children()
    temperatures = weather_grid.get_child_at(2, 2)
    layout = temperatures.get_layout()
    assert temperatures.get_text() == '-24…-12°C (-31…-19°C)'
    assert layout.get_line_count() == 1 and not layout.is_ellipsized()
    assert temperature_tints(temperatures) == [('-24', 'blue'), ('-12°C', 'blue'), ('-31', 'blue'), ('-19°C', 'blue')]
    text_width, text_height = layout.get_pixel_size()
    assert text_width <= temperatures.get_allocated_width() and text_height <= temperatures.get_allocated_height()
    assert panel.window.get_size() == (width, height)
    print(f'Panel: {width}×{height}, bottom-aligned; desktop window hint set')


def temperature_tints(label):
    text = label.get_text().encode('utf-8')
    tinted = []
    for attr in label.get_layout().get_attributes().get_attributes():
        if attr.klass.type == Pango.AttrType.FOREGROUND:
            color = attr.as_color().color
            tinted.append((text[attr.start_index:attr.end_index].decode('utf-8'),
                           'red' if color.red > color.blue else 'blue'))
    return tinted


def check_mail_click(panel):
    mail = panel.widgets['Mail']
    target = mail.get_parent()
    assert isinstance(target, Gtk.EventBox)
    assert mail.get_children()[0].get_tooltip_text() == 'Click to open mail'
    event = Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE)
    with patch.object(Gio.Subprocess, 'new') as launch:
        event.button = Gdk.BUTTON_SECONDARY
        assert not target.emit('button-release-event', event)
        launch.assert_not_called()
        event.button = Gdk.BUTTON_PRIMARY
        assert target.emit('button-release-event', event)
        launch.assert_called_once_with(['mail-client', 'profile name'], Gio.SubprocessFlags.NONE)
        launch.reset_mock()
        for rows in ([MailCounts(0, 42)], ['Loading…'], ['Unavailable']):
            panel.update({'Mail': rows})
            assert mail.get_children()[0].get_tooltip_text() is None
            assert not target.emit('button-release-event', event)
        launch.assert_not_called()


if __name__ == '__main__':
    main()
