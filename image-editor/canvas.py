import math
from dataclasses import replace

import cairo
import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gdk, Gtk

from brushes import BRUSHES
from document import GLOBAL, IDENTITY, Bitmap, Mark, bounds, effect_piece, flood_mask


def pattern(size, dots=False):
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    if dots:
        cr.set_source_rgba(.48, .47, .55, .35)
        cr.arc(size/2, size/2, 1, 0, math.tau)
    else:
        cr.set_source_rgb(.97, .97, .97)
        cr.paint()
        cr.set_source_rgb(.85, .85, .86)
        cr.rectangle(0, 0, size/2, size/2)
        cr.rectangle(size/2, size/2, size/2, size/2)
    cr.fill()
    tile = cairo.SurfacePattern(surface)
    tile.set_extend(cairo.EXTEND_REPEAT)
    return tile


def size_preview(width, height, transparent):
    """Show the proposed canvas proportions without allocating a full image."""
    area = Gtk.DrawingArea(width_request=144, height_request=126)
    area.get_style_context().add_class('preview')
    area.get_accessible().set_name('Canvas proportions')
    dots, checker = pattern(14, True), pattern(12)

    def draw(widget, cr):
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        Gtk.render_background(widget.get_style_context(), cr, 0, 0, w, h)
        cr.set_source(dots)
        cr.paint()
        iw, ih = width.get_value(), height.get_value()
        scale = min((w-32)/iw, (h-32)/ih)
        pw, ph = max(1, round(iw*scale)), max(1, round(ih*scale))
        cr.rectangle((w-pw)//2, (h-ph)//2, pw, ph)
        if transparent.get_active():
            cr.set_source(checker)
        else:
            cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_line_width(1.5)
        cr.set_source_rgb(.43, .37, .82)
        cr.stroke()

    area.connect('draw', draw)
    for field in (width, height):
        field.connect('value-changed', lambda _: area.queue_draw())
    transparent.connect('toggled', lambda _: area.queue_draw())
    return area


def corners(box):
    x, y, r, b = box
    return [(x, y), (r, y), (r, b), (x, b)]


def aligned_point(start, point, square=False):
    x, y = start
    dx, dy = point[0]-x, point[1]-y
    if square:
        length = max(abs(dx), abs(dy))
    else:
        # Halfway between the horizontal and diagonal directions is 22.5°.
        threshold = math.tan(math.pi/8)
        if abs(dy) <= abs(dx)*threshold:
            return point[0], y
        if abs(dx) <= abs(dy)*threshold:
            return x, point[1]
        length = round((abs(dx)+abs(dy))/2)
    return x + (length if dx >= 0 else -length), y + (length if dy >= 0 else -length)


def proportional_box(box, edge, dx, dy, ratio, limits=None):
    """Keep the opposite corner (or midpoint of the opposite edge) fixed."""
    x, y, r, b = box
    ex, ey = edge
    if not (dx*ex or dy*ey):
        return box
    if ex and (not ey or abs(dx) >= abs(dy)):
        width = r-x + ex*dx
    else:
        width = (b-y + ey*dy)*ratio
    width = max(1, ratio, width)
    if limits:
        w, h = limits
        max_w = r if ex < 0 else w-x if ex > 0 else min(x+r, 2*w-x-r)
        max_h = b if ey < 0 else h-y if ey > 0 else min(y+b, 2*h-y-b)
        width = min(width, max_w, max_h*ratio)
    height = max(1, round(width/ratio))
    width = max(1, round(width))
    left = r-width if ex < 0 else x if ex > 0 else (x+r-width)//2
    top = b-height if ey < 0 else y if ey > 0 else (y+b-height)//2
    return left, top, left+width, top+height


class Canvas(Gtk.DrawingArea):
    def __init__(self, editor):
        super().__init__(can_focus=True, hexpand=True, vexpand=True)
        self.editor = editor
        self.tool = 'Select'
        self.link_drawings = True
        self.color = (32, 34, 41)
        self.width = 4
        self.brush = 'Pen'
        self.brush_settings = BRUSHES.copy()
        self.effect_modes = {'Blur': 'Brush', 'Pixelate': 'Brush'}
        self.diameters = {'Blur': 40, 'Pixelate': 40}
        self.strengths = {'Blur': 6, 'Pixelate': 12}
        self.soft = False
        self.opacities = {'Highlight': 34}
        self.hover = None
        self.font_size = 28
        self.font = 'Sans'
        self.adjustment = None
        self.filled = False
        self.ratio = None
        self.zoom = 1
        self.pan = (0, 0)
        self.panning = None
        self.space = False
        self.dots, self.checker = pattern(18, True), pattern(20)
        self.reset()
        events = Gdk.EventMask
        self.add_events(events.BUTTON_PRESS_MASK | events.BUTTON_RELEASE_MASK | events.LEAVE_NOTIFY_MASK |
                        events.POINTER_MOTION_MASK | events.SCROLL_MASK | events.SMOOTH_SCROLL_MASK)
        for signal, handler in [('draw', self.draw), ('scroll-event', self.scroll),
                                ('button-press-event', self.press), ('motion-notify-event', self.motion),
                                ('button-release-event', self.release), ('leave-notify-event', self.leave)]:
            self.connect(signal, handler)

    @property
    def frame(self):
        return self.editor.doc.frame

    def reset(self):
        self.index = self.region = self.preview = self.drag = None
        self.child = self.attach_to = None
        self.inside_group = None
        self.extra = set()
        self.toggle_index = None
        self.locked_ratio = None
        self.ready = False
        self.source = None
        self.points = []
        self.effect_source = None
        self.queue_draw()

    @property
    def selected(self):
        if self.index is None:
            return None
        return self.target(self.preview or self.frame)

    def target(self, frame):
        mark = frame.marks[self.index]
        return mark if self.child is None else mark.world_effect(self.child)

    def modify_selection(self, frame, operation):
        if self.child is None:
            return frame.modify(self.indices, operation)
        parent = frame.marks[self.index]
        effect = operation(parent.world_effect(self.child))
        return frame.edit(self.index, parent.edit_effect(self.child, effect))

    @property
    def indices(self):
        return self.extra | {self.index} if self.index is not None else set()

    def select_indices(self, indices):
        self.child = None
        self.extra = set(indices)
        self.index = max(self.extra, default=None)
        self.extra.discard(self.index)
        self.locked_ratio = None

    @property
    def opacity(self):
        return self.opacities.get(self.tool, 100)

    @property
    def brush_diameter(self):
        if self.tool == 'Pen':
            return self.brush_settings[self.brush][0]
        if self.effect_modes.get(self.tool) == 'Brush':
            return self.diameters[self.tool]
        return 0

    @property
    def can_rotate(self):
        return not self.extra and ((self.selected is not None and self.selected.tool == 'Pixels') or
                                   (self.tool == 'Area' and self.region is not None))

    def rotation_handle(self):
        if not self.can_rotate:
            return None
        points = self.handles(self.selection_box) if self.selected else corners(self.region)
        a, b, _, d = points
        x, y = (a[0]+b[0])/2, (a[1]+b[1])/2
        length = math.dist(a, d)
        if not length:
            return None
        offset = 26/(self.zoom*length)
        dx, dy = (a[0]-d[0])*offset, (a[1]-d[1])*offset
        # A full-canvas paste can put the handle behind the top toolbar.
        if self.drag == 'rotate':
            inward = self.rotation_inward
        else:
            left, top, right, bottom = self.editor.insets()
            ox, oy = self.origin
            px, py = ox+(x+dx)*self.zoom, oy+(y+dy)*self.zoom
            inward = length*self.zoom > 90 and not (
                left <= px <= self.get_allocated_width()-right and top <= py <= self.get_allocated_height()-bottom)
            self.rotation_inward = inward
        return (x, y), (x-dx, y-dy) if inward else (x+dx, y+dy)

    def on_rotation_handle(self, event):
        handle = self.rotation_handle()
        if not handle:
            return False
        ox, oy = self.origin
        x, y = handle[1]
        return math.hypot(event.x-ox-x*self.zoom, event.y-oy-y*self.zoom) <= 10

    def preview_rotation(self, degrees):
        # An area stays a plain outline until a nonzero rotation is requested.
        if abs(math.remainder(degrees, 360)) < 1e-8:
            self.preview = None
            if self.region:
                self.index = None
        else:
            if self.region:
                if self.source is self.frame:
                    self.source = self.frame.lift(self.region)
                self.index = len(self.source.marks)-1
            mark = self.source.marks[self.index]
            self.preview = self.source.edit(self.index, mark.rotated(degrees))
        self.queue_draw()
        self.editor.status()

    def snap_rotation(self, shift):
        degrees = self.rotation_delta
        if shift:
            degrees = round((self.rotation_base+degrees)/15)*15-self.rotation_base
        self.preview_rotation(degrees)

    def cancel_rotation(self):
        if self.region:
            self.index = None
        self.preview = self.source = self.drag = None
        self.editor.refresh()

    def commit_preview(self):
        frame, indices, ratio = self.preview, self.indices, self.locked_ratio
        child, inside = self.child, self.inside_group
        self.editor.commit(frame)
        if indices:
            if self.tool != 'Text':
                self.tool = 'Select'
            self.select_indices(indices)
            self.child, self.inside_group = child, inside
            self.locked_ratio = ratio
        self.editor.refresh()

    @property
    def selection_box(self):
        mark = self.selected
        if not mark:
            return self.region
        if mark.tool in GLOBAL:
            return None
        if self.extra:
            marks = (self.preview or self.frame).marks
            return bounds(p for i in self.indices for p in corners(marks[i].box))
        if mark.diameter or mark.tool in ('Pen', 'Highlight', 'Eraser'):
            # Keep handles clear of the paint, including dots and straight strokes.
            x, y, r, b = mark.box
            pad = (mark.diameter or mark.width)*(2 if mark.tool == 'Highlight' else .5) + 5/self.zoom
            return x-pad, y-pad, r+pad, b+pad
        return mark.box

    @property
    def origin(self):
        w, h = self.frame.size
        return ((self.get_allocated_width()-w*self.zoom)/2 + self.pan[0],
                (self.get_allocated_height()-h*self.zoom)/2 + self.pan[1])

    def fit(self, enlarge=True):
        w, h = self.frame.size
        left, top, right, bottom = self.editor.insets()
        self.pan = ((left-right)/2, (top-bottom)/2)
        self.zoom = max(.001, min((self.get_allocated_width()-left-right)/w,
                                 (self.get_allocated_height()-top-bottom)/h, 32 if enlarge else 1))
        self.editor.refresh()

    def pointer_anchor(self):
        window = self.get_window()
        if window:
            pointer = self.get_display().get_default_seat().get_pointer()
            _, x, y, _ = window.get_device_position(pointer)
            if 0 <= x < self.get_allocated_width() and 0 <= y < self.get_allocated_height():
                return x, y
        return self.get_allocated_width()/2, self.get_allocated_height()/2

    def scale(self, value, anchor=None):
        zoom = max(.001, min(64, value))
        factor = zoom / self.zoom
        x, y = anchor if anchor is not None else self.pointer_anchor()
        # Pan offsets the image center, so scale that center around the pointer.
        cx = self.get_allocated_width()/2 + self.pan[0]
        cy = self.get_allocated_height()/2 + self.pan[1]
        self.pan = (self.pan[0]+(x-cx)*(1-factor), self.pan[1]+(y-cy)*(1-factor))
        self.zoom = zoom
        self.editor.refresh()

    def scroll(self, widget, event):
        self.editor.finish_text()
        if event.direction == Gdk.ScrollDirection.SMOOTH:
            delta = event.delta_y
        else:
            delta = -1 if event.direction == Gdk.ScrollDirection.UP else 1
        self.scale(self.zoom * 1.2**(-delta), (event.x, event.y))
        return True

    def point(self, event):
        x, y = self.origin
        return round((event.x-x)/self.zoom), round((event.y-y)/self.zoom)

    def clamp(self, p):
        return tuple(max(0, min(v, limit)) for v, limit in zip(p, self.frame.size))

    def leave(self, *_):
        if self.hover:
            self.hover = None
            self.queue_draw()

    def draw(self, widget, cr):
        cr.save()
        self.draw_workspace(cr)
        cr.restore()
        if self.brush_diameter and self.hover and not self.panning:
            radius = self.brush_diameter*self.zoom/2
            cr.arc(*self.hover, radius, 0, math.tau)
            cr.set_line_width(3)
            cr.set_source_rgba(1, 1, 1, .8)
            cr.stroke_preserve()
            cr.set_line_width(1)
            cr.set_source_rgba(0, 0, 0, .85)
            cr.stroke()

    def draw_workspace(self, cr):
        cr.set_source(self.dots)
        cr.paint()
        ox, oy = self.origin
        w, h = self.frame.size
        z = self.zoom
        cr.rectangle(ox-1, oy-1, w*z+2, h*z+2)
        cr.set_source_rgba(.15, .14, .2, .19)
        cr.fill()
        cr.rectangle(ox, oy, w*z, h*z)
        cr.set_source(self.checker)
        cr.fill()
        cr.translate(ox, oy)
        cr.scale(z, z)
        if self.adjustment is not None:
            cr.rectangle(0, 0, w, h)
            cr.clip()
            cr.scale(w/self.adjustment.image.width, h/self.adjustment.image.height)
            self.adjustment.paint(cr)
            return
        frame = self.preview or self.frame
        if self.effect_source is not None and self.preview:
            # Only filter the stroke's bounding patch while the pointer moves.
            box, piece = effect_piece(self.effect_source.image, frame.marks[-1])
            cr.push_group()
            self.effect_source.paint(cr)
            if box:
                cr.save()
                cr.translate(*box[:2])
                cr.set_antialias(cairo.ANTIALIAS_NONE)
                cr.rectangle(0, 0, *piece.size)
                cr.clip()
                cr.set_operator(cairo.OPERATOR_SOURCE)
                cr.set_source_surface(Bitmap(piece).surface)
                cr.get_source().set_extend(cairo.EXTEND_PAD)
                if z > 2:
                    cr.get_source().set_filter(cairo.FILTER_NEAREST)
                cr.paint()
                cr.restore()
            cr.pop_group_to_source()
            cr.paint()
            return
        if self.editor.text_edit:
            index, mark, _, _ = self.editor.text_edit
            if index is not None:
                if self.child is not None:
                    frame = self.modify_selection(frame, lambda _: None)
                else:
                    frame = frame.edit(index, None)
            box = mark.box
        else:
            box = self.selection_box
        frame.draw(cr)
        if not box:
            return
        x, y, r, b = box
        if self.extra:
            cr.set_source_rgba(.38, .32, .91, .8)
            cr.set_line_width(1/z)
            cr.set_dash([3/z, 3/z])
            for i in self.indices:
                a, d, u, v = frame.marks[i].box
                cr.rectangle(a, d, u-a, v-d)
                cr.stroke()
            cr.set_dash([])
        if self.tool == 'Crop':
            cr.rectangle(0, 0, w, h)
            cr.rectangle(x, y, r-x, b-y)
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.set_source_rgba(.08, .08, .13, .52)
            cr.fill()
        if self.can_rotate and self.selected:
            outline = self.handles(box)
            cr.move_to(*outline[0])
            for corner in outline[1:]:
                cr.line_to(*corner)
            cr.close_path()
        else:
            cr.rectangle(x, y, r-x, b-y)
        cr.set_source_rgb(1, 1, 1)
        cr.set_line_width(3/z)
        cr.stroke_preserve()
        cr.set_source_rgb(.38, .32, .91)
        cr.set_line_width(1.5/z)
        if self.tool == 'Area' and not self.ready and not self.selected:
            cr.set_dash([5/z, 3/z])
        cr.stroke()
        cr.set_dash([])
        handle = self.rotation_handle()
        if handle:
            stem, tip = handle
            cr.move_to(*stem)
            cr.line_to(*tip)
            cr.stroke()
            cr.arc(*tip, 7/z, 0, math.tau)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(.38, .32, .91)
            cr.stroke()
            cr.arc(*tip, 3/z, 0, math.tau)
            cr.fill()
        for a, d in self.handles(box):
            cr.rectangle(a-4/z, d-4/z, 8/z, 8/z)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(.38, .32, .91)
            cr.stroke()

    def handles(self, box):
        if self.extra:
            return corners(box) if box[2] > box[0] and box[3] > box[1] else []
        if self.selected and self.selected.tool == 'Pixels':
            matrix = cairo.Matrix(*self.selected.matrix)
            return [matrix.transform_point(*p) for p in corners(self.selected.local_box)]
        if self.tool == 'Area' and self.region:
            if self.ready:
                return []
            x, y, r, b = box
            extra = []
            if (r-x)*self.zoom > 32:
                extra.extend([((x+r)/2, y), ((x+r)/2, b)])
            if (b-y)*self.zoom > 32:
                extra.extend([(x, (y+b)/2), (r, (y+b)/2)])
            return corners(box) + extra
        if self.selected and self.selected.tool in ('Arrow', 'Line'):
            return self.selected.world_points
        return corners(box)

    def handle(self, p, box):
        if box and self.tool != 'Area':
            points = self.handles(box)
            if not points:
                return None
            i = min(range(len(points)), key=lambda k: math.dist(points[k], p))
            if math.dist(points[i], p)*self.zoom <= 8:
                return points[i-len(points)//2]

    def area_edge(self, point):
        if self.tool != 'Area' or not self.region or self.ready:
            return None
        x, y, r, b = self.region
        px, py = point
        tx, ty = min(7/self.zoom, (r-x)/4), min(7/self.zoom, (b-y)/4)
        if x-tx <= px <= r+tx and y-ty <= py <= b+ty:
            dx = -1 if px <= x+tx else 1 if px >= r-tx else 0
            dy = -1 if py <= y+ty else 1 if py >= b-ty else 0
            if dx or dy:
                return dx, dy

    def adjust_area(self, box, dx, dy, edge=None, shift=False):
        x, y, r, b = box
        w, h = self.frame.size
        if edge is None:
            dx, dy = max(-x, min(dx, w-r)), max(-y, min(dy, h-b))
            self.region = x+dx, y+dy, r+dx, b+dy
        elif self.locked_ratio or shift:
            ratio = self.locked_ratio or (r-x)/(b-y)
            self.region = proportional_box(box, edge, dx, dy, ratio, self.frame.size)
        else:
            ex, ey = edge
            if ex < 0:
                x = max(0, min(r-1, x+dx))
            if ex > 0:
                r = min(w, max(x+1, r+dx))
            if ey < 0:
                y = max(0, min(b-1, y+dy))
            if ey > 0:
                b = min(h, max(y+1, b+dy))
            self.region = x, y, r, b
        self.queue_draw()
        self.editor.status()

    def arm_move(self):
        if self.tool == 'Area' and self.region:
            self.drag = None
            self.ready = True
            self.grab_focus()
            self.editor.refresh()

    def drawing_at(self, p):
        margin = 4/self.zoom
        for i in reversed(range(len(self.frame.marks))):
            mark = self.frame.marks[i]
            if self.tool == 'Text':
                child = mark.child_at(p, margin, 'Text')
                if child is not None or (mark.tool == 'Text' and mark.hit(p, margin)):
                    return i, child
            elif mark.hit(p, margin) or mark.child_at(p, margin) is not None:
                return i, None
        return None, None

    def press(self, widget, event):
        if self.editor.text_edit:
            self.editor.finish_text()
            return True
        self.grab_focus()
        if event.button == 3 and not self.drag:
            self.editor.object_menu(event)
            return True
        if event.button == 2 or (event.button == 1 and self.space):
            self.panning = (event.x-self.pan[0], event.y-self.pan[1])
            return True
        if event.button != 1:
            return False
        p = self.point(event)
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
            if self.tool == 'Area' and self.region and self.inside(p):
                self.arm_move()
            elif self.tool == 'Select' and self.index is not None:
                self.drag = self.preview = None
                for i in sorted(self.indices, reverse=True):
                    mark = self.frame.marks[i]
                    child = mark.child_at(p, 4/self.zoom)
                    if child is None and not mark.hit(p, 4/self.zoom):
                        continue
                    if mark.group is not None and self.inside_group is not mark.group:
                        self.editor.select_member(i)
                    elif mark.effects:
                        self.editor.select_member(i, child)
                        if child is not None and self.selected.tool == 'Text':
                            self.editor.text(self.selected, i)
                    elif mark.tool == 'Text' and not self.extra:
                        self.editor.text(mark, i)
                    break
            elif not self.extra and self.selected and self.selected.tool == 'Text':
                self.drag = None
                self.editor.text(self.selected, self.index)
            return True
        opposite = self.handle(p, self.selection_box)
        self.start = p
        self.source = self.frame
        self.toggle_index = None
        if self.on_rotation_handle(event):
            x, y, r, b = self.selection_box
            ox, oy = self.origin
            cx, cy = ox+(x+r)*self.zoom/2, oy+(y+b)*self.zoom/2
            self.rotation_center = cx, cy
            self.rotation_start = math.atan2(event.y-cy, event.x-cx)
            self.rotation_base = self.selected.angle if self.selected else 0
            self.rotation_delta = 0
            self.drag = 'rotate'
            return True
        self.edge = self.area_edge(p)
        if self.edge:
            self.original = self.region
            self.drag = 'shift'
        elif opposite is not None:
            self.start = opposite
            self.grip = p
            self.original = self.selection_box
            self.drag = 'resize' if self.selected else 'region'
        elif self.region and self.inside(p):
            self.drag = 'lift' if self.ready else 'shift'
            self.original = self.region
        elif self.tool in ('Select', 'Text'):
            if self.child is not None and self.selected.hit(p, 4/self.zoom):
                self.drag = 'move'
                return True
            index, child = self.drawing_at(p)
            self.child = None
            if index is None or self.frame.marks[index].group is not self.inside_group:
                self.inside_group = None
            targets = set() if index is None else {index}
            if index is not None and self.tool == 'Select' and self.inside_group is None:
                targets = self.frame.members(index)
            shift = getattr(event, 'state', 0) & Gdk.ModifierType.SHIFT_MASK
            if self.tool == 'Select' and shift and index is not None:
                if index in self.indices:
                    self.toggle_index = targets
                else:
                    self.select_indices(self.indices | targets)
            elif index not in self.indices:
                self.select_indices(targets)
            self.child = child
            self.drag = 'move' if self.selected else None
            if self.tool == 'Text' and index is None and p == self.clamp(p):
                self.attach_to = self.frame.image_at(p) if self.link_drawings else None
                self.drag = 'region'
        elif p == self.clamp(p):
            self.reset()
            self.points = [p]
            if self.link_drawings:
                self.attach_to = self.frame.drawing_parent(self.tool, p)
            if self.tool in ('Crop', 'Area') or self.effect_modes.get(self.tool) == 'Rectangle':
                self.drag = 'region'
            elif self.tool in self.effect_modes:
                self.drag = 'draw'
                if self.attach_to is None:
                    self.effect_source = Bitmap(self.frame.render()) if self.frame.marks else self.frame.base
            elif self.tool in ('Pick', 'Fill'):
                w, h = self.frame.size
                if p[0] < w and p[1] < h:
                    image = self.frame.render()
                    if self.tool == 'Pick':
                        self.color = image.getpixel(p)[:3]
                        self.editor.choose('Pen')
                    else:
                        def add_fill(result):
                            box, mask = result
                            mark = Mark('Fill', (box[:2], box[2:]), self.color,
                                        bitmap=mask, opacity=self.opacity)
                            self.editor.commit(self.frame.add_drawing(mark, self.attach_to))
                        self.editor.work(lambda: flood_mask(image, p), add_fill)
            else:
                self.drag = 'draw'
        self.editor.refresh()
        return True

    def inside(self, point):
        x, y, r, b = self.region
        return x <= point[0] <= r and y <= point[1] <= b

    def motion(self, widget, event):
        if self.brush_diameter:
            radius = math.ceil(self.brush_diameter*self.zoom/2)+3
            for center in (self.hover, (event.x, event.y)):
                if center:
                    self.queue_draw_area(round(center[0])-radius, round(center[1])-radius, 2*radius, 2*radius)
            self.hover = event.x, event.y
        if self.panning:
            self.pan = (event.x-self.panning[0], event.y-self.panning[1])
            self.queue_draw()
            return
        p = self.point(event)
        if not self.drag:
            box = self.selection_box
            cursor = 'default' if self.tool == 'Select' else 'crosshair'
            edge = self.area_edge(p)
            if self.on_rotation_handle(event):
                cursor = 'grab'
            elif edge:
                ex, ey = edge
                cursor = {0: 'ew-resize' if ex else 'ns-resize', 1: 'nwse-resize', -1: 'nesw-resize'}[ex*ey]
            elif self.handle(p, box):
                cursor = 'nwse-resize'
            elif self.region and self.inside(p):
                cursor = 'move'
            self.get_window().set_cursor(Gdk.Cursor.new_from_name(self.get_display(), cursor))
            return
        dx, dy = p[0]-self.start[0], p[1]-self.start[1]
        if dx or dy:
            self.toggle_index = None
        shift = bool(getattr(event, 'state', 0) & Gdk.ModifierType.SHIFT_MASK)
        if self.drag == 'rotate':
            cx, cy = self.rotation_center
            self.rotation_delta = math.degrees(math.atan2(event.y-cy, event.x-cx)-self.rotation_start)
            self.snap_rotation(shift)
            return
        if shift and (self.drag in ('lift', 'move') or (self.drag == 'shift' and not self.edge)):
            if abs(dx) >= abs(dy):
                dy = 0
            else:
                dx = 0
        if self.drag == 'lift' and (dx or dy):
            self.source = self.frame.lift(self.region)
            self.region = None
            self.index = len(self.source.marks)-1
            self.drag = 'move'
        if self.drag == 'shift':
            self.adjust_area(self.original, dx, dy, self.edge, shift)
            return
        elif self.drag == 'region':
            a, b = self.clamp(p)
            x, y = self.start
            if self.tool == 'Crop' and self.ratio:
                height = min(abs(b-y), abs(a-x)/self.ratio)
                a = x + round(math.copysign(height*self.ratio, a-x))
                b = y + round(math.copysign(height, b-y))
            self.region = bounds((self.start, (a, b)))
        elif self.drag in ('move', 'resize'):
            mark = self.target(self.source)
            if self.drag == 'move':
                self.preview = self.modify_selection(self.source, lambda m: m.moved(dx, dy))
                self.queue_draw()
                return
            elif self.extra:
                x, y, r, b = self.original
                ax, ay = self.start
                sx = max(1/(r-x), 1+(p[0]-self.grip[0])/(x-r if ax == r else r-x))
                sy = max(1/(b-y), 1+(p[1]-self.grip[1])/(y-b if ay == b else b-y))
                if shift:
                    sx = sy = max(sx, sy, key=lambda s: abs(s-1))
                transform = cairo.Matrix(xx=sx, yy=sy, x0=ax*(1-sx), y0=ay*(1-sy))
                self.preview = self.source.modify(self.indices, lambda m: m.transformed(transform))
                self.queue_draw()
                return
            elif mark.diameter or mark.tool in ('Pen', 'Highlight', 'Eraser'):
                x, y, r, b = mark.box
                mx, my = p[0]-self.grip[0], p[1]-self.grip[1]
                left, top = self.start[0] > r, self.start[1] > b
                if x == r and y == b:
                    delta = (-mx if left else mx) + (-my if top else my)
                    if mark.diameter:
                        mark = replace(mark, diameter=max(1, min(512, mark.diameter+delta)))
                    else:
                        mark = replace(mark, width=max(1, min(512, mark.width+delta)))
                else:
                    if x != r:
                        if left:
                            x = min(x+mx, r-1)
                        else:
                            r = max(r+mx, x+1)
                    if y != b:
                        if top:
                            y = min(y+my, b-1)
                        else:
                            b = max(b+my, y+1)
                    mark = mark.resized((x, y, r, b))
            elif mark.tool == 'Pixels':
                # Resize in the image's own axes, keeping the opposite corner fixed.
                inverse = cairo.Matrix(*mark.matrix)
                inverse.invert()
                anchor = inverse.transform_point(*self.start)
                mx, my = inverse.transform_distance(p[0]-self.grip[0], p[1]-self.grip[1])
                x, y, r, b = mark.local_box
                edge = (1 if anchor[0] < (x+r)/2 else -1, 1 if anchor[1] < (y+b)/2 else -1)
                if self.locked_ratio or shift:
                    ratio = self.locked_ratio or (r-x)/(b-y)
                    box = proportional_box(mark.local_box, edge, round(mx), round(my), ratio)
                else:
                    u = (r if edge[0] > 0 else x) + round(mx)
                    v = (b if edge[1] > 0 else y) + round(my)
                    fixed = (x if edge[0] > 0 else r, y if edge[1] > 0 else b)
                    box = bounds((fixed, (u, v))) if u != fixed[0] and v != fixed[1] else mark.local_box
                mark = replace(mark, points=(box[:2], box[2:]))
            elif mark.tool in ('Arrow', 'Line') and (dx or dy):
                a, b = mark.world_points
                if shift:
                    p = aligned_point(self.start, p)
                if math.dist(a, self.start) <= math.dist(b, self.start):
                    mark = replace(mark, points=(a, p), matrix=IDENTITY)
                else:
                    mark = replace(mark, points=(p, b), matrix=IDENTITY)
            elif shift and mark.tool in ('Rectangle', 'Ellipse') and (dx or dy):
                mark = mark.resized(bounds((self.start, aligned_point(self.start, p, square=True))))
            elif dx and dy:
                mark = mark.resized(bounds((self.start, p)))
            self.preview = self.modify_selection(self.source, lambda _: mark)
        elif self.drag == 'draw':
            freehand = self.brush_diameter or self.tool in ('Highlight', 'Eraser')
            if freehand and self.points[-1] != p:
                self.points.append(p)
            if shift:
                square = self.tool in ('Rectangle', 'Ellipse')
                points = (self.start, aligned_point(self.start, p, square))
            else:
                points = tuple(self.points) if freehand else (self.start, p)
            fill = self.filled and self.tool in ('Rectangle', 'Ellipse')
            if self.tool == 'Pen':
                width, opacity = self.brush_settings[self.brush]
                mark = Mark('Pen', points, self.color, width, brush=self.brush, opacity=opacity)
            elif self.tool in self.effect_modes:
                mark = Mark(self.tool, points, width=self.strengths[self.tool],
                            diameter=self.brush_diameter, opacity=self.opacity,
                            soft=self.tool == 'Blur' and self.soft)
            else:
                mark = Mark(self.tool, points, self.color, self.width, filled=fill, opacity=self.opacity)
            parent = self.attach_to
            if self.tool == 'Arrow' and self.link_drawings:
                parent = self.frame.drawing_parent('Arrow', self.start, points[-1])
            self.preview = self.frame.add_drawing(mark, parent)
        self.queue_draw()
        self.editor.status()

    def release(self, widget, event):
        if self.panning:
            self.panning = None
            return
        if event.button != 1 or not self.drag:
            return
        self.motion(widget, event)
        self.drag = None
        if self.toggle_index is not None:
            self.select_indices(self.indices - self.toggle_index)
            self.toggle_index = self.preview = None
        elif self.preview:
            self.commit_preview()
            return
        elif self.region:
            x, y, r, b = self.region
            self.region = None
            if self.tool == 'Text':
                if r-x < 5 or b-y < 5:
                    w, h = self.frame.size
                    r, b = min(w, x+360), min(h, y+120)
                    x = max(0, min(x, r-2*self.font_size))
                    y = max(0, min(y, b-round(1.5*self.font_size)))
                self.editor.text(Mark('Text', ((x, y), (r, b)), self.color, self.font_size,
                                      font=self.font, opacity=self.opacity))
            elif r > x and b > y:
                box = x, y, r, b
                if self.tool in ('Blur', 'Pixelate'):
                    mark = Mark(self.tool, ((x, y), (r, b)), width=self.strengths[self.tool], opacity=self.opacity)
                    self.editor.commit(self.frame.add_drawing(mark, self.attach_to))
                else:
                    self.region = box
        self.source = None
        self.editor.refresh()
