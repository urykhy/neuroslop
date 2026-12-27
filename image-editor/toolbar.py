import math

import cairo
from gi.repository import Gtk

from brushes import BRUSHES
from document import Mark
from shortcuts import tip


# Coordinates on a 24 px grid. Separate strokes with a slash.
TOOLS = {
    'Select': ('V', '5 3 20 13 13 14 9 21 5 3'),
    'Area': ('M', '4 4 20 4 20 20 4 20 4'),
    'Crop': ('C', '7 2 7 17 22 17/2 7 17 7 17 22'),
    'Pen': ('P', '4 20 5 15 17 3 21 7 9 19 4 20/14 6 18 10'),
    'Line': ('L', '4 20 20 4'),
    'Arrow': ('A', '4 20 20 4/9 4 20 4 20 15'),
    'Rectangle': ('R', '3 5 21 5 21 19 3 19 3 5'),
    'Ellipse': ('E', ''),
    'Text': ('T', '5 8 5 4 19 4 19 8/12 4 12 20/8 20 16 20'),
    'Highlight': ('H', '6 14 16 4 21 9 11 19 6 14/8 16 4 20 10 18/3 21 20 21'),
    'Eraser': ('X', '4 15 15 4 21 10 11 20 9 20 4 15/9 10 15 16/11 20 21 20'),
    'Fill': ('F', '3 13 12 4 19 11 10 20 3 13/5 3 12 10/19 16 17 20 21 20 19 16'),
    'Pick': ('I', '12 5 19 12/14 7 18 3 21 6 17 10/13 7 4 16 3 21 8 20 17 11'),
    'Blur': ('B', '12 3 18 12 19 15 18 18 15 21 9 21 6 18 5 15 6 12 12 3/9 15 10 17 12 18'),
    'Pixelate': ('K', '4 4 10 4 10 10 4 10 4 4/14 4 20 4 20 10 14 10 14 4/4 14 10 14 10 20 4 20 4 14/14 14 20 14 20 20 14 20 14 14'),
}

TOOL_HELP = {
    'Select': 'Drag to move or pull a corner to resize. Shift keeps movement on one axis.',
    'Area': 'Drag to select pixels. Adjust the outline, then press Enter to move pixels.',
    'Crop': 'Drag a crop box. Press Enter to apply or Esc to cancel.',
    'Pen': 'Choose a brush and drag to draw. Shift draws straight strokes. [ and ] change size.',
    'Line': 'Drag to draw a line. Hold Shift to snap to 45° increments.',
    'Arrow': 'Hold Shift to snap. When linked, the tip picks the image first, then the tail.',
    'Rectangle': 'Drag between opposite corners. Hold Shift for a square.',
    'Ellipse': 'Drag a box around the oval. Hold Shift for a circle.',
    'Text': 'Click or drag a box to type. Double-click text to edit it. Ctrl+Enter applies.',
    'Highlight': 'Drag to highlight. Hold Shift for a straight stroke.',
    'Eraser': 'Drag to erase to transparency. Hold Shift for a straight stroke.',
    'Fill': 'Click to recolor connected pixels of the same color.',
    'Pick': 'Click a pixel to sample its color and switch to the pen.',
    'Blur': 'Brush on blur or drag a rectangle. Adjust the blur radius separately from brush size.',
    'Pixelate': 'Paint pixels or drag a rectangle. Adjust block size separately from brush size.',
}

DISK = '3 3 17 3 21 7 21 21 3 21 3 3/7 3 7 10 16 10 16 3/13 5 13 8/7 21 7 14 17 14 17 21'

CSS = b'''
#editor .palette {background: @theme_base_color; border: 1px solid alpha(@theme_fg_color,.13);
  border-radius: 12px; padding: 5px; box-shadow: 0 2px 5px alpha(black,.08);}
#editor .palette button, #editor .flat {border: none; background: none; box-shadow: none;
  border-radius: 7px; padding: 4px; min-height: 24px; min-width: 24px;}
#editor .palette button {color: @theme_text_color;}
#editor .palette button:disabled {color: alpha(@theme_text_color,.32);}
#editor .status {background: alpha(@theme_bg_color,.93); padding: 5px 8px; border-radius: 6px;}
#editor .palette button:hover, #editor .flat:hover {background: alpha(@theme_fg_color,.09);}
#editor .palette button.active {background: #e5e1ff; color: #473bb0;}
#editor .link-drawings {padding: 4px; min-height: 24px; min-width: 24px; border: none;
  border-radius: 7px; background: transparent; box-shadow: none;}
#editor .link-drawings:hover {background: alpha(@theme_fg_color,.1);}
#editor .link-drawings:checked {background: #e5e1ff; color: #473bb0;}
#editor .primary {background: #6254cd; color: white; border: none; text-shadow: none;
  box-shadow: none; border-radius: 8px; padding: 4px 16px;}
#editor .primary:hover {background: #5244bc;}
#editor .swatch {padding: 0; min-width: 24px; min-height: 24px; background: none;
  border: none; box-shadow: none; border-radius: 6px;}
#editor .swatch:hover {background: alpha(@theme_fg_color,.12);}
#editor-dialog {background: @theme_base_color; color: @theme_text_color; border: none; box-shadow: none;}
#editor-dialog headerbar {background: @theme_base_color; color: @theme_text_color;
  border: none; box-shadow: none; padding: 6px 12px; min-height: 34px;}
#editor-dialog headerbar .title {font-size: 115%; font-weight: bold;}
#editor-dialog .keycap {background: alpha(@theme_text_color,.055); color: @theme_text_color;
  border: 1px solid alpha(@theme_text_color,.16); border-bottom-width: 2px;
  border-radius: 6px; min-width: 14px; padding: 3px 6px; font-size: 92%;}
#editor-dialog spinbutton {border-radius: 8px; border: 1px solid alpha(@theme_text_color,.22);
  box-shadow: none;}
#editor-dialog spinbutton:focus {border-color: #8475e3;}
#editor-dialog spinbutton button {background: transparent; box-shadow: none; border: none;}
#editor-dialog spinbutton button:hover {background: alpha(@theme_text_color,.08);}
#editor-dialog .action {border-radius: 8px; padding: 5px 16px; box-shadow: none; text-shadow: none;
  border: none; background: alpha(@theme_text_color,.08); color: @theme_text_color;}
#editor-dialog .action:hover {background: alpha(@theme_text_color,.14);}
#editor-dialog .action.primary, #editor-dialog check:checked {background: #6254cd; color: white; border: none;}
#editor-dialog .action.primary:hover {background: #5244bc;}
#editor-dialog .action:disabled {background: alpha(@theme_text_color,.05); color: alpha(@theme_text_color,.38);}
#editor-dialog .timeline {border-radius: 12px; border: 1px solid alpha(@theme_text_color,.13); padding: 5px;}
#editor-dialog .timeline row {padding: 3px 6px; margin: 1px; border-radius: 8px;}
#editor-dialog .eye {background: none; box-shadow: none; border: none; color: inherit;
  border-radius: 6px; padding: 3px; min-width: 22px; min-height: 22px;}
#editor-dialog .eye:hover {background: alpha(#8475e3,.2);}
#editor-dialog .eye:disabled {opacity: .25;}
#editor-dialog .timeline row:hover {background: alpha(@theme_text_color,.06);}
#editor-dialog .timeline row:selected {background: #e5e1ff; color: #473bb0; outline-color: #796ce0;}
#editor-dialog .step-number {font-size: 90%; font-feature-settings: 'tnum'; opacity: .62;}
#editor-dialog .current-step {background: #6254cd; color: white; font-size: 85%;
  border-radius: 7px; padding: 3px 8px;}
#editor-dialog .preview {background: @theme_bg_color; border-radius: 10px;}
'''


def icon(widget, cr, name):
    color = widget.get_style_context().get_color(widget.get_state_flags())
    cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
    cr.translate(widget.get_allocated_width()/2, widget.get_allocated_height()/2)
    cr.scale(.94, .94)
    cr.translate(-12, -12)
    cr.set_line_width(1.8)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    if name == 'Link':
        cr.translate(12, 12)
        cr.rotate(-math.pi/4)
        for _ in range(2):
            cr.move_to(-1, -4)
            cr.arc_negative(-7, 0, 4, -math.pi/2, -3*math.pi/2)
            cr.line_to(-1, 4)
            cr.rotate(math.pi)
        cr.move_to(-5, 0)
        cr.line_to(5, 0)
    elif name == 'Ellipse':
        cr.arc(12, 12, 8.5, 0, math.tau)
    else:
        if name == 'Area':
            cr.set_dash([3, 3])
        path = DISK if name in ('Save', 'Save as') else TOOLS[name][1]
        if name == 'Save as':
            cr.scale(.78, .78)
        for stroke in path.split('/'):
            coords = iter(map(int, stroke.split()))
            cr.move_to(next(coords), next(coords))
            for x, y in zip(coords, coords):
                cr.line_to(x, y)
    cr.stroke()
    if name == 'Save as':
        cr.scale(1/.78, 1/.78)
        cr.move_to(16, 20)
        cr.line_to(23, 20)
        cr.move_to(19.5, 16.5)
        cr.line_to(19.5, 23.5)
        cr.stroke()


def line_icon(name):
    area = Gtk.DrawingArea(width_request=22, height_request=22)
    area.connect('draw', icon, name)
    return area


def button(box, label, action, tooltip=None, style='flat'):
    btn = Gtk.Button()
    if isinstance(label, str):
        btn.set_label(label)
    else:
        btn.add(label)
    if tooltip:
        btn.set_tooltip_text(tooltip)
        btn.get_accessible().set_name(tooltip.splitlines()[0])
    btn.get_style_context().add_class(style)
    btn.connect('clicked', lambda *_: action())
    box.pack_start(btn, False, False, 0)
    return btn


def palette(box, choose):
    box.get_style_context().add_class('palette')
    buttons = {}
    for name, (key, _) in TOOLS.items():
        if name in ('Pen', 'Eraser', 'Blur'):
            box.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 3)
        tip = f'{name} ({key})\n{TOOL_HELP[name]}'
        buttons[name] = button(box, line_icon(name), lambda tool=name: choose(tool), tip)
    return buttons


def brush_picker(box, choose):
    popover = Gtk.Popover(position=Gtk.PositionType.BOTTOM)
    picker = button(box, 'Pen ▾', popover.popup, 'Choose an editable brush', 'default')
    popover.set_relative_to(picker)
    items = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin=6, spacing=2)
    popover.add(items)

    def select(name):
        popover.popdown()
        choose(name)

    def sample(widget, cr, name):
        width, opacity = BRUSHES[name]
        points = tuple((12+x, 18+5*math.sin(x/14)) for x in range(92))
        ink = widget.get_style_context().get_color(widget.get_state_flags())
        color = tuple(round(v*255) for v in (ink.red, ink.green, ink.blue))
        Mark('Pen', points, color, min(width, 20), brush=name, opacity=opacity).draw(cr)

    for name in BRUSHES:
        row = Gtk.Box(spacing=8)
        swatch = Gtk.DrawingArea(width_request=116, height_request=36)
        swatch.connect('draw', sample, name)
        row.add(swatch)
        row.add(Gtk.Label(label=name))
        button(items, row, lambda n=name: select(n), name)
    items.show_all()
    return picker


def action_button(box, name, tooltip, action):
    image = Gtk.Image.new_from_icon_name(name + '-symbolic', Gtk.IconSize.BUTTON)
    image.set_pixel_size(19)
    return button(box, image, action, tooltip)


def action_menu(box, name, tooltip, entries):
    popover = Gtk.Popover(position=Gtk.PositionType.RIGHT)
    btn = action_button(box, name, tooltip, popover.popup)
    popover.set_relative_to(btn)
    items = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin=6)
    popover.add(items)
    def run(action):
        popover.popdown()
        action()
    for label, action, help_text in entries:
        item = button(items, label, lambda fn=action: run(fn), help_text)
        item.get_child().set_xalign(0)
    items.show_all()


def actions(box, editor):
    box.get_style_context().add_class('palette')
    action_button(box, 'document-new', tip('New image'), editor.new)
    editor.open_button = action_button(box, 'document-open',
        tip('Open image') + '\nRight-click: ' + tip('Recent files'), editor.open)
    editor.open_button.connect('button-press-event', editor.open_press)
    button(box, line_icon('Save'), editor.save, tip('Save'))
    button(box, line_icon('Save as'), editor.save_as, tip('Save as'))
    box.add(Gtk.Separator())
    undo = action_button(box, 'edit-undo', tip('Undo'), editor.history)
    redo = action_button(box, 'edit-redo', tip('Redo'), lambda: editor.history(True))
    action_button(box, 'document-open-recent', tip('History'), editor.show_history)
    box.add(Gtk.Separator())
    action_button(box, 'edit-copy', tip('Copy') + '\nCopy selected objects, area or image', editor.copy)
    action_button(box, 'edit-paste', tip('Paste') + '\nPaste objects or image', editor.paste)
    editor.objects = action_button(box, 'view-list', 'Select and arrange objects (right-click canvas)', editor.object_menu)
    box.add(Gtk.Separator())
    action_menu(box, 'view-fullscreen', 'Resize image or canvas', [
        ('Resize image…', editor.resize_image, 'Scale the image to new pixel dimensions.'),
        ('Canvas size…', editor.canvas_size, 'Add or trim space around the image without scaling it.')])
    action_menu(box, 'object-rotate-right', 'Rotate or flip the image', [
        ('Rotate right', lambda: editor.rotate(90), 'Rotate 90° clockwise.'),
        ('Rotate left', lambda: editor.rotate(-90), 'Rotate 90° counterclockwise.'),
        ('Rotate 180°', lambda: editor.rotate(180), 'Turn the image upside down.'),
        ('Rotate…', editor.rotate, 'Choose a rotation angle in degrees.'),
        ('Flip horizontally', lambda: editor.flip(True), 'Swap the left and right sides.'),
        ('Flip vertically', lambda: editor.flip(False), 'Swap the top and bottom.')])
    action_menu(box, 'preferences-system', 'Adjust brightness, contrast or colors', [
        ('Brightness and contrast…', editor.adjust, 'Adjust light levels and contrast across the image.'),
        ('Grayscale', editor.gray, 'Convert colors to shades of gray.')])
    return undo, redo
