"""RGBA base and editable objects. History shares unchanged images and marks."""
import math
import os
import tempfile
from dataclasses import dataclass, field, replace
from functools import cached_property, lru_cache
from pathlib import Path

import cairo
import gi
gi.require_version('Gdk', '3.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Gdk, GdkPixbuf, GLib, Pango, PangoCairo
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from brushes import stroke


FORMATS = {'.png': 'PNG', '.jpeg': 'JPEG', '.jpg': 'JPEG', '.webp': 'WEBP', '.bmp': 'BMP'}
EFFECTS = ('Blur', 'Pixelate', 'Adjust', 'Grayscale')
GLOBAL = ('Adjust', 'Grayscale')
ANNOTATIONS = ('Pen', 'Line', 'Arrow', 'Rectangle', 'Ellipse', 'Text', 'Highlight')
ATTACHABLE = (*ANNOTATIONS, 'Fill', 'Blur', 'Pixelate', 'Eraser')
IDENTITY = (1, 0, 0, 1, 0, 0)


def check_size(size):
    w, h = size
    if not (0 < w <= 32767 and 0 < h <= 32767 and w * h <= 40_000_000):
        raise ValueError('Use up to 40 megapixels and 32,767 pixels per side.')
    return size


def check_image(image):
    check_size(image.size)
    if getattr(image, 'is_animated', False):
        raise ValueError('Animated images are not supported.')


def load(path):
    with Image.open(path, formats=list(set(FORMATS.values()))) as image:
        check_image(image)
        return ImageOps.exif_transpose(image).convert('RGBA')


def thumbnail(path, limit):
    with Image.open(path, formats=list(set(FORMATS.values()))) as image:
        check_image(image)
        w, h = image.size
        if image.getexif().get(274) in (5, 6, 7, 8):  # EXIF orientations that swap axes
            w, h = h, w
        image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
        return ImageOps.exif_transpose(image).convert('RGBA'), f'{w} × {h} px · {image.format}'


def save(image, path, quality=92):
    path = Path(path)
    fmt = FORMATS.get(path.suffix.lower())
    if not fmt:
        raise ValueError('Choose a .png, .jpg, .jpeg, .webp or .bmp filename.')
    if fmt in ('JPEG', 'BMP'):
        opaque = Image.new('RGB', image.size, 'white')
        opaque.paste(image, mask=image.getchannel('A'))
        image = opaque
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        try:
            image.save(out, format=fmt, quality=quality)
            out.close()
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


def pixbuf(image):
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(image.tobytes()),
        GdkPixbuf.Colorspace.RGB, True, 8, *image.size, image.width * 4)


def pixels(buf):
    size = check_size((buf.get_width(), buf.get_height()))
    mode = 'RGBA' if buf.get_has_alpha() else 'RGB'
    return Image.frombytes(mode, size, buf.get_pixels(), 'raw', mode, buf.get_rowstride()).convert('RGBA')


def bounds(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def adjusted(image, brightness, contrast):
    bright = ImageEnhance.Brightness(image).enhance(brightness)
    return ImageEnhance.Contrast(bright).enhance(contrast)


def flood_mask(image, point):
    """Record the connected component, not a flattened copy of the document."""
    before = image.getchannel('A')
    r, g, b, a = image.getpixel(point)
    ImageDraw.floodfill(image, point, (r, g, b, 255-a))
    mask = ImageChops.difference(before, image.getchannel('A')).point(lambda v: 255 if v else 0)
    box = mask.getbbox()
    piece = Image.new('RGBA', (box[2]-box[0], box[3]-box[1]), 'white')
    piece.putalpha(mask.crop(box))
    return box, Bitmap(piece)


@dataclass(frozen=True, eq=False)
class Bitmap:
    image: Image.Image

    @cached_property
    def surface(self):
        return Gdk.cairo_surface_create_from_pixbuf(pixbuf(self.image), 1, None)

    def paint(self, cr):
        cr.set_source_surface(self.surface)
        if cr.get_matrix().xx > 2:
            cr.get_source().set_filter(cairo.FILTER_NEAREST)
        cr.paint()


@dataclass(frozen=True)
class Mark:
    tool: str
    points: tuple
    color: tuple = (32, 34, 41)
    width: int = 4
    text: str = ''
    bitmap: Bitmap = None
    filled: bool = False
    font: str = 'Sans'
    brush: str = 'Pen'
    opacity: int = 100
    matrix: tuple = IDENTITY
    levels: tuple = (1, 1)
    diameter: int = 0  # Blur/Pixelate: zero denotes a rectangular region.
    soft: bool = False
    effects: tuple = ()  # Attached drawings and effects in original bitmap coordinates.
    group: object = None
    visible: bool = True
    # Stable across immutable edits, distinct for duplicates and pasted copies.
    uid: object = field(default_factory=object, compare=False, repr=False)

    def clone(self):
        return replace(self, uid=object(), effects=tuple(e.clone() for e in self.effects))

    def bitmap_matrix(self):
        x, y, r, b = self.local_box
        w, h = self.bitmap.image.size
        matrix = cairo.Matrix(*self.matrix)
        matrix.translate(x, y)
        matrix.scale((r-x)/w, (b-y)/h)
        return matrix

    def world_effect(self, index):
        return self.effects[index].transformed(self.bitmap_matrix())

    def child_at(self, point, margin, tool=None):
        if not self.visible or not self.effects:
            return None
        inside = self.hit(point, 0)
        for i in reversed(range(len(self.effects))):
            effect = self.effects[i]
            if tool and effect.tool != tool:
                continue
            if (inside or effect.tool in ANNOTATIONS) and self.world_effect(i).hit(point, margin):
                return i
        return None

    def edit_effect(self, index, effect):
        effects = list(self.effects)
        if effect is None:
            effects.pop(index)
        else:
            inverse = self.bitmap_matrix()
            inverse.invert()
            local = effect.transformed(inverse)
            if index is None:
                effects.append(local)
            else:
                effects[index] = local
        return replace(self, effects=tuple(effects))

    @cached_property
    def local_box(self):
        return bounds(self.points)

    @cached_property
    def world_points(self):
        transform = cairo.Matrix(*self.matrix)
        return tuple(transform.transform_point(*p) for p in self.points)

    @cached_property
    def box(self):
        if self.matrix == IDENTITY:
            return self.local_box
        if self.diameter or self.tool in ('Line', 'Arrow', 'Pen', 'Highlight', 'Eraser'):
            return bounds(self.world_points)
        x, y, r, b = self.local_box
        transform = cairo.Matrix(*self.matrix)
        return bounds(transform.transform_point(u, v) for u in (x, r) for v in (y, b))

    def transformed(self, transform):
        matrix = cairo.Matrix(*self.matrix).multiply(transform)
        return replace(self, matrix=tuple(matrix))

    @property
    def angle(self):
        return math.degrees(math.atan2(self.matrix[1], self.matrix[0]))

    def rotated(self, degrees):
        x, y, r, b = self.box
        cx, cy = (x+r)/2, (y+b)/2
        matrix = cairo.Matrix()
        matrix.translate(cx, cy)
        matrix.rotate(math.radians(degrees))
        matrix.translate(-cx, -cy)
        mark = self.transformed(matrix)
        return replace(mark, matrix=tuple(round(v, 12) for v in mark.matrix))

    def moved(self, dx, dy):
        if self.matrix != IDENTITY:
            return self.transformed(cairo.Matrix(x0=dx, y0=dy))
        return replace(self, points=tuple((x + dx, y + dy) for x, y in self.points))

    def resized(self, box):
        x, y, r, b = self.box
        X, Y, R, B = box
        if self.matrix != IDENTITY:
            sx = (R-X)/(r-x) if r > x else 1
            sy = (B-Y)/(b-y) if b > y else 1
            if sx <= 0 or sy <= 0:
                return self
            return self.transformed(cairo.Matrix(xx=sx, yy=sy, x0=X-x*sx, y0=Y-y*sy))
        return replace(self, points=tuple((X + (u-x)*(R-X)/max(1, r-x),
                                         Y + (v-y)*(B-Y)/max(1, b-y)) for u, v in self.points))

    def path(self, cr):
        x, y, r, b = self.local_box
        cr.set_line_width(self.diameter or self.width * (4 if self.tool == 'Highlight' else 1))
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        if self.tool == 'Pen' and self.brush == 'Marker' and (x != r or y != b):
            cr.set_line_cap(cairo.LINE_CAP_SQUARE)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        if not self.diameter and self.tool in ('Rectangle', 'Text', 'Pixels', 'Cut', 'Fill', 'Blur', 'Pixelate'):
            cr.rectangle(x, y, r-x, b-y)
        elif self.tool == 'Ellipse':
            cr.save()
            cr.translate((x+r)/2, (y+b)/2)
            cr.scale(max(.5, (r-x)/2), max(.5, (b-y)/2))
            cr.arc(0, 0, 1, 0, math.tau)
            cr.restore()
        else:
            a, end = self.points[0], self.points[-1]
            cr.move_to(*a)
            for point in self.points:
                cr.line_to(*point)
            if self.tool == 'Arrow':
                angle = math.atan2(end[1]-a[1], end[0]-a[0])
                length = min(max(12, self.width*4), math.dist(a, end))
                for side in (-.5, .5):
                    cr.move_to(*end)
                    cr.rel_line_to(-length*math.cos(angle+side), -length*math.sin(angle+side))

    def hit(self, point, margin):
        if not self.visible or self.tool in GLOBAL:
            return False
        if self.matrix != IDENTITY:
            inverse = cairo.Matrix(*self.matrix)
            inverse.invert()
            point = inverse.transform_point(*point)
            margin *= math.hypot(*inverse.transform_distance(1, 0))
        if self.tool == 'Fill':
            x, y, r, b = self.local_box
            u, v = point
            if not (x <= u < r and y <= v < b):
                return False
            image = self.bitmap.image
            return image.getpixel((int((u-x)*image.width/(r-x)), int((v-y)*image.height/(b-y))))[3] > 0
        cr = cairo.Context(cairo.RecordingSurface(cairo.CONTENT_ALPHA, None))
        self.path(cr)
        if not self.diameter and self.tool in ('Text', 'Pixels', 'Cut', 'Blur', 'Pixelate'):
            return cr.in_fill(*point)
        cr.set_line_width(cr.get_line_width() + margin*2)
        return cr.in_stroke(*point) or (self.filled and cr.in_fill(*point))

    def draw(self, cr):
        cr.save()
        if self.tool == 'Pixels':
            self.draw_image(cr)
            cr.restore()
            return
        cr.transform(cairo.Matrix(*self.matrix))
        self.path(cr)
        if self.tool in ('Eraser', 'Cut'):
            cr.set_operator(cairo.OPERATOR_DEST_OUT)
        cr.set_source_rgba(*(c/255 for c in self.color), self.opacity/100)
        if self.tool == 'Pen':
            stroke(cr, self.brush, self.width, self.opacity, self.color, self.local_box)
        elif self.tool in ('Text', 'Fill'):
            cr.clip()
            x, y, r, b = self.local_box
            cr.translate(x, y)
            if self.tool == 'Fill':
                w, h = self.bitmap.image.size
                cr.scale((r-x)/w, (b-y)/h)
                cr.mask_surface(self.bitmap.surface)
            else:
                layout = PangoCairo.create_layout(cr)
                font = Pango.FontDescription(self.font)
                font.set_absolute_size(self.width * Pango.SCALE)
                layout.set_font_description(font)
                layout.set_width(int((r-x)*Pango.SCALE))
                layout.set_wrap(Pango.WrapMode.WORD_CHAR)
                layout.set_text(self.text, -1)
                cr.move_to(0, 0)
                PangoCairo.show_layout(cr, layout)
        elif self.filled or self.tool == 'Cut':
            cr.fill()
        else:
            cr.stroke()
        cr.restore()

    def draw_image(self, cr):
        cr.transform(self.bitmap_matrix())
        if self.effects and self.opacity < 100:
            cr.push_group()
        # Only rasterize through the last clipped effect. Subsequent annotations
        # remain vector strokes, including the part outside the bitmap.
        split = max((i+1 for i, m in enumerate(self.effects)
                     if m.visible and m.tool not in ANNOTATIONS), default=0)
        prefix = self.effects[:split]
        bitmap = effected_bitmap(self.bitmap, prefix) if prefix else self.bitmap
        cr.set_source_surface(bitmap.surface)
        cr.paint_with_alpha(1 if self.effects else self.opacity/100)
        if any(m.visible and m.tool in ANNOTATIONS for m in prefix):
            # Earlier annotations are already painted inside the filtered image.
            cr.save()
            x, y, r, b = cr.clip_extents()
            cr.rectangle(x, y, r-x, b-y)
            cr.rectangle(0, 0, *bitmap.image.size)
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.clip()
            for m in prefix:
                if m.visible and m.tool in ANNOTATIONS:
                    m.draw(cr)
            cr.restore()
        for m in self.effects[split:]:
            if m.visible:
                m.draw(cr)
        if self.effects and self.opacity < 100:
            cr.pop_group_to_source()
            cr.paint_with_alpha(self.opacity/100)


@dataclass(frozen=True)
class Frame:
    base: Bitmap
    marks: tuple = ()

    @property
    def size(self):
        return self.base.image.size

    def edit(self, index, mark):
        marks = list(self.marks)
        if index is None:
            marks.append(mark)
        elif mark is None:
            marks.pop(index)
        else:
            marks[index] = mark
        return replace(self, marks=tuple(marks))

    def image_at(self, point):
        for i in reversed(range(len(self.marks))):
            mark = self.marks[i]
            if mark.tool == 'Pixels' and mark.hit(point, 0):
                return i
        return None

    def drawing_parent(self, tool, start, end=None):
        if tool not in ATTACHABLE:
            return None
        if tool == 'Arrow' and end is not None:
            tip = self.image_at(end)
            if tip is not None:
                return tip
        return self.image_at(start)

    def attach(self, index, parent):
        mark = self.marks[index]
        if mark.tool not in ATTACHABLE or self.marks[parent].tool != 'Pixels':
            raise ValueError('Choose a drawing and a target image.')
        frame = self.add_drawing(replace(mark, group=None), parent)
        return frame.edit(index, None), parent - int(index < parent)

    def add_drawing(self, mark, parent=None):
        if parent is None:
            return self.edit(None, mark)
        return self.edit(parent, self.marks[parent].edit_effect(None, mark))

    def members(self, index):
        group = self.marks[index].group
        if group is None:
            return {index}
        return {i for i, mark in enumerate(self.marks) if mark.group is group}

    def rasterize(self, indices):
        # Render only the selected stack on transparency. Do not bake in the
        # background or neighboring objects, or crop away transparent margins
        # until rendering is complete.
        selected = tuple(self.marks[i] for i in sorted(indices))
        image = Frame(Bitmap(Image.new('RGBA', self.size)), selected).render()
        box = image.getbbox()
        if not box:
            raise ValueError('Select visible artwork or an image along with the effects.')
        merged = Mark('Pixels', (box[:2], box[2:]), bitmap=Bitmap(image.crop(box)))
        top = max(indices)
        marks = [m for i, m in enumerate(self.marks) if i not in indices]
        index = top + 1 - len(indices)
        marks.insert(index, merged)
        return replace(self, marks=tuple(marks)), index

    def object_image(self, marks):
        # Never include unrelated canvas content in a clipboard image.
        if any(m.tool not in (*EFFECTS, 'Eraser', 'Cut') for m in marks):
            isolated = Frame(Bitmap(Image.new('RGBA', self.size)), marks).render()
            box = isolated.getbbox()
            if box:
                return isolated.crop(box)
        # Effects alone have no ink. Expose only their visible affected area.
        if any(m.tool in EFFECTS for m in marks):
            image = self.render()
            coverage = Image.new('L', self.size)
            for mark in marks:
                if mark.tool in GLOBAL:
                    return image
                if mark.tool in EFFECTS:
                    box, mask = effect_mask(mark, self.size)
                    if box:
                        if mask is None:
                            coverage.paste(255, box)
                        else:
                            coverage.paste(ImageChops.lighter(coverage.crop(box), mask), box)
            if coverage.getbbox():
                image.putalpha(ImageChops.multiply(image.getchannel('A'), coverage))
                return image.crop(coverage.getbbox())
        return Image.new('RGBA', (1, 1))

    def modify(self, indices, operation):
        return replace(self, marks=tuple(operation(m) if i in indices else m
                                         for i, m in enumerate(self.marks)))

    def composite(self):
        # Only the prefix through the last filter needs pixel processing. Keep
        # later drawing previews fast and retain every source object in history.
        visible = tuple(m for m in self.marks if m.visible)
        for i in reversed(range(len(visible))):
            if visible[i].tool in EFFECTS:
                return filtered(self.base, visible[:i+1]), visible[i+1:]
        return self.base, visible

    def draw(self, cr):
        cr.save()
        cr.rectangle(0, 0, *self.size)
        cr.clip()
        base, marks = self.composite()
        erasing = any(m.tool in ('Eraser', 'Cut') for m in marks)
        if erasing:
            cr.push_group()
        base.paint(cr)
        for mark in marks:
            mark.draw(cr)
        if erasing:
            cr.pop_group_to_source()
            cr.paint()
        cr.restore()

    def render(self):
        base, marks = self.composite()
        if not marks:
            return base.image.copy()
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, *self.size)
        self.draw(cairo.Context(surface))
        return pixels(Gdk.pixbuf_get_from_surface(surface, 0, 0, *self.size))

    def crop(self, box):
        x, y, _, _ = box
        return Frame(Bitmap(self.base.image.crop(box)), tuple(m.moved(-x, -y) for m in self.marks))

    def lift(self, box, delete=False):
        cleared = self.edit(None, Mark('Cut', (box[:2], box[2:])))
        if delete:
            return cleared
        piece = self.render().crop(box)
        return cleared.edit(None, Mark('Pixels', (box[:2], box[2:]), bitmap=Bitmap(piece)))

    def transform(self, image, degrees=0, flip=None):
        w, h = self.size
        nw, nh = check_size(image.size)
        matrix = cairo.Matrix()
        matrix.translate(nw/2, nh/2)
        if degrees:
            matrix.rotate(math.radians(degrees))
        elif flip is not None:
            matrix.scale(-1 if flip else 1, 1 if flip else -1)
        else:
            matrix.scale(nw/w, nh/h)
        matrix.translate(-w/2, -h/2)
        if degrees and degrees % 90 == 0:
            # Keep right-angle boundaries on exact pixels for region filters.
            matrix = cairo.Matrix(*(round(v, 10) for v in matrix))
        return Frame(Bitmap(image), tuple(m.transformed(matrix) for m in self.marks))


def copies(marks, dx, dy):
    """Copies share immutable pixels, but never share group membership."""
    groups = {}
    result = []
    for mark in marks:
        mark = mark.clone()
        if mark.group is not None:
            mark = replace(mark, group=groups.setdefault(mark.group, object()))
        result.append(mark if mark.tool in GLOBAL else mark.moved(dx, dy))
    return tuple(result)


@lru_cache(maxsize=2)
def effected_bitmap(bitmap, effects):
    return Bitmap(Frame(bitmap, effects).render())


@lru_cache(maxsize=1)
def filtered(base, marks):
    """Replay effects in stacking order, sampling only the objects below each."""
    start = 0
    for i, mark in enumerate(marks):
        if mark.tool not in EFFECTS:
            continue
        image = Frame(base, marks[start:i]).render()
        start = i+1
        if mark.tool in GLOBAL:
            result = (adjusted(image, *mark.levels) if mark.tool == 'Adjust'
                      else image.convert('LA').convert('RGBA'))
            image = Image.blend(image, result, mark.opacity/100) if mark.opacity < 100 else result
        else:
            apply_region(image, mark)
        base = Bitmap(image)
    return base


def effect_mask(mark, size):
    x, y, r, b = mark.box
    if mark.diameter:
        xx, yx, xy, yy, _, _ = mark.matrix
        dx = mark.diameter*math.hypot(xx, xy)/2
        dy = mark.diameter*math.hypot(yx, yy)/2
        x, y, r, b = x-dx, y-dy, r+dx, b+dy
    x, y = max(0, math.floor(x)), max(0, math.floor(y))
    r, b = min(size[0], math.ceil(r)), min(size[1], math.ceil(b))
    if r <= x or b <= y:
        return None, None
    mask = None
    if mark.diameter or mark.matrix != IDENTITY:
        surface = cairo.ImageSurface(cairo.FORMAT_A8, r-x, b-y)
        cr = cairo.Context(surface)
        cr.translate(-x, -y)
        cr.transform(cairo.Matrix(*mark.matrix))
        mark.path(cr)
        if mark.diameter:
            cr.stroke()
        else:
            cr.fill()
        surface.flush()
        mask = Image.frombytes('L', (r-x, b-y), bytes(surface.get_data()), 'raw', 'L', surface.get_stride())
        if mark.soft and mark.diameter:
            padding = math.ceil(mark.diameter/3)
            padded = ImageOps.expand(mask, padding)
            feathered = padded.filter(ImageFilter.GaussianBlur(mark.diameter/8))
            mask = ImageChops.multiply(mask, ImageOps.crop(feathered, padding))
    return (x, y, r, b), mask


def effect_piece(image, mark):
    box, mask = effect_mask(mark, image.size)
    if box is None:
        return None, None
    piece = image.crop(box)
    if mark.tool == 'Blur':
        result = piece.filter(ImageFilter.GaussianBlur(mark.width))
    else:
        small = tuple(max(1, n//mark.width) for n in piece.size)
        result = piece.resize(small, Image.Resampling.BOX).resize(piece.size, Image.Resampling.NEAREST)
    if mark.opacity < 100:
        result = Image.blend(piece, result, mark.opacity/100)
    if mask is not None:
        result = Image.composite(result, piece, mask)
    return box, result


def apply_region(image, mark):
    box, result = effect_piece(image, mark)
    if box:
        image.paste(result, box)


class Document:
    def __init__(self, image):
        check_size(image.size)
        self.frame = self.saved = Frame(Bitmap(image))
        self.past, self.future = [], []

    def commit(self, frame):
        if frame == self.frame:
            return
        self.past.append(self.frame)
        self.frame = frame
        self.future.clear()
        # Count shared rasters once, allowing for their cached Cairo surfaces.
        seen = set()
        budget = 256 << 20
        for i, old in enumerate(reversed(self.past)):
            for bitmap in [old.base, *(m.bitmap for m in old.marks if m.bitmap)]:
                if bitmap not in seen:
                    seen.add(bitmap)
                    budget -= math.prod(bitmap.image.size) * 8
            if i and (budget < 0 or i >= 250):
                del self.past[:-i]
                break

    def undo(self, redo=False):
        source, target = (self.future, self.past) if redo else (self.past, self.future)
        if source:
            target.append(self.frame)
            self.frame = source.pop()

    def jump(self, index):
        if not 0 <= index <= len(self.past)+len(self.future):
            raise IndexError(index)
        while len(self.past) != index:
            self.undo(redo=len(self.past) < index)

    def timeline(self):
        frames = [*self.past, self.frame, *reversed(self.future)]
        live = {mark.uid: (i, None) for i, mark in enumerate(self.frame.marks)}
        for i, mark in enumerate(self.frame.marks):
            live.update((effect.uid, (i, j)) for j, effect in enumerate(mark.effects))
        for i, frame in enumerate(frames):
            label, targets = describe_change(frames[i-1], frame) if i else ('Earliest available state', ())
            if frame is self.saved:
                label += '  ·  Saved'
            yield label, tuple(live[m.uid] for m in targets if m.uid in live)


def describe_change(before, after):
    if before.base is not after.base:
        return 'Image transform · %d × %d' % after.size, ()
    return describe_marks(before.marks, after.marks)


def describe_marks(old, new):
    previous = {m.uid: m for m in old}
    added = [m for m in new if m.uid not in previous]
    if added:
        if len(added) == 2 and [m.tool for m in added] == ['Cut', 'Pixels']:
            return 'Move pixels', added[1:]
        if len(added) == 1:
            names = {'Pixels': 'Paste image', 'Cut': 'Cut pixels', 'Adjust': 'Brightness and contrast'}
            name = names.get(added[0].tool, 'Add ' + added[0].tool)
            return ('Rasterize' if len(new) <= len(old) else name), added
        return 'Add objects', added
    if len(new) < len(old):
        return 'Delete objects', ()
    changed = [m for m in new if m != previous[m.uid]]
    if not changed:
        return 'Reorder objects', [b for a, b in zip(old, new) if a.uid is not b.uid]
    b = changed[0]
    a = previous[b.uid]
    if a.group is not b.group:
        return ('Group' if b.group else 'Ungroup'), changed
    if len(changed) > 1:
        return 'Edit objects', changed
    if a.effects != b.effects:
        label, targets = describe_marks(a.effects, b.effects)
        return label + ' · attached', targets
    if a.visible != b.visible:
        return ('Show ' if b.visible else 'Hide ') + b.tool, changed
    name = 'image' if b.tool == 'Pixels' else b.tool
    if a.angle != b.angle:
        return 'Rotate ' + name, changed
    if a.box != b.box:
        x, y, r, bottom = a.box
        X, Y, R, B = b.box
        moved = math.isclose(r-x, R-X, abs_tol=1e-8) and math.isclose(bottom-y, B-Y, abs_tol=1e-8)
        return ('Move ' if moved else 'Resize ') + name, changed
    return 'Edit ' + name, changed
