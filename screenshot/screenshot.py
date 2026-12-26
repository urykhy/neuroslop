#!/usr/bin/python3
"""Region screenshot editor for GTK 3 on Xorg."""

import io
import json
import math
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass, replace
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener, getproxies

import cairo
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
gi.require_foreign("cairo")
from gi.repository import Gdk, GdkX11, GLib, Gtk, Pango, PangoCairo


UPLOAD_HOST = "tmpfiles.org"
UPLOAD_API = f"https://{UPLOAD_HOST}/api/v1/upload"
UPLOAD_EXPIRATION_SECONDS = 24 * 60 * 60
TEXT_PADDING = 4
TOOLS = ("Select", "Crop", "Pen", "Arrow", "Rectangle", "Highlighter", "Text", "OCR")
TOOL_SHORTCUTS = dict(zip(TOOLS, "VCPARHTO"))
SIZES = (1, 2, 4, 6, 8, 12, 16, 24, 32)
DELAYS = (0, 1, 3, 5, 10)
DEFAULT_OCR_LANGUAGE = "eng+rus"
OCR_LANGUAGES = {DEFAULT_OCR_LANGUAGE: "English + Russian", "eng": "English", "rus": "Russian"}
RESIZE_CURSORS = {
    (-1, -1): "nw-resize", (0, -1): "n-resize", (1, -1): "ne-resize",
    (-1, 0): "w-resize", (1, 0): "e-resize",
    (-1, 1): "sw-resize", (0, 1): "s-resize", (1, 1): "se-resize",
}

# Original line icons; no theme or external icon files required.
GLYPHS = {
    "Select": (((8, 5), (23, 16), (16, 17), (13, 24), (8, 5)),),
    "Capture": (((7, 11), (11, 11), (13, 8), (17, 8), (19, 11), (23, 11), (23, 22), (7, 22), (7, 11)),
                ((15, 13), (18, 15), (18, 18), (15, 20), (12, 18), (12, 15), (15, 13))),
    "Crop": (((9, 6), (9, 21), (24, 21)), ((6, 9), (21, 9), (21, 24))),
    "Pen": (((7, 23), (9, 17), (20, 6), (24, 10), (13, 21), (7, 23)), ((17, 9), (21, 13))),
    "Arrow": (((7, 23), (23, 7)), ((13, 7), (23, 7), (23, 17))),
    "Rectangle": (((7, 9), (23, 9), (23, 21), (7, 21), (7, 9)),),
    "Highlighter": (((8, 19), (9, 15), (19, 6), (24, 11), (14, 21), (10, 22), (8, 19)),
                    ((10, 14), (15, 19)), ((7, 24), (18, 24))),
    "Text": (((8, 9), (8, 7), (22, 7), (22, 9)), ((15, 7), (15, 23), (11, 23), (19, 23))),
    "OCR": (((7, 11), (7, 7), (11, 7)), ((19, 7), (23, 7), (23, 11)),
            ((23, 19), (23, 23), (19, 23)), ((11, 23), (7, 23), (7, 19)),
            ((11, 12), (19, 12)), ((11, 16), (19, 16)), ((11, 20), (16, 20))),
    "Undo": (((13, 8), (7, 14), (13, 20)), ((7, 14), (19, 14), (23, 17), (23, 22))),
    "Redo": (((17, 8), (23, 14), (17, 20)), ((23, 14), (11, 14), (7, 17), (7, 22))),
    "Save": (((7, 7), (20, 7), (23, 10), (23, 23), (7, 23), (7, 7)),
             ((10, 7), (10, 12), (19, 12), (19, 7)), ((10, 23), (10, 16), (20, 16), (20, 23))),
    "Copy": (((7, 18), (6, 18), (6, 6), (19, 6), (19, 8)),
             ((10, 10), (24, 10), (24, 24), (10, 24), (10, 10))),
    "Close": (((8, 8), (22, 22)), ((22, 8), (8, 22))),
    "Upload": (((15, 20), (15, 6)), ((9, 12), (15, 6), (21, 12)),
               ((7, 18), (7, 24), (23, 24), (23, 18))),
}

EDITOR_CSS = b"""
@define-color screenshot_selected mix(@theme_base_color, @theme_selected_bg_color, 0.24);
window.screenshot-editor { background-color: @theme_bg_color; color: @theme_fg_color; }
.screenshot-editor toolbar.drawing-tools, .screenshot-editor .drawing-properties,
.ocr-results .ocr-card {
    background: @theme_base_color;
    color: @theme_text_color;
    border: 1px solid alpha(@theme_fg_color, 0.18);
    border-radius: 12px;
    padding: 4px 6px;
    box-shadow: 0 2px 6px alpha(#252044, 0.10);
}
.screenshot-editor toolbar.drawing-tools button, .ocr-results button.ocr-action {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    box-shadow: none;
    padding: 3px;
}
.screenshot-editor toolbar.drawing-tools button:hover, .ocr-results button.ocr-action:hover {
    background: alpha(@theme_selected_bg_color, 0.12);
}
.screenshot-editor toolbar.drawing-tools button:checked {
    background: @screenshot_selected;
    border-color: @theme_selected_bg_color;
}
.screenshot-editor toolbar.drawing-tools button:focus { border-color: @theme_fg_color; }
.screenshot-editor toolbar.drawing-tools button:disabled image { opacity: 0.42; }
.screenshot-editor label.drawing-status { color: alpha(@theme_fg_color, 0.85); }
.screenshot-editor .drawing-board, .screenshot-editor .drawing-board viewport { background: transparent; }
.ocr-results {
    -GtkDialog-action-area-border: 0;
    -GtkDialog-button-spacing: 12;
}
.ocr-results buttonbox.dialog-action-area {
    -GtkButtonBox-child-min-width: 0;
    -GtkButtonBox-child-internal-pad-x: 0;
}
.ocr-results .ocr-card { padding: 8px; }
.ocr-results button.ocr-action { background-color: @theme_base_color; border-color: alpha(@theme_fg_color, 0.18); }
.ocr-results button.ocr-action:active { background: @screenshot_selected; }
.ocr-results button.ocr-action.ocr-copy {
    background: @screenshot_selected;
    border-color: @theme_selected_bg_color;
}
.ocr-results button.ocr-action.ocr-copy:hover { background: mix(@theme_base_color, @theme_selected_bg_color, 0.35); }
.ocr-results button.ocr-action:focus { border-color: @theme_fg_color; }
"""
editor_css = None


def style_editor(window):
    global editor_css
    window.get_style_context().add_class("screenshot-editor")
    if editor_css is None:
        editor_css = Gtk.CssProvider()
        editor_css.load_from_data(EDITOR_CSS)
        Gtk.StyleContext.add_provider_for_screen(window.get_screen(), editor_css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def draw_board(area, cr):
    width, height = area.get_allocated_width(), area.get_allocated_height()
    ink = area.get_style_context().get_color(area.get_state_flags())
    cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.16)
    for y in range(10, height, 20):
        for x in range(10, width, 20):
            cr.new_sub_path()
            cr.arc(x, y, 0.85, 0, math.tau)
    cr.fill()


def toolbar_icon(name):
    icon = Gtk.Image()
    icon.set_size_request(30, 30)
    icon.connect("draw", draw_icon, name)
    return icon


def draw_icon(icon, cr, name):
    cr.translate((icon.get_allocated_width() - 30) / 2, (icon.get_allocated_height() - 30) / 2)
    Gdk.cairo_set_source_rgba(cr, icon.get_style_context().get_color(icon.get_state_flags()))
    cr.set_line_width(1.7)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for path in GLYPHS[name]:
        cr.move_to(*path[0])
        for x, y in path[1:]:
            cr.line_to(x, y)
    cr.stroke()
    return True


def icon_action(dialog, icon, label, response):
    button = Gtk.Button(image=toolbar_icon(icon), always_show_image=True)
    button.get_style_context().add_class("ocr-action")
    button.set_tooltip_text(label)
    button.get_accessible().set_name(label)
    dialog.add_action_widget(button, response)
    return button


def rectangle(a, b):
    x, y = min(a[0], b[0]), min(a[1], b[1])
    return x, y, abs(b[0] - a[0]), abs(b[1] - a[1])


def segment_distance(point, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_squared = dx * dx + dy * dy
    if not length_squared:
        return math.dist(point, a)
    t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length_squared
    t = max(0, min(1, t))
    return math.dist(point, (a[0] + t * dx, a[1] + t * dy))


def recognize_text(png, language=DEFAULT_OCR_LANGUAGE):
    language_name = OCR_LANGUAGES[language]
    codes = language.split("+")
    packages = " ".join(f"tesseract-ocr-{code}" for code in codes)
    try:
        result = subprocess.run(["tesseract", "stdin", "stdout", "-l", language, "--psm", "6"],
                                input=png, capture_output=True, timeout=30)
    except FileNotFoundError as exc:
        raise OSError(f"Install Tesseract OCR and its {language_name} language data: "
                      f"sudo apt install tesseract-ocr {packages}") from exc
    except subprocess.TimeoutExpired as exc:
        raise OSError("OCR took too long. Try selecting a smaller region.") from exc
    detail = result.stderr.decode("utf-8", errors="replace").strip()
    # Tesseract can exit successfully with only one model loaded. Don't
    # silently return English-only results when Russian was requested.
    missing = [code for code in codes if f"Failed loading language '{code}'" in detail]
    if missing:
        packages = " ".join(f"tesseract-ocr-{code}" for code in missing)
        hint = "\nOr select a language you have installed." if len(codes) > 1 else ""
        raise OSError(f"Could not load OCR language data. Check that it is installed:\n"
                      f"sudo apt install {packages}{hint}\n\n{detail}")
    if result.returncode:
        raise OSError(detail or "Tesseract failed.")
    return result.stdout.decode("utf-8", errors="replace").strip()


def open_upload(request, timeout):
    proxies = getproxies()
    # urllib normally only consults the proxy matching the URL scheme. Our
    # HTTPS upload can also tunnel through an HTTP proxy using CONNECT.
    if not proxies.get("https") and proxies.get("http"):
        proxies["https"] = proxies["http"]
    return build_opener(ProxyHandler(proxies)).open(request, timeout=timeout)


def upload_png(png):
    boundary = uuid.uuid4().hex
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="expire"\r\n\r\n{UPLOAD_EXPIRATION_SECONDS}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        'filename="screenshot.png"\r\nContent-Type: image/png\r\n\r\n'
    ).encode("ascii")
    request = Request(UPLOAD_API, head + png + f"\r\n--{boundary}--\r\n".encode("ascii"), {
        "Accept": "application/json",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "X-Requested-With": "XMLHttpRequest",
        "User-Agent": "FluxboxRegionScreenshot/1.0",
    })
    try:
        with open_upload(request, timeout=30) as response:
            data = response.read(4097)
    except HTTPError as exc:
        exc.close()
        if 500 <= exc.code < 600:
            raise OSError(f"{UPLOAD_HOST} returned a server error (HTTP {exc.code}) and did not provide a link. "
                          "Try again later or save the screenshot locally.") from exc
        raise
    if len(data) > 4096:
        raise ValueError("The host returned an unexpectedly long response.")
    try:
        reply = json.loads(data)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"{UPLOAD_HOST} did not return an upload result.") from exc
    result = reply.get("data") if isinstance(reply, dict) and reply.get("status") == "success" else None
    link = result.get("url") if isinstance(result, dict) else None
    if not isinstance(link, str) or any(c.isspace() or ord(c) < 32 for c in link):
        raise ValueError(f"{UPLOAD_HOST} did not return a screenshot link.")
    url = urlsplit(link)
    parts = url.path.split("/")
    if url.scheme != "https" or url.netloc != UPLOAD_HOST or len(parts) != 3 or not all(parts[1:]):
        raise ValueError(f"{UPLOAD_HOST} did not return a screenshot link.")
    return link


@dataclass(frozen=True)
class Mark:
    tool: str
    points: tuple
    color: tuple
    width: int
    text: str = ""

    @property
    def text_size(self):
        return max(12, self.width * 5)

    @property
    def stroke_width(self):
        return self.width * (4 if self.tool == "Highlighter" else 1)

    def arrowhead(self):
        a, b = self.points[0], self.points[-1]
        angle = math.atan2(b[1] - a[1], b[0] - a[0])
        size = min(max(10, self.stroke_width * 4), math.dist(a, b))
        return tuple((b[0] - size * math.cos(angle + side), b[1] - size * math.sin(angle + side))
                     for side in (-0.55, 0.55))

    def translated(self, dx, dy):
        return replace(self, points=tuple((x + dx, y + dy) for x, y in self.points))

    def geometry(self):
        xs, ys = zip(*self.points)
        return (min(xs), min(ys)), (max(xs), max(ys))

    def selection_frame(self):
        (x, y), (right, bottom) = self.geometry()
        pad = 3 + (0 if self.tool == "Text" else self.stroke_width / 2)
        return (x - pad, y - pad), (right + pad, bottom + pad)

    def resized(self, corner, dx, dy):
        if not (dx or dy):
            return self
        low, high = self.geometry()
        if low == high and self.tool in ("Pen", "Highlighter", "Arrow"):
            change = (corner[0] * dx + corner[1] * dy) / 2
            width = max(1, round(self.width + change * self.width / self.stroke_width))
            return replace(self, width=width)
        axes = []
        for start, end, side, delta in zip(low, high, corner, (dx, dy)):
            span = end - start
            minimum = min(span, 12 if self.tool == "Text" else 1)
            new_start = min(end - minimum, start + delta) if side < 0 and span else start
            new_end = max(start + minimum, end + delta) if side > 0 and span else end
            axes.append((start, new_start, (new_end - new_start) / span if span else 1))
        points = tuple(tuple(new_start + (coord - start) * scale
                             for coord, (start, new_start, scale) in zip(point, axes))
                       for point in self.points)
        if self.tool == "Text":
            points = tuple(tuple(map(round, point)) for point in points)
        return replace(self, points=points)

    def hit(self, point):
        a, b = self.points[0], self.points[-1]
        if self.tool == "Text":
            return a[0] <= point[0] <= b[0] and a[1] <= point[1] <= b[1]
        tolerance = self.stroke_width / 2 + 4
        if self.tool == "Rectangle":
            x, y, w, h = rectangle(a, b)
            path = ((x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y))
        elif self.tool == "Arrow":
            left, right = self.arrowhead()
            path = (a, b, left, b, right)
        else:
            path = self.points
        return (segment_distance(point, path[0], path[0]) <= tolerance if len(path) == 1 else
                any(segment_distance(point, p, q) <= tolerance for p, q in zip(path, path[1:])))

    def draw(self, cr):
        a, b = self.points[0], self.points[-1]
        cr.save()
        alpha = 0.32 if self.tool == "Highlighter" else 1
        cr.set_source_rgba(*self.color, alpha)
        width = self.stroke_width
        cr.set_line_width(width)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        if self.tool == "Text":
            x, y, w, h = rectangle(a, b)
            cr.rectangle(x, y, w, h)
            cr.clip()
            cr.move_to(x + TEXT_PADDING, y + TEXT_PADDING)
            layout = PangoCairo.create_layout(cr)
            font = Pango.FontDescription("Sans Bold")
            font.set_absolute_size(self.text_size * Pango.SCALE)
            layout.set_font_description(font)
            layout.set_width(max(1, w - 2 * TEXT_PADDING) * Pango.SCALE)
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            layout.set_text(self.text, -1)
            PangoCairo.show_layout(cr, layout)
        elif self.tool == "Rectangle":
            cr.rectangle(*rectangle(a, b))
            cr.stroke()
        elif a == b and len(set(self.points)) == 1:
            cr.arc(*a, width / 2, 0, math.tau)
            cr.fill()
        else:
            cr.move_to(*a)
            for point in self.points[1:]:
                cr.line_to(*point)
            if self.tool == "Arrow":
                for tip in self.arrowhead():
                    cr.move_to(*b)
                    cr.line_to(*tip)
            cr.stroke()
        cr.restore()


class Document:
    def __init__(self, screenshot):
        self.image = screenshot
        self.bounds = (0, 0, screenshot.get_width(), screenshot.get_height())
        self.marks = ()
        self.past, self.future = [], []

    @property
    def state(self):
        return self.bounds, self.marks

    def change(self, bounds, marks):
        if (bounds, marks) != self.state:
            self.past.append(self.state)
            self.bounds, self.marks = bounds, marks
            self.future.clear()

    def undo(self):
        if self.past:
            self.future.append(self.state)
            self.bounds, self.marks = self.past.pop()

    def redo(self):
        if self.future:
            self.past.append(self.state)
            self.bounds, self.marks = self.future.pop()

    def draw(self, cr, preview=None, omit=None):
        x, y, width, height = self.bounds
        cr.save()
        cr.rectangle(0, 0, width, height)
        cr.clip()
        cr.translate(-x, -y)
        Gdk.cairo_set_source_pixbuf(cr, self.image, 0, 0)
        cr.paint()
        for index, mark in enumerate(self.marks):
            if index != omit:
                mark.draw(cr)
            elif preview is not None:
                preview.draw(cr)
        if preview is not None and omit is None:
            preview.draw(cr)
        cr.restore()

    def render(self, region=None):
        x, y, _, _ = self.bounds
        left, top, width, height = self.bounds if region is None else region
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
        cr = cairo.Context(surface)
        cr.translate(x - left, y - top)
        self.draw(cr)
        return surface


def save_image(document, path):
    suffix = Path(path).suffix.lower()
    if suffix not in (".png", ".jpg", ".jpeg"):
        raise ValueError("Use a filename ending in .png, .jpg, or .jpeg.")
    surface = document.render()
    if suffix == ".png":
        surface.write_to_png(str(path))
    else:
        pixbuf = Gdk.pixbuf_get_from_surface(surface, 0, 0, surface.get_width(), surface.get_height())
        pixbuf.savev(str(path), "jpeg", ["quality"], ["92"])


def draw_selection(cr, bounds, width, height):
    cr.save()
    cr.rectangle(0, 0, width, height)
    if bounds:
        cr.rectangle(*bounds)
    cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    cr.set_source_rgba(0, 0, 0, 0.48)
    cr.fill()
    if bounds:
        cr.rectangle(*bounds)
        cr.set_source_rgb(1, 1, 1)
        cr.set_line_width(1)
        cr.stroke()
    cr.restore()


def draw_badge(cr, text, x, y, width, height):
    cr.save()
    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(13)
    extents = cr.text_extents(text)
    w, h = math.ceil(extents.width) + 16, 24
    x, y = max(0, min(x, width - w)), max(0, min(y, height - h))
    cr.rectangle(x, y, w, h)
    cr.set_source_rgba(0.08, 0.07, 0.06, 0.95)
    cr.fill()
    cr.set_source_rgb(1, 0.95, 0.83)
    cr.move_to(x + 8 - extents.x_bearing, y + 17)
    cr.show_text(text)
    cr.restore()


class Selector(Gtk.Window):
    def __init__(self, image, width, height, on_capture, on_cancel):
        super().__init__(title="Select a screenshot region")
        self.set_decorated(False)
        self.set_default_size(width, height)
        self.move(0, 0)
        self.image = image
        self.on_capture = on_capture
        self.start = self.origin = self.bounds = None
        self.resize = None
        self.accepted = False
        self.area = Gtk.DrawingArea()
        self.add(self.area)
        self.area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                             | Gdk.EventMask.POINTER_MOTION_MASK)
        self.area.connect("draw", self.draw)
        self.area.connect("button-press-event", self.press)
        self.area.connect("motion-notify-event", self.motion)
        self.area.connect("button-release-event", self.release)
        self.area.connect("realize", lambda *_: self.cursor("crosshair"))
        self.connect("key-press-event", self.key)
        self.connect("destroy", lambda *_: None if self.accepted else on_cancel())
        self.fullscreen()

    def key(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if self.start is None:
                self.capture()
            return True
        return False

    def point(self, event):
        return (max(0, min(self.area.get_allocated_width(), event.x)),
                max(0, min(self.area.get_allocated_height(), event.y)))

    def press(self, _widget, event):
        if event.button != 1:
            return
        point = self.point(event)
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
            if self.origin is not None and self.resize is None:
                self.capture()
            return
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return
        self.start = point
        self.resize = self.resize_handle(point)
        self.origin = self.bounds if self.resize or self.contains(point) else None
        self.update_bounds(point)

    def contains(self, point):
        if self.bounds is None:
            return False
        x, y, w, h = self.bounds
        return x <= point[0] < x + w and y <= point[1] < y + h

    def cursor(self, name):
        self.area.get_window().set_cursor(Gdk.Cursor.new_from_name(self.area.get_display(), name))

    def resize_handle(self, point):
        if self.bounds is None:
            return None
        x, y, w, h = self.bounds
        px, py = point
        tx, ty = min(7, w / 4), min(7, h / 4)
        if not (x - tx <= px <= x + w + tx and y - ty <= py <= y + h + ty):
            return None
        dx = -1 if abs(px - x) <= tx else 1 if abs(px - x - w) <= tx else 0
        dy = -1 if abs(py - y) <= ty else 1 if abs(py - y - h) <= ty else 0
        return (dx, dy) if dx or dy else None

    def update_cursor(self, point):
        handle = self.resize if self.start is not None else self.resize_handle(point)
        moving = self.origin is not None or (self.start is None and self.contains(point))
        self.cursor(RESIZE_CURSORS[handle] if handle else "move" if moving else "crosshair")

    def update_bounds(self, point):
        if self.origin is None:
            self.bounds = rectangle(self.start, point)
        else:
            x, y, w, h = self.origin
            width, height = self.area.get_allocated_width(), self.area.get_allocated_height()
            dx, dy = point[0] - self.start[0], point[1] - self.start[1]
            if self.resize is None:
                self.bounds = (max(0, min(width - w, x + dx)),
                               max(0, min(height - h, y + dy)), w, h)
            else:
                right, bottom = x + w, y + h
                edge_x, edge_y = self.resize
                if edge_x < 0:
                    x = max(0, min(right - 1, x + dx))
                elif edge_x > 0:
                    right = min(width, max(x + 1, right + dx))
                if edge_y < 0:
                    y = max(0, min(bottom - 1, y + dy))
                elif edge_y > 0:
                    bottom = min(height, max(y + 1, bottom + dy))
                self.bounds = x, y, right - x, bottom - y
        self.area.queue_draw()

    def motion(self, _widget, event):
        point = self.point(event)
        if self.start is not None:
            self.update_bounds(point)
        self.update_cursor(point)

    def release(self, _widget, event):
        if event.button != 1 or self.start is None:
            return
        self.update_bounds(self.point(event))
        self.start = self.origin = self.resize = None
        if min(self.pixel_bounds()[2:]) < 1:
            self.bounds = None
        self.update_cursor(self.point(event))

    def pixel_bounds(self):
        x, y, w, h = self.bounds
        sx = self.image.get_width() / self.area.get_allocated_width()
        sy = self.image.get_height() / self.area.get_allocated_height()
        left, top = round(x * sx), round(y * sy)
        return left, top, round((x + w) * sx) - left, round((y + h) * sy) - top

    def capture(self):
        if self.bounds is None:
            return
        left, top, width, height = self.pixel_bounds()
        if width < 1 or height < 1:
            return
        region = self.image.new_subpixbuf(left, top, width, height).copy()
        self.accepted = True
        self.destroy()
        self.on_capture(region)

    def draw(self, area, cr):
        width, height = area.get_allocated_width(), area.get_allocated_height()
        cr.save()
        cr.scale(width / self.image.get_width(), height / self.image.get_height())
        Gdk.cairo_set_source_pixbuf(cr, self.image, 0, 0)
        cr.paint()
        cr.restore()
        draw_selection(cr, self.bounds, width, height)
        if self.bounds is not None:
            x, y, w, h = self.bounds
            if self.start is None or self.origin is not None:
                size = min(8, w / 3, h / 3)
                for dx, dy in RESIZE_CURSORS:
                    hx, hy = x + (dx + 1) * w / 2, y + (dy + 1) * h / 2
                    cr.rectangle(hx - size / 2, hy - size / 2, size, size)
                cr.set_source_rgb(1, 0.65, 0.25)
                cr.fill_preserve()
                cr.set_source_rgb(0.25, 0.12, 0.05)
                cr.set_line_width(1)
                cr.stroke()
            _, _, px_w, px_h = self.pixel_bounds()
            draw_badge(cr, f"{px_w} × {px_h} px", x, y - 28 if y >= 28 else y + h + 4, width, height)
        hint = ("Drag to select · Esc cancels" if self.bounds is None else
                "Drag edges to resize · Drag inside to move · Enter or double-click inside to capture · Esc cancels")
        draw_badge(cr, hint, 12, height - 34, width, height)


class Editor(Gtk.Window):
    def __init__(self, image):
        super().__init__(title="Screenshot editor")
        style_editor(self)
        self.doc = Document(image)
        self.saved_state = self.doc.state
        self.points = []
        self.text_selected = self.text_resize = self.text_edit = None
        self.object_selected = self.object_handle = None
        self.updating_annotation_controls = False
        self.extra_width = None
        self.uploading = False
        self.ocr_running = False
        self.closed = False
        self.connect("delete-event", self.on_delete)
        self.connect("destroy", self.on_destroy)
        self.connect("key-press-event", self.key)
        self.connect("focus-out-event", self.on_focus_out)
        self.clicks = Gtk.GestureMultiPress.new(self)
        self.clicks.set_button(0)
        self.clicks.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.clicks.connect("pressed", self.on_editor_click)
        self.fitted_image_size = None

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10, margin_bottom=6)
        self.add(box)
        tools = Gtk.Toolbar(toolbar_style=Gtk.ToolbarStyle.ICONS, halign=Gtk.Align.CENTER, show_arrow=True)
        tools.get_style_context().add_class("drawing-tools")
        box.pack_start(tools, False, False, 0)
        self.tool = "Pen"
        self.tool_buttons = {}
        group = None
        for name in TOOLS:
            button = Gtk.RadioToolButton.new_from_widget(group)
            group = button
            tooltip = f"{name} ({TOOL_SHORTCUTS[name]})"
            if name == "Text":
                tooltip += ": drag a box, then type"
            if name == "Select":
                tooltip += ": drag annotations or their corner handles"
            if name == "OCR":
                tooltip += ": drag over text to recognize it"
            self.configure_button(button, name, tooltip)
            button.connect("toggled", self.select_tool, name)
            tools.insert(button, -1)
            self.tool_buttons[name] = button
        self.tool_buttons[self.tool].set_active(True)
        tools.insert(Gtk.SeparatorToolItem(), -1)
        self.undo = self.button(tools, "Undo", "Undo (Ctrl+Z)", lambda *_: self.history(False))
        self.redo = self.button(tools, "Redo", "Redo (Ctrl+Shift+Z)", lambda *_: self.history(True))
        self.button(tools, "Save", "Save image (Ctrl+S)", self.save)
        self.button(tools, "Copy", "Copy image (Ctrl+C)", self.copy_image)
        self.upload_button = self.button(tools, "Upload", "Upload image", self.upload)
        tools.insert(Gtk.SeparatorToolItem(), -1)
        self.button(tools, "Capture", "Capture a new region", self.new_capture)

        properties = Gtk.Box(halign=Gtk.Align.CENTER, spacing=10)
        properties.get_style_context().add_class("drawing-properties")
        box.pack_start(properties, False, False, 0)
        self.annotation_properties = Gtk.Box(spacing=6)
        properties.pack_start(self.annotation_properties, False, False, 0)
        self.annotation_properties.pack_start(Gtk.Label(label="Color"), False, False, 0)
        self.color = Gtk.ColorButton(rgba=Gdk.RGBA(1, 0.18, 0.15, 1), title="Annotation color")
        self.add_control(self.annotation_properties, self.color, "Annotation color")
        self.annotation_properties.pack_start(Gtk.Label(label="Size"), False, False, 0)
        self.width = self.dropdown(self.annotation_properties, SIZES, 4, "px", "Annotation size")
        self.drawing_style = self.annotation_style()
        self.color.connect("color-set", self.apply_selected_style, "color")
        self.width.connect("changed", self.apply_selected_style, "width")
        self.ocr_properties = Gtk.Box(spacing=6)
        properties.pack_start(self.ocr_properties, False, False, 0)
        self.ocr_properties.pack_start(Gtk.Label(label="OCR language"), False, False, 0)
        self.ocr_language = Gtk.ComboBoxText()
        for language, label in OCR_LANGUAGES.items():
            self.ocr_language.append(language, label)
        self.ocr_language.set_active_id(DEFAULT_OCR_LANGUAGE)
        self.add_control(self.ocr_properties, self.ocr_language, "OCR language")
        self.ocr_properties.show_all()
        self.ocr_properties.set_no_show_all(True)
        self.ocr_properties.hide()
        properties.pack_start(Gtk.Label(label="Capture delay"), False, False, 0)
        self.delay = self.dropdown(properties, DELAYS, 3, "s", "New capture delay")

        self.area = Gtk.DrawingArea(halign=Gtk.Align.START, valign=Gtk.Align.START)
        self.area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                             | Gdk.EventMask.POINTER_MOTION_MASK)
        self.area.connect("draw", self.draw)
        self.area.connect("button-press-event", self.press)
        self.area.connect("motion-notify-event", self.motion)
        self.area.connect("button-release-event", self.release)
        self.canvas = Gtk.Overlay(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.canvas.add(self.area)
        scroll = Gtk.ScrolledWindow()
        scroll.add(self.canvas)
        scroll.get_style_context().add_class("drawing-board")
        workspace = Gtk.Overlay()
        background = Gtk.DrawingArea()
        background.connect("draw", draw_board)
        workspace.add(background)
        workspace.add_overlay(scroll)
        box.pack_start(workspace, True, True, 0)
        self.status = Gtk.Label(xalign=0, margin_start=12, margin_end=12, ellipsize=Pango.EllipsizeMode.END)
        self.status.get_style_context().add_class("drawing-status")
        box.pack_start(self.status, False, False, 0)
        self.editor_box = box
        self.editor_chrome = (tools, properties, self.status)
        box.show_all()  # Measure the controls before the toplevel is first mapped.
        self.refresh()

    @staticmethod
    def configure_button(button, name, tooltip):
        button.set_label(name)
        button.set_icon_widget(toolbar_icon(name))
        button.set_tooltip_text(tooltip)
        button.get_accessible().set_name(name)

    def button(self, toolbar, name, tooltip, action):
        button = Gtk.ToolButton()
        self.configure_button(button, name, tooltip)
        button.connect("clicked", action)
        toolbar.insert(button, -1)
        return button

    @staticmethod
    def add_control(box, widget, tooltip):
        widget.set_tooltip_text(tooltip)
        widget.get_accessible().set_name(tooltip)
        box.pack_start(widget, False, False, 0)

    def dropdown(self, box, choices, default, unit, tooltip):
        combo = Gtk.ComboBoxText()
        for value in choices:
            combo.append(str(value), f"{value} {unit}")
        combo.set_active_id(str(default))
        self.add_control(box, combo, tooltip)
        return combo

    def select_tool(self, button, name):
        if button.get_active() and self.tool != name:
            self.finish_text()
            was_selecting = self.tool == "Select"
            if name == "Select":
                self.drawing_style = self.annotation_style()
            self.text_selected = None
            self.object_selected = None
            self.tool = name
            self.cancel_stroke()
            if hasattr(self, "annotation_properties"):
                self.annotation_properties.set_visible(name not in ("Crop", "OCR"))
                self.ocr_properties.set_visible(name == "OCR")
                if was_selecting:
                    self.set_annotation_style(*self.drawing_style)
                    self.annotation_properties.set_sensitive(True)
                self.refresh()

    def annotation_style(self):
        color = self.color.get_rgba()
        return (color.red, color.green, color.blue), int(self.width.get_active_id())

    def set_annotation_style(self, color, width):
        self.updating_annotation_controls = True
        try:
            extra = None if width in SIZES else width
            if extra != self.extra_width:
                if self.extra_width is not None:
                    self.width.remove(len(SIZES))
                if extra is not None:
                    self.width.append(str(extra), f"{extra} px")
                self.extra_width = extra
            self.color.set_rgba(Gdk.RGBA(*color, 1))
            self.width.set_active_id(str(width))
        finally:
            self.updating_annotation_controls = False

    def sync_selection_style(self):
        if self.tool == "Select":
            selected = self.object_selected is not None
            self.annotation_properties.set_sensitive(selected)
            if selected:
                mark = self.doc.marks[self.object_selected]
                self.set_annotation_style(mark.color, mark.width)
            else:
                self.set_annotation_style(*self.drawing_style)

    def apply_selected_style(self, _widget, field):
        if self.updating_annotation_controls or self.tool != "Select" or self.object_selected is None:
            return
        if self.width.get_active_id() is None:
            return
        color, width = self.annotation_style()
        bounds, marks = self.doc.state
        index = self.object_selected
        updated = replace(marks[index], **{field: color if field == "color" else width})
        self.doc.change(bounds, marks[:index] + (updated,) + marks[index + 1:])
        self.refresh()

    def confirm_edits(self):
        self.finish_text()
        if self.doc.state == self.saved_state:
            return True
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                                   text="Save changes to this screenshot?")
        dialog.format_secondary_text("Unsaved edits will be lost if you discard them.")
        discard = dialog.add_button("Discard", Gtk.ResponseType.REJECT)
        discard.get_style_context().add_class("destructive-action")
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Save…", Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        response = dialog.run()
        dialog.destroy()
        if response == Gtk.ResponseType.ACCEPT:
            return self.save()
        return response == Gtk.ResponseType.REJECT

    def on_delete(self, *_):
        return not self.confirm_edits()

    def new_capture(self, *_):
        if self.uploading:
            self.error("Upload in progress", "Wait for the upload to finish before starting a new capture.")
            return
        if not self.confirm_edits():
            return
        self.cancel_stroke()
        self.hide()
        self.get_display().flush()
        GLib.timeout_add(max(150, int(self.delay.get_active_id()) * 1000), self.delayed_capture)

    def delayed_capture(self):
        if not self.closed and not show_selector(self.replace_image, self.present):
            self.present()
            self.error("Could not capture the Xorg screen", "The previous screenshot is still open.")
        return GLib.SOURCE_REMOVE

    def replace_image(self, image):
        self.doc = Document(image)
        self.saved_state = self.doc.state
        self.text_selected = None
        self.object_selected = None
        self.fitted_image_size = None
        self.refresh()
        self.present()

    def on_destroy(self, *_):
        self.closed = True
        Gtk.main_quit()

    def on_focus_out(self, *_):
        self.finish_text()
        return False

    def on_editor_click(self, gesture, _count, _x, _y):
        if self.text_edit is None:
            return
        event = gesture.get_last_event(gesture.get_current_sequence())
        target = Gtk.get_event_widget(event) if event is not None else None
        holder = self.text_edit[2]
        if target is self.area or target is holder or (target is not None and target.is_ancestor(holder)):
            return
        self.finish_text()

    def refresh(self):
        _, _, width, height = self.doc.bounds
        self.area.set_size_request(width, height)
        self.area.queue_draw()
        status = f"{width} × {height} px  ·  {self.tool}"
        if self.ocr_running:
            status += "  ·  Recognizing text…"
        elif self.tool == "OCR":
            status += "  ·  Drag over text to recognize it"
        self.status.set_text(status)
        self.undo.set_sensitive(bool(self.doc.past))
        self.redo.set_sensitive(bool(self.doc.future))
        self.sync_selection_style()
        if self.fitted_image_size != (width, height):
            self.fitted_image_size = (width, height)
            size = self.fitted_window_size(width, height)
            if not self.get_realized():
                self.set_default_size(*size)
            elif not self.is_maximized():
                self.resize(*size)

    def fitted_window_size(self, width, height):
        display = self.get_display()
        window = self.get_window()
        monitor = display.get_monitor_at_window(window) if window else display.get_primary_monitor()
        monitor = monitor or display.get_monitor(0)
        workarea = monitor.get_workarea()
        if window is not None and self.get_mapped():
            frame = window.get_frame_extents()
            frame_width = max(0, frame.width - window.get_width())
            frame_height = max(0, frame.height - window.get_height())
        else:
            # Before mapping, leave room for the window manager's border and title bar.
            frame_width, frame_height = 16, 48
        box = self.editor_box
        controls = [widget.get_preferred_size()[1] for widget in self.editor_chrome]
        chrome_width = max(control.width for control in controls)
        chrome_height = (sum(control.height for control in controls) + len(controls) * box.get_spacing()
                         + box.get_margin_top() + box.get_margin_bottom())
        gutter = 24  # Breathing room when the whole image fits, and room for scrollbars otherwise.
        return (max(1, min(workarea.width - frame_width, max(width + gutter, chrome_width))),
                max(1, min(workarea.height - frame_height, height + gutter + chrome_height)))

    def cancel_stroke(self):
        self.points.clear()
        self.text_resize = None
        self.object_handle = None
        self.area.queue_draw()

    def history(self, redo):
        self.finish_text()
        self.text_selected = None
        mark_count = len(self.doc.marks)
        self.cancel_stroke()
        (self.doc.redo if redo else self.doc.undo)()
        if len(self.doc.marks) != mark_count:
            self.object_selected = None
        self.refresh()

    def delete_selected_object(self):
        index = self.object_selected
        if self.tool != "Select" or index is None:
            return False
        self.cancel_stroke()
        self.object_selected = None
        bounds, marks = self.doc.state
        self.doc.change(bounds, marks[:index] + marks[index + 1:])
        self.refresh()
        return True

    def key(self, _widget, event):
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        if self.text_edit is not None:
            if event.keyval == Gdk.KEY_Escape:
                self.finish_text(commit=False)
                return True
            if ctrl and event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                self.finish_text()
                return True
            if ctrl and Gdk.keyval_to_lower(event.keyval) == Gdk.KEY_s:
                self.save()
                return True
            return False
        if event.keyval == Gdk.KEY_Escape:
            if self.points:
                self.cancel_stroke()
                return True
            if self.object_selected is not None:
                self.object_selected = None
                self.sync_selection_style()
                self.area.queue_draw()
                return True
        if ctrl:
            key = Gdk.keyval_to_lower(event.keyval)
            if key in (Gdk.KEY_z, Gdk.KEY_y):
                self.history(key == Gdk.KEY_y or bool(event.state & Gdk.ModifierType.SHIFT_MASK))
                return True
            if key == Gdk.KEY_s:
                self.save()
                return True
            if key == Gdk.KEY_c:
                self.copy_image()
                return True
        elif not event.state & (Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK):
            if event.keyval in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete):
                return self.delete_selected_object()
            for name, letter in TOOL_SHORTCUTS.items():
                if Gdk.keyval_to_upper(event.keyval) == ord(letter):
                    self.tool_buttons[name].set_active(True)
                    return True
        return False

    def point(self, event):
        x, y, width, height = self.doc.bounds
        return x + max(0, min(width, event.x)), y + max(0, min(height, event.y))

    def preview(self, text=""):
        mode = self.tool
        points = self.points if mode in ("Pen", "Highlighter") else (self.points[0], self.points[-1])
        color, width = self.annotation_style()
        return Mark(mode, tuple(points), color, width, text)

    def draw(self, _widget, cr):
        mode = self.tool
        preview = self.preview() if self.points and mode not in ("Crop", "OCR", "Text", "Select") else None
        omit = self.text_edit[0] if self.text_edit else None
        selected = None
        if mode == "Select" and self.object_selected is not None:
            selected = self.transformed_object()
            if self.points:
                preview, omit = selected, self.object_selected
        if self.text_resize is not None:
            omit = self.text_resize
            preview = self.resized_text()
        self.doc.draw(cr, preview, omit)
        if selected is not None:
            self.draw_text_frame(cr, self.object_frame(selected), False, corners=True)
        if self.points and mode in ("Crop", "OCR"):
            x, y, width, height = self.doc.bounds
            left, top, w, h = rectangle(self.points[0], self.points[-1])
            draw_selection(cr, (left - x, top - y, w, h), width, height)
            px_w, px_h = round(left + w) - round(left), round(top + h) - round(top)
            draw_badge(cr, f"{px_w} × {px_h} px", left - x, top - y - 28, width, height)
        if mode == "Text" and self.text_edit is None:
            if self.text_resize is not None:
                self.draw_text_frame(cr, preview.points, True)
            elif self.points:
                self.draw_text_frame(cr, (self.points[0], self.points[-1]), False)
            elif self.text_selected is not None:
                self.draw_text_frame(cr, self.doc.marks[self.text_selected].points, True)

    def press(self, _widget, event):
        if self.text_edit is not None and event.type == Gdk.EventType.BUTTON_PRESS:
            self.finish_text()
            return True
        if self.tool == "Text" and event.button == 1:
            return self.text_press(event)
        if event.button == 1 and event.type == Gdk.EventType.BUTTON_PRESS:
            point = self.point(event)
            if self.tool == "Select":
                self.object_handle = self.object_corner_at(point)
                if self.object_handle is None:
                    self.object_selected = self.object_at(point)
                    self.sync_selection_style()
            if self.tool != "Select" or self.object_selected is not None:
                self.points = [point]
            self.area.queue_draw()

    def motion(self, _widget, event):
        if self.points:
            self.extend(self.point(event))
            self.area.queue_draw()

    def extend(self, point):
        if self.tool in ("Pen", "Highlighter"):
            if point != self.points[-1]:
                self.points.append(point)
        else:
            self.points[1:] = [point]

    def release(self, _widget, event):
        if event.button != 1 or not self.points:
            return
        self.extend(self.point(event))
        mode = self.tool
        bounds, marks = self.doc.state
        if mode == "Select":
            index = self.object_selected
            self.doc.change(bounds, marks[:index] + (self.transformed_object(),) + marks[index + 1:])
        elif mode in ("Crop", "OCR"):
            a, b = (tuple(map(round, point)) for point in (self.points[0], self.points[-1]))
            region = rectangle(a, b)
            if mode == "OCR":
                self.cancel_stroke()
                if region[2] and region[3]:
                    self.start_ocr(region)
                return
            if region[2] and region[3]:
                self.doc.change(region, marks)
        elif mode == "Text":
            if self.text_resize is not None:
                index = self.text_resize
                self.doc.change(bounds, marks[:index] + (self.resized_text(),) + marks[index + 1:])
                self.cancel_stroke()
                self.refresh()
                return
            a, b = (tuple(map(round, point)) for point in (self.points[0], self.points[-1]))
            x, y, w, h = rectangle(a, b)
            if w < 4 and h < 4:
                bx, by, bw, bh = bounds
                w, h = min(220, bw), min(65, bh)
                x, y = min(x, bx + bw - w), min(y, by + bh - h)
            mark = replace(self.preview(), points=((x, y), (x + w, y + h)))
            self.cancel_stroke()
            if w and h:
                self.start_text(mark)
            return
        else:
            self.doc.change(bounds, marks + (self.preview(),))
        self.cancel_stroke()
        self.refresh()

    def object_at(self, point):
        inside_rectangle = None
        for index in reversed(range(len(self.doc.marks))):
            mark = self.doc.marks[index]
            if mark.hit(point):
                return index
            if inside_rectangle is None and mark.tool == "Rectangle":
                x, y, w, h = rectangle(*mark.points)
                if x <= point[0] <= x + w and y <= point[1] <= y + h:
                    inside_rectangle = index
        return inside_rectangle

    def object_frame(self, mark):
        (left, top), (right, bottom) = mark.selection_frame()
        x, y, w, h = self.doc.bounds
        inset_x, inset_y = min(3, w / 4), min(3, h / 4)
        clamp_x = lambda p: max(x + inset_x, min(x + w - inset_x, p))
        clamp_y = lambda p: max(y + inset_y, min(y + h - inset_y, p))
        return (clamp_x(left), clamp_y(top)), (clamp_x(right), clamp_y(bottom))

    def object_corner_at(self, point):
        if self.object_selected is None:
            return None
        (x, y), (right, bottom) = self.object_frame(self.doc.marks[self.object_selected])
        tolerance = min(7, max(2, min(right - x, bottom - y) / 3))
        for px, side_x in ((x, -1), (right, 1)):
            for py, side_y in ((y, -1), (bottom, 1)):
                if abs(point[0] - px) <= tolerance and abs(point[1] - py) <= tolerance:
                    return side_x, side_y
        return None

    def transformed_object(self):
        mark = self.doc.marks[self.object_selected]
        if not self.points:
            return mark
        start, end = self.points[0], self.points[-1]
        dx, dy = round(end[0] - start[0]), round(end[1] - start[1])
        if self.object_handle is not None:
            return mark.resized(self.object_handle, dx, dy)
        return mark.translated(dx, dy)

    def draw_text_frame(self, cr, points, handle, corners=False):
        x, y, w, h = rectangle(*points)
        bx, by, bw, bh = self.doc.bounds
        cr.save()
        cr.rectangle(0, 0, bw, bh)
        cr.clip()
        cr.set_source_rgb(0.52, 0.40, 0.87)
        cr.set_line_width(1.5)
        cr.rectangle(x - bx, y - by, w, h)
        cr.stroke()
        if corners:
            size = max(3, min(7, w / 3, h / 3))
            for px in (x - bx, x + w - bx):
                for py in (y - by, y + h - by):
                    cr.rectangle(px - size / 2, py - size / 2, size, size)
            cr.fill()
        if handle:
            cr.rectangle(x + w - bx - 8, y + h - by - 8, 8, 8)
            cr.fill()
        cr.restore()

    def text_press(self, event):
        point = self.point(event)
        if self.text_resize is not None and event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
            return True
        if event.type == Gdk.EventType.BUTTON_PRESS and self.text_selected is not None:
            right, bottom = self.doc.marks[self.text_selected].points[-1]
            if abs(point[0] - right) <= 8 and abs(point[1] - bottom) <= 8:
                self.text_resize = self.text_selected
                self.points = [point]
                return True
        for index in reversed(range(len(self.doc.marks))):
            mark = self.doc.marks[index]
            if mark.tool == "Text":
                (x, y), (right, bottom) = mark.points
                if x <= point[0] <= right and y <= point[1] <= bottom:
                    self.text_selected = index
                    if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
                        self.start_text(mark, index)
                    self.area.queue_draw()
                    return True
        if event.type == Gdk.EventType.BUTTON_PRESS:
            self.text_selected = None
            self.points = [point]
            self.area.queue_draw()
        return True

    def resized_text(self):
        mark = self.doc.marks[self.text_resize]
        a, b = mark.points
        start, end = self.points[0], self.points[-1]
        x, y, w, h = self.doc.bounds
        right = min(x + w, max(a[0] + 1, b[0] + round(end[0] - start[0])))
        bottom = min(y + h, max(a[1] + 1, b[1] + round(end[1] - start[1])))
        return replace(mark, points=(a, (right, bottom)))

    def start_text(self, mark, index=None):
        x, y, w, h = rectangle(*mark.points)
        bx, by, bw, bh = self.doc.bounds
        view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False,
                            left_margin=TEXT_PADDING, right_margin=TEXT_PADDING,
                            top_margin=TEXT_PADDING, bottom_margin=TEXT_PADDING)
        color = tuple(round(c * 255) for c in mark.color)
        css = Gtk.CssProvider()
        css.load_from_data((f"textview, textview text {{ background: transparent; "
                            f"color: rgb{color}; caret-color: rgb{color}; font: bold {mark.text_size}px Sans; }}"
                            "textview text selection { background: alpha(#8e7ce1, 0.45); }").encode())
        view.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        view.get_buffer().set_text(mark.text)
        holder = Gtk.ScrolledWindow(halign=Gtk.Align.START, valign=Gtk.Align.START,
                                    margin_start=max(0, x - bx), margin_top=max(0, y - by),
                                    shadow_type=Gtk.ShadowType.IN)
        holder.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.EXTERNAL)
        holder.set_size_request(max(1, min(x + w, bx + bw) - max(x, bx)),
                                max(1, min(y + h, by + bh) - max(y, by)))
        holder.add(view)
        self.canvas.add_overlay(holder)
        self.text_edit = (index, mark, holder, view)
        holder.show_all()
        view.grab_focus()
        self.status.set_text("Click outside or press Ctrl+Enter to apply · Esc cancels")
        self.area.queue_draw()

    def finish_text(self, commit=True):
        if self.text_edit is None:
            return
        index, mark, holder, view = self.text_edit
        self.text_edit = None
        buffer = view.get_buffer()
        text = buffer.get_text(*buffer.get_bounds(), False)
        holder.destroy()
        bounds, marks = self.doc.state
        if commit and text.strip():
            mark = replace(mark, text=text)
            index = len(marks) if index is None else index
            self.doc.change(bounds, marks[:index] + (mark,) + marks[index + 1:])
        elif commit and index is not None:
            self.doc.change(bounds, marks[:index] + marks[index + 1:])
            index = None
        self.text_selected = index
        self.refresh()

    def error(self, title, detail):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.ERROR,
                                   buttons=Gtk.ButtonsType.CLOSE, text=title)
        dialog.format_secondary_text(str(detail))
        dialog.run()
        dialog.destroy()

    def start_ocr(self, region):
        if self.ocr_running:
            return
        try:
            png = io.BytesIO()
            self.doc.render(region).write_to_png(png)
        except (OSError, cairo.Error) as exc:
            self.error("Could not prepare OCR region", exc)
            return
        self.ocr_running = True
        self.refresh()
        language = self.ocr_language.get_active_id()
        threading.Thread(target=self.ocr_worker, args=(self.doc, png.getvalue(), language), daemon=True).start()

    def ocr_worker(self, document, png, language):
        try:
            text = recognize_text(png, language)
        except OSError as exc:
            GLib.idle_add(self.ocr_done, document, None, str(exc))
        else:
            GLib.idle_add(self.ocr_done, document, text, None)

    def ocr_done(self, document, text, detail):
        if self.closed:
            return
        self.ocr_running = False
        self.refresh()
        if document is not self.doc or not self.get_visible():
            return
        if detail is not None:
            self.error("OCR failed", detail)
            return

        dialog = Gtk.Dialog(title="Recognized text", transient_for=self, modal=True, use_header_bar=0)
        style_editor(dialog)
        dialog.get_style_context().add_class("ocr-results")
        gutter = 12
        icon_action(dialog, "Close", "Close", Gtk.ResponseType.CLOSE)
        content = dialog.get_content_area()
        content.set_border_width(gutter)
        content.set_spacing(gutter)
        content.connect("draw", draw_board)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.get_style_context().add_class("ocr-card")
        content.pack_start(card, True, True, 0)
        if text:
            copy = icon_action(dialog, "Copy", "Copy text", Gtk.ResponseType.OK)
            copy.get_style_context().add_class("ocr-copy")
            dialog.set_default_size(520, 300)
            scroll = Gtk.ScrolledWindow()
            view = Gtk.TextView(editable=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                left_margin=6, right_margin=6, top_margin=6, bottom_margin=6)
            view.get_buffer().set_text(text)
            scroll.add(view)
            card.pack_start(scroll, True, True, 0)
        else:
            card.add(Gtk.Label(label="No text found. Try selecting a tighter region around the text.",
                               wrap=True, max_width_chars=44, xalign=0))
        dialog.show_all()
        if text:
            view.grab_focus()
        if dialog.run() == Gtk.ResponseType.OK:
            clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            clipboard.set_text(text, -1)
            clipboard.store()
        dialog.destroy()

    def save(self, *_):
        self.finish_text()
        dialog = Gtk.FileChooserDialog(title="Save screenshot", transient_for=self,
                                       action=Gtk.FileChooserAction.SAVE)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Save", Gtk.ResponseType.ACCEPT)
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_current_name("screenshot.png")
        dialog.set_extra_widget(Gtk.Label(label="Use .png, .jpg, or .jpeg to choose the format.", visible=True))
        path = dialog.get_filename() if dialog.run() == Gtk.ResponseType.ACCEPT else None
        dialog.destroy()
        if not path:
            return False
        try:
            save_image(self.doc, path)
            self.saved_state = self.doc.state
            self.status.set_text(f"Saved {Path(path).name}")
            return True
        except (OSError, ValueError, cairo.Error, GLib.Error) as exc:
            self.error("Could not save screenshot", exc)
            return False

    def copy_image(self, *_):
        self.finish_text()
        try:
            surface = self.doc.render()
            image = Gdk.pixbuf_get_from_surface(surface, 0, 0, surface.get_width(), surface.get_height())
            if image is None:
                raise ValueError("Could not prepare the edited image for the clipboard.")
            clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            clipboard.set_image(image)
            clipboard.store()
        except (ValueError, cairo.Error, GLib.Error) as exc:
            self.error("Could not copy screenshot", exc)
            return
        self.status.set_text("Image copied — keep this window open until pasted if no clipboard manager is running.")

    def upload(self, *_):
        if self.uploading:
            return
        self.finish_text()
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                                   text=f"Upload the edited image to {UPLOAD_HOST}?")
        dialog.format_secondary_text("The link expires after 24 hours. Anyone with the link can view the image. "
                                     "Do not upload sensitive information.")
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Upload", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        confirmed = dialog.run() == Gtk.ResponseType.OK
        dialog.destroy()
        if not confirmed:
            return
        try:
            png = io.BytesIO()
            self.doc.render().write_to_png(png)
        except (OSError, cairo.Error) as exc:
            self.error("Could not prepare screenshot", exc)
            return
        self.uploading = True
        self.upload_button.set_sensitive(False)
        self.status.set_text("Uploading…")
        threading.Thread(target=self.upload_worker, args=(png.getvalue(),), daemon=True).start()

    def upload_worker(self, png):
        try:
            link = upload_png(png)
        except (OSError, ValueError, HTTPException) as exc:
            GLib.idle_add(self.upload_done, None, str(exc))
        else:
            GLib.idle_add(self.upload_done, link, None)

    def upload_done(self, link, detail):
        if self.closed:
            return
        self.uploading = False
        self.upload_button.set_sensitive(True)
        self.refresh()
        if link is None:
            self.error("Upload failed", detail)
            return
        dialog = Gtk.Dialog(title="Screenshot link · expires in 24 hours", transient_for=self, modal=True)
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        dialog.add_button("Copy link", Gtk.ResponseType.OK)
        entry = Gtk.Entry(text=link, editable=False, width_chars=48, margin=10)
        dialog.get_content_area().add(entry)
        dialog.show_all()
        if dialog.run() == Gtk.ResponseType.OK:
            clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            clipboard.set_text(link, -1)
            clipboard.store()
            self.status.set_text("Link copied — keep this window open until pasted if no clipboard manager is running.")
        dialog.destroy()


def show_selector(on_capture, on_cancel):
    root = Gdk.get_default_root_window()
    width, height = root.get_width(), root.get_height()
    image = Gdk.pixbuf_get_from_window(root, 0, 0, width, height)
    if image is None:
        return False
    Selector(image, width, height, on_capture, on_cancel).show_all()
    return True


def main():
    if not isinstance(Gdk.Display.get_default(), GdkX11.X11Display):
        print("screenshot.py needs an Xorg session and access to its DISPLAY.", file=sys.stderr)
        return 1
    if not show_selector(lambda image: Editor(image).show_all(), Gtk.main_quit):
        print("Could not capture the Xorg screen.", file=sys.stderr)
        return 1
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
