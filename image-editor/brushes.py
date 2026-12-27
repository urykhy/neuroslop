"""Stroke presets and Cairo rendering shared by the canvas and brush picker."""
import math
import random
from functools import lru_cache

import cairo


# Initial diameter in image pixels and opacity in percent.
BRUSHES = {'Pen': (4, 100), 'Pencil': (5, 85), 'Soft brush': (40, 65), 'Marker': (22, 45)}


@lru_cache(maxsize=1)
def grain():
    # Stable texture, including after undo, zooming and export.
    rng = random.Random(37)
    tile = cairo.ImageSurface(cairo.FORMAT_A8, 128, 128)
    tile.get_data()[:] = bytes(rng.randrange(16, 256) for _ in range(128*128))
    tile.mark_dirty()
    return tile


def stroke(cr, brush, width, opacity, color, box):
    """Paint the current path without replacing its editable geometry."""
    rgb = tuple(v/255 for v in color)
    alpha = opacity/100
    cr.set_source_rgba(*rgb, alpha)
    if brush == 'Pencil':
        # Restrict the temporary mask to the visible stroke, not the whole image.
        x, y, r, b = box
        path = cr.copy_path()
        cr.new_path()
        cr.rectangle(x-width, y-width, r-x+2*width, b-y+2*width)
        cr.clip()
        cr.push_group()
        cr.append_path(path)
        cr.stroke()
        cr.pop_group_to_source()
        mask = cairo.SurfacePattern(grain())
        mask.set_extend(cairo.EXTEND_REPEAT)
        mask.set_filter(cairo.FILTER_NEAREST)
        mask.set_matrix(cairo.Matrix(x0=-x, y0=-y))
        cr.mask(mask)
    elif brush == 'Soft brush':
        # Nested strokes approximate a soft radial falloff. Compensate for
        # alpha already painted so the center reaches the requested opacity.
        steps = min(24, max(2, math.ceil(width/2)))
        previous = 0
        for i in range(steps, 0, -1):
            target = alpha * (1 + math.cos(math.pi*(i-1)/steps))/2
            cr.set_source_rgba(*rgb, (target-previous)/(1-previous))
            cr.set_line_width(width*i/steps)
            cr.stroke_preserve()
            previous = target
        cr.new_path()
    else:
        cr.stroke()
