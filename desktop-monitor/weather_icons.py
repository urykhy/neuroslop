"""Small white outline icons for the weather block."""

from functools import lru_cache

from gi.repository import GdkPixbuf, GLib


SUN = '<circle cx="12" cy="12" r="4.5"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1"/>'
MOON = '<path d="M12 3.5a8.5 8.5 0 1 0 8.5 12A8 8 0 0 1 12 3.5Z"/>'
CLOUD = '<path d="M6.5 16a3.5 3.5 0 0 1-.2-7 5.8 5.8 0 0 1 11-1.6A4.3 4.3 0 1 1 18 16Z"/>'
SNOW_AXIS = '<path d="M12 2.5v19m-2.5-17L12 7l2.5-2.5m-5 15L12 17l2.5 2.5"/>'

SHAPES = {
    'clear': SUN,
    'clear-night': MOON,
    'few-clouds': ('<path d="M4 10a4 4 0 0 1 7-4M7 2v1"/>'
                   f'<g transform="translate(0 3)">{CLOUD}</g>'),
    'few-clouds-night': ('<path d="M5 11a5 5 0 0 1 2-8 5 5 0 0 0 3 5"/>'
                         f'<g transform="translate(0 3)">{CLOUD}</g>'),
    'overcast': f'<g transform="translate(0 2)">{CLOUD}</g>',
    'fog': '<path d="M3 7h15M6 12h15M3 17h15"/>',
    'showers': f'<g transform="translate(0 -3)">{CLOUD}</g><path d="M10 16l-2 4m8-4-2 4"/>',
    'snow': ''.join(f'<g transform="rotate({angle} 12 12)">{SNOW_AXIS}</g>' for angle in (0, 60, 120)),
    'storm': f'<g transform="translate(0 -3)">{CLOUD}</g><path d="m12 13-3 5h5l-3 4"/>',
}


@lru_cache(maxsize=3 * len(SHAPES))
def weather_icon_pixbuf(name, size):
    shape = SHAPES.get(name.removeprefix('weather-').removesuffix('-symbolic'))
    if not shape:
        return None
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24">'
           f'<g fill="none" stroke="white" stroke-width="1.8" stroke-linecap="round" '
           f'stroke-linejoin="round">{shape}</g></svg>')
    try:
        loader = GdkPixbuf.PixbufLoader.new_with_type('svg')
        loader.write(svg.encode())
        loader.close()
        return loader.get_pixbuf()
    except GLib.Error:
        return None
