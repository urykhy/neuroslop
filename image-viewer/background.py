"""Photo-only backgrounds derived from small in-memory samples."""

from collections import OrderedDict
import re

import cairo
import gi

gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, GdkPixbuf, GLib
from PIL import Image, ImageFilter


MODES = {'system': 'System theme', 'solid': 'Solid color', 'ambient': 'Ambient glow', 'blur': 'Blurred image'}
COLORS = {'Black': '#000000', 'Charcoal': '#181818', 'Graphite': '#282828', 'Dark gray': '#404040',
          'Neutral gray': '#808080', 'Light gray': '#e5e5e5', 'Warm white': '#f5f3ef', 'White': '#ffffff'}
DEFAULT = dict(mode='system', color='#181818', brightness=40, diffusion=75)


def settings(value):
    result = DEFAULT.copy()
    if isinstance(value, dict):
        if isinstance(value.get('mode'), str) and value['mode'] in MODES:
            result['mode'] = value['mode']
        if isinstance(value.get('color'), str) and re.fullmatch('#[0-9a-fA-F]{6}', value['color']):
            result['color'] = value['color'].lower()
        for key in ('brightness', 'diffusion'):
            if type(value.get(key)) is int and 0 <= value[key] <= 100:
                result[key] = value[key]
    return result


def next_mode(options):
    steps = [('system', None), ('solid', '#000000'), ('solid', '#808080'), ('solid', '#ffffff'),
             ('ambient', None), ('blur', None)]
    current = (options['mode'], options['color'] if options['mode'] == 'solid' else None)
    i = steps.index(current) if current in steps else 3
    mode, color = steps[(i + 1) % len(steps)]
    return dict(options, mode=mode, color=color or options['color'])


def sample(photo, diffusion):
    # Bound the cost even when the zoomed preview is 4096 pixels across.
    small = photo.scale_simple(128, 128, GdkPixbuf.InterpType.NEAREST)
    mode = 'RGBA' if small.get_has_alpha() else 'RGB'
    image = Image.frombytes(mode, (128, 128), small.get_pixels(), 'raw', mode, small.get_rowstride())
    if mode == 'RGBA':
        base = Image.new('RGB', image.size)
        base.paste(image, mask=image.getchannel('A'))
        image = base
    image = image.resize((64, 64), Image.Resampling.BOX).filter(ImageFilter.GaussianBlur(1 + diffusion * .14))
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(image.tobytes()), GdkPixbuf.Colorspace.RGB,
                                          False, 8, 64, 64, 64 * 3)


class Background:
    def __init__(self):
        self.samples = OrderedDict()

    def draw(self, cr, item, photo, width, height, zoom, options):
        mode = options['mode']
        if mode == 'system':
            return
        if mode == 'solid':
            color = Gdk.RGBA()
            color.parse(options['color'])
            Gdk.cairo_set_source_rgba(cr, color)
            cr.paint()
            return
        pw, ph = photo.get_width(), photo.get_height()
        fit = min(width / pw, height / ph)
        if pw * fit * zoom >= width - .5 and ph * fit * zoom >= height - .5:
            return
        key = (item, options['diffusion'])
        if key not in self.samples:
            self.samples[key] = sample(photo, options['diffusion'])
            if len(self.samples) > 32:
                self.samples.popitem(last=False)
        self.samples.move_to_end(key)
        # Ambient extends each blurred edge into its own margin. Blur instead
        # fills the viewport with a centered, enlarged copy of the whole photo.
        scale = fit if mode == 'ambient' else max(width / pw, height / ph)
        w, h = pw * scale, ph * scale
        cr.save()
        cr.translate((width - w) / 2, (height - h) / 2)
        cr.scale(w / 64, h / 64)
        Gdk.cairo_set_source_pixbuf(cr, self.samples[key], 0, 0)
        cr.get_source().set_extend(cairo.EXTEND_PAD)
        cr.paint()
        cr.restore()
        brightness = options['brightness'] / 100
        if mode == 'ambient':
            horizontal = w < width - .5
            edge = (1 - (w / width if horizontal else h / height)) / 2
            fade = cairo.LinearGradient(0, 0, width if horizontal else 0, 0 if horizontal else height)
            for position, gain in ((0, .25), (edge, 1), (1 - edge, 1), (1, .25)):
                fade.add_color_stop_rgba(position, 0, 0, 0, 1 - brightness * gain)
            cr.set_source(fade)
        else:
            cr.set_source_rgba(0, 0, 0, 1 - brightness)
        cr.paint()
