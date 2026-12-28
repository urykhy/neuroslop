"""Interactive crop rectangle in full-resolution, EXIF-oriented coordinates."""

import cairo
import gi

gi.require_version('Gdk', '3.0')
gi.require_version('Gtk', '3.0')
from gi.repository import Gdk, Gtk


def icon(widget, cr):
    Gdk.cairo_set_source_rgba(cr, widget.get_style_context().get_color(widget.get_state_flags()))
    cr.set_line_width(1.7)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.move_to(4, 1)
    cr.line_to(4, 12)
    cr.line_to(15, 12)
    cr.move_to(1, 4)
    cr.line_to(12, 4)
    cr.line_to(12, 15)
    cr.stroke()


class CropArea(Gtk.DrawingArea):
    def __init__(self, changed):
        super().__init__(can_focus=True, hexpand=True, vexpand=True)
        self.get_accessible().set_name('Crop selection. Arrows move; Shift+arrows resize.')
        self.changed = changed
        self.preview = self.drag = self.box = None
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                        Gdk.EventMask.POINTER_MOTION_MASK)
        self.connect('draw', self.draw_crop)
        self.connect('button-press-event', self.press)
        self.connect('motion-notify-event', self.motion)
        self.connect('button-release-event', self.release)
        self.connect('key-press-event', self.key)

    def set_preview(self, preview, size):
        self.preview = preview
        self.width, self.height = size
        self.reset()

    def reset(self):
        self.drag = None
        self.set_box((0, 0, self.width, self.height))
        self.grab_focus()

    def set_box(self, box):
        self.box = box
        self.changed()
        self.queue_draw()

    def transform(self):
        w, h = self.get_allocated_width(), self.get_allocated_height()
        scale = min(max(1, w - 16) / self.width, max(1, h - 16) / self.height)
        return (w - self.width * scale) / 2, (h - self.height * scale) / 2, scale

    def draw_crop(self, widget, cr):
        if not self.preview:
            return
        x, y, scale = self.transform()
        w, h = self.width * scale, self.height * scale
        cr.save()
        cr.translate(x, y)
        cr.scale(w / self.preview.get_width(), h / self.preview.get_height())
        Gdk.cairo_set_source_pixbuf(cr, self.preview, 0, 0)
        cr.paint()
        cr.restore()
        left, top, right, bottom = self.box
        l, t = x + left * scale, y + top * scale
        r, b = x + right * scale, y + bottom * scale
        cr.rectangle(x, y, w, h)
        cr.rectangle(l, t, r - l, b - t)
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.set_source_rgba(0, 0, 0, .55)
        cr.fill()
        cr.set_line_width(1)
        cr.set_source_rgba(1, 1, 1, .6)
        for i in (1, 2):
            a, d = l + i * (r - l) / 3, t + i * (b - t) / 3
            cr.move_to(a, t)
            cr.line_to(a, b)
            cr.move_to(l, d)
            cr.line_to(r, d)
        cr.stroke()
        cr.rectangle(l, t, r - l, b - t)
        cr.set_source_rgb(.39, .33, .8)
        cr.set_line_width(2)
        cr.stroke()
        for a in (l, r):
            for d in (t, b):
                cr.rectangle(a - 4, d - 4, 8, 8)
        cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_source_rgb(.39, .33, .8)
        cr.stroke()

    def point(self, event):
        x, y, scale = self.transform()
        return (max(0, min(self.width, round((event.x - x) / scale))),
                max(0, min(self.height, round((event.y - y) / scale))))

    def hit(self, event):
        x, y, scale = self.transform()
        left, top, right, bottom = self.box
        a = (event.x - x) / scale
        d = (event.y - y) / scale
        radius = 8 / scale
        if left - radius <= a <= right + radius and top - radius <= d <= bottom + radius:
            edge = ''
            if min(abs(d - top), abs(d - bottom)) <= radius:
                edge += 'n' if d < (top + bottom) / 2 else 's'
            if min(abs(a - left), abs(a - right)) <= radius:
                edge += 'w' if a < (left + right) / 2 else 'e'
            if edge:
                return edge
            if self.box != (0, 0, self.width, self.height):
                return 'move'
        return 'new'

    def press(self, widget, event):
        if self.preview and event.button == 1:
            self.grab_focus()
            self.drag = self.hit(event), self.point(event), self.box
            return True

    def adjust(self, box, edge, dx, dy):
        l, t, r, b = box
        if edge == 'move':
            dx = max(-l, min(self.width - r, dx))
            dy = max(-t, min(self.height - b, dy))
            self.set_box((l + dx, t + dy, r + dx, b + dy))
            return
        if 'w' in edge:
            l = max(0, min(r - 1, l + dx))
        if 'e' in edge:
            r = min(self.width, max(l + 1, r + dx))
        if 'n' in edge:
            t = max(0, min(b - 1, t + dy))
        if 's' in edge:
            b = min(self.height, max(t + 1, b + dy))
        self.set_box((l, t, r, b))

    def motion(self, widget, event):
        if not self.preview:
            return
        if not self.drag:
            edge = self.hit(event)
            name = {'move': 'move', 'new': 'crosshair'}.get(edge, edge + '-resize')
            self.get_window().set_cursor(Gdk.Cursor.new_from_name(self.get_display(), name))
            return
        edge, (a, d), box = self.drag
        x, y = self.point(event)
        if edge == 'new':
            if x != a and y != d:
                self.set_box((min(a, x), min(d, y), max(a, x), max(d, y)))
        else:
            self.adjust(box, edge, x - a, y - d)

    def release(self, widget, event):
        if self.drag and event.button == 1:
            self.motion(widget, event)
            self.drag = None

    def key(self, widget, event):
        offsets = {'Left': (-1, 0), 'Right': (1, 0), 'Up': (0, -1), 'Down': (0, 1)}
        delta = offsets.get(Gdk.keyval_name(event.keyval))
        if delta and self.preview:
            edge = 'se' if event.state & Gdk.ModifierType.SHIFT_MASK else 'move'
            self.adjust(self.box, edge, *delta)
            return True
