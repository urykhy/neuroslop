import sys
import threading
from dataclasses import replace
from pathlib import Path

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, Gio, GLib, Gtk, Pango
from PIL import Image

from canvas import Canvas, size_preview
from document import ATTACHABLE, GLOBAL, Bitmap, Document, Mark, adjusted, check_size, copies, load, pixels, pixbuf, save
from preview import FilePreview
from recent import RecentFiles
from settings import Settings
from shortcuts import HELP_KEY, ShortcutWindow, control_command, tip
from toolbar import CSS, TOOLS, actions, brush_picker, button, line_icon, palette


def row(parent, centered=False, spacing=6):
    box = Gtk.Box(spacing=spacing)
    if centered:
        box.set_halign(Gtk.Align.CENTER)
    parent.pack_start(box, False, False, 0)
    return box


def spin(value, minimum=1, maximum=32767):
    widget = Gtk.SpinButton.new_with_range(minimum, maximum, 1)
    widget.set_value(value)
    widget.set_numeric(True)
    return widget


class Editor(Gtk.Window):
    def __init__(self, settings=None):
        super().__init__(name='editor')
        self.settings = settings or Settings()
        self.doc = Document(Image.new('RGBA', (960, 540), 'white'))
        self.path = None
        self.quality = 92
        self.initial_blank = True
        self.busy = self.updating = self.closed = False
        self.text_edit = None
        self.history_window = None
        self.help_window = None
        self.clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        # A distinct X selection owner distinguishes editable object copies from
        # plain images, even if another app puts identical pixels on the clipboard.
        self.object_owner = Gtk.Invisible()
        self.object_owner.realize()
        Gtk.selection_add_target(self.object_owner, Gdk.SELECTION_CLIPBOARD,
                                 Gdk.Atom.intern('image/png', False), 0)
        self.object_owner.connect('selection-get', self.provide_image)
        self.object_owner.connect('selection-clear-event', self.clear_objects)
        self.copied = ()
        self.copied_image = None
        screen = self.get_display().get_monitor(0).get_workarea()
        self.set_default_size(min(1120, screen.width-32), min(800, screen.height-64))
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        root = Gtk.Overlay()
        self.add(root)
        self.canvas = Canvas(self)
        self.workspace = Gtk.Overlay()
        self.workspace.add(self.canvas)
        self.workspace.connect('get-child-position', self.position_text)
        root.add(self.workspace)
        self.clicks = Gtk.GestureMultiPress.new(self)
        self.clicks.set_button(0)
        self.clicks.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.clicks.connect('pressed', self.outside_text)
        self.rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                            halign=Gtk.Align.START, valign=Gtk.Align.START, margin=12)
        self.undo_btn, self.redo_btn = actions(self.rail, self)
        self.top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                           halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin_top=12)
        self.tools = palette(row(self.top, True, 2), self.choose)
        props = row(self.top, True)
        props.get_style_context().add_class('status')
        props.set_size_request(-1, 38)
        self.hint = Gtk.Label()
        self.hint.get_style_context().add_class('dim-label')
        props.add(self.hint)
        self.brush_picker = brush_picker(props, self.choose_brush)
        self.mode = Gtk.ComboBoxText()
        for mode in ('Brush', 'Rectangle'):
            self.mode.append_text(mode)
        self.mode.set_tooltip_text('Paint the effect or drag a rectangular region')
        self.mode.connect('changed', self.change_mode)
        props.add(self.mode)
        self.diameter_row = row(props)
        self.diameter_row.add(Gtk.Label(label='Size'))
        self.diameter = spin(40, 1, 512)
        self.diameter.set_tooltip_text('Brush diameter in pixels ([ and ])')
        self.diameter.connect('value-changed', lambda s: self.style(diameter=s.get_value_as_int()))
        self.diameter_row.add(self.diameter)
        self.soft = Gtk.CheckButton(label='Soft')
        self.soft.set_tooltip_text('Feather the edges of the blur stroke')
        self.soft.connect('toggled', lambda b: self.style(soft=b.get_active()))
        props.add(self.soft)
        self.colors = row(props, spacing=2)
        for color in ('#202229', '#e03131', '#f08c00', '#2f9e44', '#1971c2', '#7048e8', '#ffffff'):
            swatch = Gtk.DrawingArea(width_request=22, height_request=22)
            rgb = tuple(bytes.fromhex(color[1:]))
            swatch.connect('draw', self.swatch, rgb)
            button(self.colors, swatch, lambda c=rgb: self.style(color=c), f'Use color {color}', 'swatch')
        self.picker = Gtk.ColorButton(title='Custom color')
        self.picker.set_tooltip_text('Choose a custom color')
        self.picker.connect('color-set', self.color_set)
        self.colors.add(self.picker)
        self.font_label = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, max_width_chars=14)
        self.font_button = button(props, self.font_label, self.choose_font, 'Choose font and style', 'default')
        self.edit_levels = button(props, 'Edit levels…', lambda: self.adjust(edit=True),
                                  'Change this brightness and contrast adjustment', 'default')
        self.sizes = row(props)
        self.strength_label = Gtk.Label()
        self.sizes.add(self.strength_label)
        self.size = spin(4, 1, 512)
        self.size.connect('value-changed', lambda s: self.style(width=s.get_value_as_int()))
        self.sizes.add(self.size)
        self.sizes.add(Gtk.Label(label='px'))
        self.opacity = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 100, 1)
        self.opacity.set_size_request(134, -1)
        self.opacity.set_value_pos(Gtk.PositionType.RIGHT)
        self.opacity.set_tooltip_text('Opacity of the tool or selected objects')
        self.opacity.get_accessible().set_name('Opacity')
        self.opacity.connect('format-value', lambda _, value: f'{value:.0f}%')
        self.opacity.connect('value-changed', self.opacity_changed)
        self.opacity.connect('event-after', self.opacity_released)
        props.add(self.opacity)
        self.link = Gtk.ToggleButton(active=True)
        self.link.add(line_icon('Link'))
        self.link.get_style_context().add_class('link-drawings')
        self.link.get_accessible().set_name('Automatically attach drawings to images')
        self.link.set_tooltip_text('Attach new drawings to the image underneath. Turn off to draw independently.')
        self.link.connect('toggled', self.toggle_link)
        props.add(self.link)
        self.fill = Gtk.CheckButton(label='Filled')
        self.fill.set_tooltip_text('Fill the shape with the selected color instead of drawing an outline')
        self.fill.connect('toggled', lambda s: self.style(filled=s.get_active()))
        props.add(self.fill)
        self.cropbar = row(props)
        ratio = Gtk.ComboBoxText()
        ratio.set_tooltip_text('Choose a crop aspect ratio or Free to resize without constraints')
        for name in ('Free', '1 : 1', '4 : 3', '16 : 9', '3 : 4', '9 : 16'):
            ratio.append_text(name)
        ratio.set_active(0)
        ratio.connect('changed', self.ratio_changed)
        self.cropbar.add(ratio)
        self.apply_crop = button(self.cropbar, 'Apply crop', self.crop, 'Apply crop (Enter)', 'primary')
        self.lock_ratio = Gtk.CheckButton(label='Lock ratio')
        self.lock_ratio.set_tooltip_text('Preserve the current proportions, or hold Shift while resizing')
        self.lock_ratio.connect('toggled', self.lock_changed)
        props.add(self.lock_ratio)
        self.move_area = button(props, 'Move pixels', self.canvas.arm_move, 'Move pixels (Enter)', 'primary')
        self.turn = button(props, 'Rotate…', self.rotate_selection,
                           'Rotate only this selection. Drag the round handle; Shift snaps to 15°.', 'default')
        self.export_area = button(props, 'Save selection…', self.save_selection,
                                  tip('Save selection'), 'default')
        foot = Gtk.Box(spacing=2, halign=Gtk.Align.END, valign=Gtk.Align.END, margin=12)
        foot.get_style_context().add_class('palette')
        left = Gtk.Box(spacing=8, halign=Gtk.Align.START, valign=Gtk.Align.END, margin=12)
        help_box = Gtk.Box()
        help_box.get_style_context().add_class('palette')
        left.add(help_box)
        self.help_button = button(help_box, '?', self.show_help, f'Keyboard shortcuts ({HELP_KEY})')
        self.help_button.get_accessible().set_name('Keyboard shortcuts')
        self.help_button.get_child().set_markup('<big><b>?</b></big>')
        self.info = Gtk.Label(valign=Gtk.Align.CENTER)
        left.add(self.info)
        self.info.get_style_context().add_class('status')
        self.info.get_style_context().add_class('dim-label')
        self.controls = []
        for control in (self.rail, self.top, left, foot):
            # Give each floating bar a window so GTK's delayed tooltip lookup
            # targets the hovered control rather than the canvas beneath it.
            layer = Gtk.EventBox(halign=control.get_halign(), valign=control.get_valign())
            layer.add(control)
            root.add_overlay(layer)
            self.controls.append(layer)
        button(foot, '−', lambda: self.canvas.scale(self.canvas.zoom/1.2), tip('Zoom out'))
        self.percent = button(foot, '100%', lambda: self.canvas.scale(1), tip('Actual size'))
        button(foot, '+', lambda: self.canvas.scale(self.canvas.zoom*1.2), tip('Zoom in'))
        button(foot, 'Fit', self.canvas.fit, tip('Fit to window'))
        self.connect('key-press-event', self.key)
        self.connect('key-release-event', self.release_key)
        self.connect('focus-out-event', self.clear_space)
        self.connect('delete-event', lambda *_: not self.confirm(self.destroy))
        self.connect('destroy', self.destroyed)
        self.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        self.drag_dest_add_uri_targets()
        self.connect('drag-data-received', self.drop)
        self.show_all()
        self.canvas.grab_focus()
        self.canvas.fit(False)

    def insets(self):
        if not self.controls[0].get_visible():
            return (16, 16, 16, 16)
        return (self.rail.get_preferred_width()[1], self.top.get_preferred_height()[1]+12,
                16, self.controls[-1].get_preferred_height()[1])

    def toggle_controls(self):
        visible = not self.controls[0].get_visible()
        if not self.text_edit:
            self.canvas.grab_focus()
        for control in self.controls:
            control.set_visible(visible)

    def destroyed(self, *_):
        self.closed = True
        self.object_owner.destroy()
        if Gtk.main_level():
            Gtk.main_quit()

    @staticmethod
    def swatch(widget, cr, color):
        cr.arc(widget.get_allocated_width()/2, widget.get_allocated_height()/2, 9, 0, 6.284)
        cr.set_source_rgb(*(v/255 for v in color))
        cr.fill_preserve()
        cr.set_source_rgba(0, 0, 0, .16)
        cr.set_line_width(1)
        cr.stroke()

    def color_set(self, picker):
        c = picker.get_rgba()
        self.style(color=tuple(round(255*v) for v in (c.red, c.green, c.blue)))

    def choose_brush(self, name):
        c = self.canvas
        if c.selected:
            if name != c.selected.brush:
                width, opacity = c.brush_settings[name]
                self.style(brush=name, width=width, opacity=opacity)
        else:
            c.brush = name
            self.refresh()
        c.grab_focus()

    def change_mode(self, combo):
        if self.updating:
            return
        c = self.canvas
        c.effect_modes[c.tool] = combo.get_active_text()
        c.grab_focus()

    def toggle_link(self, toggle):
        self.canvas.link_drawings = toggle.get_active()
        self.canvas.grab_focus()
        self.refresh()

    def opacity_changed(self, scale):
        if self.updating:
            return
        c = self.canvas
        opacity = round(scale.get_value())
        event = Gtk.get_current_event()
        if c.selected and event and event.type in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.MOTION_NOTIFY):
            # Show the drag immediately, but save just one undo step on release.
            c.preview = c.modify_selection(c.frame, lambda mark: replace(mark, opacity=opacity))
            c.queue_draw()
        else:
            self.style(opacity=opacity)

    def opacity_released(self, scale, event):
        c = self.canvas
        if event.type == Gdk.EventType.BUTTON_RELEASE and c.preview and not c.drag:
            self.doc.commit(c.preview)
            c.preview = None
            self.refresh()

    def choose_font(self):
        c = self.canvas
        font = c.selected.font if c.selected else c.font
        dialog = Gtk.FontChooserDialog(title='Choose font', transient_for=self, modal=True)
        dialog.set_level(Gtk.FontChooserLevel.STYLE)
        dialog.set_font(font + ' 16')
        if c.selected:
            dialog.set_preview_text(c.selected.text[:100])
        if dialog.run() == Gtk.ResponseType.OK:
            desc = dialog.get_font_desc()
            if desc:
                desc.unset_fields(Pango.FontMask.SIZE)
                self.style(font=desc.to_string())
        dialog.destroy()
        c.grab_focus()

    def ratio_changed(self, combo):
        self.canvas.ratio = [None, 1, 4/3, 16/9, 3/4, 9/16][combo.get_active()]
        self.canvas.reset()
        self.refresh()

    def lock_changed(self, button):
        if self.updating:
            return
        c = self.canvas
        if button.get_active():
            x, y, r, b = c.region or c.selected.local_box
            c.locked_ratio = (r-x)/(b-y)
        else:
            c.locked_ratio = None
        c.grab_focus()

    def style(self, **changes):
        if self.updating:
            return
        c = self.canvas
        if c.selected:
            self.doc.commit(c.modify_selection(c.frame, lambda mark: replace(mark, **changes)))
        else:
            if c.tool == 'Pen':
                width, opacity = c.brush_settings[c.brush]
                c.brush_settings[c.brush] = changes.pop('width', width), changes.pop('opacity', opacity)
            elif 'opacity' in changes:
                c.opacities[c.tool] = changes.pop('opacity')
            if c.tool in c.effect_modes:
                if 'diameter' in changes:
                    c.diameters[c.tool] = changes.pop('diameter')
                if 'width' in changes:
                    c.strengths[c.tool] = changes.pop('width')
            for name, value in changes.items():
                if name == 'width' and c.tool == 'Text':
                    name = 'font_size'
                setattr(c, name, value)
        self.refresh()

    def choose(self, tool):
        self.canvas.reset()
        self.canvas.tool = tool
        self.canvas.grab_focus()
        self.refresh()

    def status(self):
        c = self.canvas
        w, h = c.frame.size
        info = f'{w} × {h} px'
        if c.region:
            x, y, r, b = c.region
            info += f'     Selection  {r-x} × {b-y} px'
        elif self.path:
            info += '     ' + self.path.suffix[1:].upper()
        if c.drag == 'rotate':
            angle = c.selected.angle if c.selected else 0
            info = f'Rotation  {angle:.1f}°   ·   Shift snaps to 15°   ·   Esc cancels'
        if self.text_edit:
            info = 'Click outside or Ctrl+Enter to apply · Esc to cancel'
        self.info.set_text('Working…' if self.busy else info)
        self.percent.set_label(f'{c.zoom*100:.1f}%'.replace('.0%', '%'))

    def refresh(self):
        if self.history_window:
            self.sync_history()
        self.updating = True
        c = self.canvas
        title = self.path.name if self.path else 'Untitled'
        self.set_title(('• ' if self.doc.frame is not self.doc.saved else '') + title + ' — Image Editor')
        self.undo_btn.set_sensitive(bool(self.doc.past))
        self.redo_btn.set_sensitive(bool(self.doc.future))
        for name, btn in self.tools.items():
            style = btn.get_style_context()
            if name == c.tool:
                style.add_class('active')
            else:
                style.remove_class('active')
        mark = c.selected
        tool = 'Group' if c.extra else mark.tool if mark else c.tool
        hints = {'Select': 'Click to select · Shift+click for multiple objects · Right-click for actions',
                 'Group': f'{len(c.indices)} objects · Right-click for actions',
                 'Cut': 'Cut region', 'Adjust': 'Brightness and contrast', 'Grayscale': 'Grayscale',
                 'Area': 'Drag to select pixels',
                 'Pixels': 'Image',
                 'Pick': 'Click a pixel to pick its color', 'Crop': 'Drag a crop area',
                 'Blur': 'Blur radius', 'Pixelate': 'Block size'}
        if c.region and tool == 'Area':
            hints['Area'] = 'Drag pixels · Esc to adjust' if c.ready else 'Drag to adjust'
        self.move_area.set_visible(tool == 'Area' and bool(c.region) and not c.ready)
        self.turn.set_visible(c.can_rotate)
        self.lock_ratio.set_visible(tool == 'Pixels' or self.move_area.get_visible())
        self.lock_ratio.set_active(c.locked_ratio is not None)
        self.export_area.set_visible(tool in ('Area', 'Crop') and bool(c.region))
        self.hint.set_text(hints.get(tool, tool))
        self.link.set_visible(not mark and tool in ATTACHABLE and any(
            m.tool == 'Pixels' and m.visible for m in c.frame.marks))
        effect = tool in c.effect_modes
        self.hint.set_visible(tool != 'Pen' and not effect)
        self.mode.set_visible(effect and not mark)
        self.strength_label.set_visible(effect)
        self.diameter_row.set_visible(effect and bool(mark.diameter if mark else c.brush_diameter))
        self.soft.set_visible(tool == 'Blur' and self.diameter_row.get_visible())
        self.soft.set_active(mark.soft if mark else c.soft)
        self.opacity.set_size_request(98 if effect or self.link.get_visible() else 134, -1)
        self.brush_picker.set_visible(tool == 'Pen')
        self.opacity.set_visible(tool not in ('Select', 'Crop', 'Area', 'Pick'))
        width = mark.width if mark else c.font_size if tool == 'Text' else c.width
        opacity = mark.opacity if mark else c.opacity
        if effect:
            self.mode.set_active(0 if c.effect_modes[tool] == 'Brush' else 1)
            self.diameter.set_value(mark.diameter if mark else c.diameters[tool])
            self.strength_label.set_text('Radius' if tool == 'Blur' else 'Block')
            width = mark.width if mark else c.strengths[tool]
        if tool == 'Pen':
            brush = mark.brush if mark else c.brush
            self.brush_picker.set_label(brush + ' ▾')
            width, opacity = (mark.width, mark.opacity) if mark else c.brush_settings[brush]
        self.opacity.set_value(opacity)
        self.font_button.set_visible(tool == 'Text')
        self.edit_levels.set_visible(tool == 'Adjust')
        if tool == 'Text':
            font = mark.font if mark else c.font
            self.font_label.set_text(font + ' ▾')
            self.font_button.set_tooltip_text('Choose font and style: ' + font)
        self.colors.set_visible(tool not in hints and tool != 'Eraser')
        self.sizes.set_visible(tool not in ('Select', 'Pixels', 'Crop', 'Area', 'Pick', 'Fill',
                                            'Cut', 'Group', *GLOBAL))
        size_name = {'Text': 'Font size', 'Blur': 'Blur radius', 'Pixelate': 'Block size',
                     'Eraser': 'Eraser width'}.get(tool, 'Stroke width')
        self.size.set_tooltip_text(f'{size_name} in pixels')
        self.fill.set_visible(tool in ('Rectangle', 'Ellipse'))
        self.fill.set_active(mark.filled if mark else c.filled)
        self.cropbar.set_visible(tool == 'Crop')
        self.apply_crop.set_sensitive(bool(c.region))
        color = mark.color if mark else c.color
        self.picker.set_rgba(Gdk.RGBA(*(v/255 for v in color), 1))
        self.size.set_value(width)
        self.status()
        c.queue_draw()
        self.updating = False

    def commit(self, frame):
        self.initial_blank = False
        resize = frame.size != self.doc.frame.size
        self.canvas.reset()
        self.doc.commit(frame)
        if resize:
            self.canvas.fit(False)
        else:
            self.refresh()

    def history(self, redo=False):
        old = self.doc.frame.size
        self.canvas.reset()
        self.doc.undo(redo)
        if old != self.doc.frame.size:
            self.canvas.fit(False)
        else:
            self.refresh()

    def show_history(self):
        if self.history_window:
            self.history_window.present()
            return
        dialog = Gtk.Window(name='editor-dialog', title='History', transient_for=self,
                            destroy_with_parent=True, resizable=False)
        self.history_window = dialog
        dialog.connect('destroy', self.history_closed)
        dialog.connect('key-press-event', self.history_key)
        dialog.set_titlebar(Gtk.HeaderBar(title='History', show_close_button=True))
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        dialog.add(area)
        area.set_margin_start(16)
        area.set_margin_end(16)
        area.set_margin_bottom(12)
        area.set_spacing(12)
        self.history_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, activate_on_single_click=True)
        self.history_list.connect('row-selected', self.history_selected)
        self.history_list.connect('row-activated', self.history_activate)
        scroll = Gtk.ScrolledWindow(width_request=400, height_request=254)
        scroll.get_style_context().add_class('timeline')
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.history_list)
        area.add(scroll)
        footer = row(area, spacing=8)
        self.history_hint = Gtk.Label(xalign=0)
        self.history_hint.get_style_context().add_class('dim-label')
        footer.pack_start(self.history_hint, True, True, 0)
        self.jump = button(footer, 'Go to step', self.jump_history,
                           'Restore this step. A new edit replaces later history.', 'action')
        self.history_state = None
        self.sync_history()
        dialog.show_all()
        x, y = self.get_position()
        width, height = dialog.get_size()
        top = min(self.insets()[1]+10, self.get_allocated_height()-height-12)
        dialog.move(x+max(0, self.get_allocated_width()-width-16), y+max(0, top))

    def history_closed(self, *_):
        self.history_window = self.history_state = None
        self.history_list = self.history_hint = self.history_entries = self.jump = None

    def history_key(self, widget, event):
        if event.keyval == Gdk.KEY_Escape:
            widget.destroy()
            return True
        return False

    def sync_history(self, keep_position=False):
        self.history_window.get_child().set_sensitive(not (self.busy or self.text_edit or self.canvas.drag))
        state = (id(self.doc), id(self.doc.frame), id(self.doc.saved), len(self.doc.past), len(self.doc.future))
        if state == self.history_state:
            return
        self.history_state = state
        listing = self.history_list
        previous = self.history_entries if keep_position else ()
        rows = listing.get_children()
        selected = listing.get_selected_row()
        selected_index = selected.get_index() if selected else 0
        scroll = listing.get_ancestor(Gtk.ScrolledWindow).get_vadjustment()
        position = scroll.get_value()
        current = len(self.doc.past)
        self.history_entries = list(self.doc.timeline())
        # A visibility edit normally only appends a step. Keep the existing
        # rows (and the focused eye) instead of scrolling to the new step.
        retained = 0
        for old, new in zip(previous, self.history_entries):
            if old != new:
                break
            retained += 1
        for old in rows[retained:]:
            old.destroy()
        for i, (label, targets) in enumerate(self.history_entries):
            visible = self.targets_visible(targets)
            icon = 'view-reveal-symbolic' if visible or not targets else 'view-conceal-symbolic'
            tip = ('Hide object' if visible else 'Show object') if targets else 'No object to show or hide'
            if i < retained:
                line = rows[i].get_child()
                line.badge.set_visible(i == current)
                line.eye.get_child().set_from_icon_name(icon, Gtk.IconSize.BUTTON)
                line.eye.set_tooltip_text(tip)
                line.eye.get_accessible().set_name(tip)
                continue
            line = Gtk.Box(spacing=10)
            number = Gtk.Label(label=str(i), width_chars=3, xalign=1)
            number.get_style_context().add_class('step-number')
            line.add(number)
            tool = next((name for name in TOOLS if name in label.split()), None)
            if tool:
                line.add(line_icon(tool))
            else:
                symbol = 'image-x-generic' if i == 0 or 'image' in label else 'view-list'
                line.add(Gtk.Image.new_from_icon_name(symbol+'-symbolic', Gtk.IconSize.BUTTON))
            line.pack_start(Gtk.Label(label=label, xalign=0), True, True, 0)
            line.badge = Gtk.Label(label='Current', no_show_all=True, visible=i == current)
            line.badge.get_style_context().add_class('current-step')
            line.add(line.badge)
            line.eye = button(line, Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON),
                              lambda t=targets: self.toggle_targets(t), tip, 'eye')
            line.eye.set_sensitive(bool(targets))
            listing.add(line)
        listing.show_all()
        if keep_position:
            # At the history limit the oldest steps can disappear, so even
            # the selected row may have been replaced.
            active = listing.get_row_at_index(min(selected_index, len(self.history_entries)-1))
            listing.select_row(active)
            self.history_selected(listing, active)
            scroll.set_value(position)
            return
        active = listing.get_row_at_index(current)
        listing.select_row(active)
        active.grab_focus()
        self.history_selected(listing, active)

    def history_selected(self, listing, row):
        if row is not None:
            index = row.get_index()
            self.jump.set_sensitive(index != len(self.doc.past))
            self.history_hint.set_text('Click a step to select its object.' if self.history_entries[index][1]
                                       else 'No editable object at this step.')

    def history_activate(self, listing, row):
        targets = self.history_entries[row.get_index()][1]
        if targets:
            self.select_history_targets(targets)
            self.present()

    def jump_history(self):
        old_size = self.doc.frame.size
        self.doc.jump(self.history_list.get_selected_row().get_index())
        self.canvas.reset()
        if old_size != self.doc.frame.size:
            self.canvas.fit(False)
        else:
            self.refresh()

    def select_history_targets(self, targets):
        if len(targets) == 1:
            self.select_member(*targets[0])
        else:
            self.select_objects(i for i, _ in targets)

    def crop(self):
        c = self.canvas
        if c.tool == 'Crop' and c.region:
            self.commit(c.frame.crop(c.region))
            self.choose('Select')

    def rotate_selection(self):
        c = self.canvas
        if not c.can_rotate:
            return
        angle = spin(90, -360, 360)
        if self.ask('Rotate selection', [('Clockwise (°)', angle)], 'Rotate'):
            degrees = angle.get_value_as_int()
            if degrees % 360:
                c.source = c.frame
                c.preview_rotation(degrees)
                c.commit_preview()
        c.grab_focus()

    def delete(self):
        c = self.canvas
        if c.child is not None:
            self.commit(c.modify_selection(c.frame, lambda _: None))
        elif c.selected:
            indices = c.indices
            self.commit(replace(c.frame, marks=tuple(m for i, m in enumerate(c.frame.marks) if i not in indices)))
        elif c.region and c.tool == 'Area':
            self.commit(c.frame.lift(c.region, delete=True))

    def select_objects(self, indices):
        c = self.canvas
        c.reset()
        c.tool = 'Select'
        c.select_indices(indices)
        c.grab_focus()
        self.refresh()

    def select_member(self, index, child=None):
        self.select_objects([index])
        self.canvas.inside_group = self.doc.frame.marks[index].group
        self.canvas.child = child
        self.refresh()

    def group_selection(self, ungroup=False):
        c = self.canvas
        if not c.selected or c.child is not None:
            return
        indices = c.indices
        if ungroup:
            indices = set().union(*(c.frame.members(i) for i in indices))
        elif len(indices) < 2:
            return
        group = None if ungroup else object()
        self.doc.commit(c.frame.modify(indices, lambda m: replace(m, group=group)))
        self.select_objects(indices)

    def attach(self, parent):
        frame, index = self.doc.frame.attach(self.canvas.index, parent)
        self.commit(frame)
        self.select_member(index, len(frame.marks[index].effects)-1)

    def detach(self):
        c = self.canvas
        if c.child is None:
            return
        effect, index = c.selected, c.index+1
        frame = c.modify_selection(c.frame, lambda _: None)
        self.commit(replace(frame, marks=frame.marks[:index]+(effect,)+frame.marks[index:]))
        self.select_objects([index])

    def rasterize(self):
        c = self.canvas
        if not c.selected or c.child is not None:
            return
        try:
            frame, index = c.frame.rasterize(c.indices)
        except ValueError as exc:
            self.error(exc)
            return
        self.commit(frame)
        self.select_objects([index])

    def toggle_visible(self, index, child=None):
        self.toggle_targets(((index, child),))

    def targets_visible(self, targets):
        for index, child in targets:
            mark = self.doc.frame.marks[index]
            if not (mark if child is None else mark.effects[child]).visible:
                return False
        return bool(targets)

    def toggle_targets(self, targets):
        visible = not self.targets_visible(targets)
        frame = self.doc.frame
        marks = list(frame.marks)
        for index, child in targets:
            mark = marks[index]
            if child is None:
                marks[index] = replace(mark, visible=visible)
            else:
                effects = list(mark.effects)
                effects[child] = replace(effects[child], visible=visible)
                marks[index] = replace(mark, effects=tuple(effects))
        self.doc.commit(replace(frame, marks=tuple(marks)))
        if self.history_window:
            self.sync_history(keep_position=True)
        self.refresh()

    def duplicate(self):
        c = self.canvas
        if not c.selected:
            return
        marks = c.frame.marks
        if c.child is not None:
            self.commit(c.frame.add_drawing(c.selected.clone().moved(12, 12), c.index))
            return
        additions = copies((marks[i] for i in sorted(c.indices)), 12, 12)
        self.commit(replace(c.frame, marks=marks+additions))
        self.select_objects(range(len(marks), len(marks)+len(additions)))

    def arrange(self, direction):
        c = self.canvas
        if c.child is not None:
            parent = c.frame.marks[c.index]
            effects = list(parent.effects)
            i, j = c.child, c.child+direction
            if 0 <= j < len(effects):
                effects[i], effects[j] = effects[j], effects[i]
                self.doc.commit(c.frame.edit(c.index, replace(parent, effects=tuple(effects))))
                self.select_member(c.index, j)
            return
        indices = c.indices
        marks = list(c.frame.marks)
        for i in sorted(indices, reverse=direction > 0):
            j = i + direction
            if 0 <= j < len(marks) and j not in indices:
                marks[i], marks[j] = marks[j], marks[i]
                indices.remove(i)
                indices.add(j)
        self.doc.commit(replace(c.frame, marks=tuple(marks)))
        self.select_objects(indices)

    def object_menu(self, event=None):
        c = self.canvas
        menu = Gtk.Menu()
        def item(label, action, shortcut=None, enabled=True):
            entry = Gtk.MenuItem(label=label, sensitive=enabled)
            if shortcut:
                entry.get_child().set_accel(*Gtk.accelerator_parse(shortcut))
            entry.connect('activate', lambda _: action())
            menu.append(entry)
        if c.selected:
            item('Copy', self.copy, '<Control>c')
            item('Cut', lambda: self.copy(True), '<Control>x')
            item('Duplicate     Ctrl+D', self.duplicate)
            if c.child is not None:
                item('Detach from image', self.detach)
            else:
                if not c.extra and c.selected.tool in ATTACHABLE:
                    images = [i for i, m in enumerate(c.frame.marks) if m.tool == 'Pixels' and m.visible]
                    if len(images) == 1:
                        item('Attach to image', lambda: self.attach(images[0]))
                    elif images:
                        attach = Gtk.MenuItem(label='Attach to image')
                        choices = Gtk.Menu()
                        for i in reversed(images):
                            entry = Gtk.MenuItem(label=f'{i+1}  Image')
                            entry.connect('activate', lambda _, index=i: self.attach(index))
                            choices.append(entry)
                        attach.set_submenu(choices)
                        menu.append(attach)
                if c.extra:
                    item('Group', self.group_selection, '<Control>g')
                if any(c.frame.marks[i].group for i in c.indices):
                    item('Ungroup', lambda: self.group_selection(True), '<Control><Shift>g')
                item('Rasterize selection', self.rasterize)
            item('Bring forward', lambda: self.arrange(1), 'Page_Up')
            item('Send backward', lambda: self.arrange(-1), 'Page_Down')
            item('Delete', self.delete, 'Delete')
            menu.append(Gtk.SeparatorMenuItem())
        item('Select all objects', self.select_all, '<Control>a', enabled=bool(c.frame.marks))
        item('History…', self.show_history, '<Control>h')
        visibility = Gtk.Menu()
        if c.frame.marks:
            submenu = Gtk.MenuItem(label='Show / hide objects')
            submenu.set_submenu(visibility)
            menu.append(submenu)
            menu.append(Gtk.SeparatorMenuItem())
        def object_row(label, index, child=None):
            mark = c.frame.marks[index]
            if child is not None:
                mark = mark.effects[child]
            toggle = Gtk.CheckMenuItem(label=label, active=mark.visible)
            toggle.connect('toggled', lambda *_: self.toggle_visible(index, child))
            visibility.append(toggle)
            selected = index in c.indices and child == c.child
            suffix = '  ✓' if selected else ''
            if not mark.visible:
                suffix += '  (hidden)'
            item(label + suffix, lambda: self.select_member(index, child))

        groups = set()
        for i in reversed(range(len(c.frame.marks))):
            mark = c.frame.marks[i]
            if mark.group and mark.group not in groups:
                groups.add(mark.group)
                item(f'Group {len(groups)}', lambda index=i: self.select_objects(c.frame.members(index)))
            name = mark.brush if mark.tool == 'Pen' else mark.tool
            if mark.text:
                name += ' · ' + mark.text[:28].replace('\n', ' ')
            object_row(f'{i+1}  {name}', i)
            for j in reversed(range(len(mark.effects))):
                child = mark.effects[j]
                object_row('↳ ' + (child.brush if child.tool == 'Pen' else child.tool), i, j)
        menu.show_all()
        if event:
            menu.popup_at_pointer(event)
        else:
            menu.popup_at_widget(self.objects, Gdk.Gravity.NORTH_EAST, Gdk.Gravity.NORTH_WEST, None)

    def select_all(self):
        self.select_objects(i for i, m in enumerate(self.doc.frame.marks) if m.tool not in GLOBAL and m.visible)

    def clear_objects(self, *_):
        self.copied = ()
        self.copied_image = None
        return False

    def provide_image(self, widget, data, info, time):
        if self.copied_image is not None:
            data.set_pixbuf(self.copied_image)

    def copy(self, cut=False):
        c = self.canvas
        if c.selected:
            marks = (c.selected,) if c.child is not None else tuple(c.frame.marks[i] for i in sorted(c.indices))
            image = pixbuf(c.frame.object_image(marks))
            if not Gtk.selection_owner_set(self.object_owner, Gdk.SELECTION_CLIPBOARD, Gdk.CURRENT_TIME):
                self.error('Could not copy the selection to the clipboard.')
                return
            self.copied, self.copied_image = marks, image
            self.paste_offset = 0 if cut else 12
            if cut:
                self.delete()
            return
        self.clear_objects()
        image = c.frame.render()
        if c.region:
            image = image.crop(c.region)
        self.clipboard.set_image(pixbuf(image))
        if cut and c.tool == 'Area' and c.region:
            self.delete()

    def paste(self):
        if self.copied and Gdk.selection_owner_get(Gdk.SELECTION_CLIPBOARD) == self.object_owner.get_window():
            frame = self.doc.frame
            offset = self.paste_offset
            dx = dy = offset
            boxes = [m.box for m in self.copied if m.tool not in GLOBAL]
            if boxes:
                # Keep the group reachable after repeated pastes or a document change.
                x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
                r, b = max(b[2] for b in boxes), max(b[3] for b in boxes)
                if x+dx >= frame.size[0] or y+dy >= frame.size[1] or r+dx < 0 or b+dy < 0:
                    dx = round((frame.size[0]-x-r)/2)
                    dy = round((frame.size[1]-y-b)/2)
            additions = copies(self.copied, dx, dy)
            self.commit(replace(frame, marks=frame.marks+additions))
            self.select_objects(range(len(frame.marks), len(frame.marks)+len(additions)))
            self.paste_offset += 12
            return
        buf = self.clipboard.wait_for_image()
        if not buf:
            self.error('The clipboard does not contain an image.')
            return
        try:
            image = pixels(buf)
        except ValueError as exc:
            self.error(exc)
            return
        if self.initial_blank:
            self.replace_image(Image.new('RGBA', image.size))
        frame = self.doc.frame
        x, y = (max(0, (a-b)//2) for a, b in zip(frame.size, image.size))
        piece = Mark('Pixels', ((x, y), (x+image.width, y+image.height)), bitmap=Bitmap(image))
        self.commit(frame.edit(None, piece))
        self.choose('Select')
        self.canvas.index = len(frame.marks)
        self.refresh()

    def show_help(self):
        if self.help_window is None:
            self.help_window = ShortcutWindow(self, TOOLS)
            self.help_window.connect('destroy', lambda _: setattr(self, 'help_window', None))
            self.help_window.show_all()
        self.help_window.present()
        self.help_window.search.grab_focus()

    def key(self, widget, event):
        if self.busy:
            return True
        key = (Gdk.keyval_name(event.keyval) or '').lower()
        if key == HELP_KEY.lower():
            self.show_help()
            return True
        if self.text_edit:
            if key == 'escape':
                self.finish_text(False)
                return True
            if key == 'tab':
                self.toggle_controls()
                return True
            if not event.state & Gdk.ModifierType.CONTROL_MASK:
                return False
            if key in ('return', 'kp_enter'):
                self.finish_text()
                return True
            if key not in ('s', 'o', 'n', 'w', 'q'):
                return False
            self.finish_text()
        if isinstance(self.get_focus(), Gtk.Entry) and key not in ('escape', 'return'):
            return False
        c = self.canvas
        if key == 'tab' and not event.state & Gdk.ModifierType.CONTROL_MASK:
            self.toggle_controls()
            return True
        if key == 'escape':
            if c.drag == 'rotate':
                c.cancel_rotation()
            elif c.child is not None or c.inside_group is not None:
                self.select_objects(c.frame.members(c.index))
            elif c.ready:
                c.region = c.original if c.drag == 'move' else c.region
                c.index = c.preview = c.drag = c.source = None
                c.ready = False
                self.refresh()
            else:
                self.choose(c.tool if c.region or c.drag or c.index is not None else 'Select')
            return True
        if c.drag:
            if c.drag == 'rotate' and key in ('shift_l', 'shift_r'):
                c.snap_rotation(True)
            return True
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            action = {
                'Undo': self.history, 'Redo': lambda: self.history(True), 'History': self.show_history,
                'Duplicate': self.duplicate, 'Select all': self.select_all,
                'Group': lambda: self.group_selection(False), 'Ungroup': lambda: self.group_selection(True),
                'New image': self.new, 'Open image': self.open, 'Recent files': self.show_recent,
                'Save': self.save, 'Save as': self.save_as, 'Save selection': self.save_selection,
                'Copy': self.copy, 'Paste': self.paste, 'Cut': lambda: self.copy(True),
                'Close window': self.close, 'Fit to window': c.fit, 'Actual size': lambda: c.scale(1),
                'Zoom in': lambda: c.scale(c.zoom*1.2), 'Zoom out': lambda: c.scale(c.zoom/1.2),
            }.get(control_command(key, event.state))
            if action:
                action()
                return True
            return False
        arrows = {'left': (-1, 0), 'right': (1, 0), 'up': (0, -1), 'down': (0, 1)}
        if key in ('bracketleft', 'bracketright') and (self.brush_picker.get_visible() or self.diameter_row.get_visible()):
            size = self.diameter if self.diameter_row.get_visible() else self.size
            size.set_value(size.get_value() + (1 if key == 'bracketright' else -1))
        elif key in arrows and c.tool == 'Area' and c.region and not c.ready:
            edge = (1, 1) if event.state & Gdk.ModifierType.SHIFT_MASK else None
            c.adjust_area(c.region, *arrows[key], edge)
        elif key in arrows and c.selected and c.selected.tool not in GLOBAL:
            dx, dy = arrows[key]
            step = 10 if event.state & Gdk.ModifierType.SHIFT_MASK else 1
            self.doc.commit(c.modify_selection(c.frame, lambda m: m.moved(dx*step, dy*step)))
            self.refresh()
        elif key in ('page_up', 'page_down') and c.selected:
            self.arrange(1 if key == 'page_up' else -1)
        elif key == 'space' and c.has_focus():
            c.space = True
        elif key == 'delete':
            self.delete()
        elif key in ('return', 'kp_enter'):
            c.grab_focus()
            if c.tool == 'Area':
                c.arm_move()
            else:
                self.crop()
        else:
            for name, (shortcut, _) in TOOLS.items():
                if key == shortcut.lower():
                    self.choose(name)
                    return True
            return False
        return True

    def release_key(self, widget, event):
        if self.canvas.drag == 'rotate' and event.keyval in (Gdk.KEY_Shift_L, Gdk.KEY_Shift_R):
            self.canvas.snap_rotation(False)
        if event.keyval == Gdk.KEY_space:
            self.clear_space()

    def clear_space(self, *_):
        self.canvas.space = False
        self.canvas.panning = None

    def error(self, detail):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.ERROR,
                                   buttons=Gtk.ButtonsType.CLOSE, text=str(detail))
        dialog.run()
        dialog.destroy()

    def ask(self, title, fields, action='Apply', preview=None, beside=False):
        dialog = Gtk.Dialog(name='editor-dialog', title=title, transient_for=self,
                            modal=True, resizable=False, use_header_bar=0)
        dialog.set_titlebar(Gtk.HeaderBar(title=title, show_close_button=True))
        body = dialog.get_content_area()
        body.set_margin_start(18)
        body.set_margin_end(18)
        body.set_margin_bottom(16)
        body.set_spacing(18)
        content = row(body, spacing=18)
        if preview is not None:
            content.add(preview)
        grid = Gtk.Grid(column_spacing=14, row_spacing=10, valign=Gtk.Align.CENTER)
        content.add(grid)
        for i, (name, field) in enumerate(fields):
            if name:
                label = Gtk.Label(label=name, xalign=0)
                label.set_mnemonic_widget(field)
                grid.attach(label, 0, i, 1, 1)
                grid.attach(field, 1, i, 1, 1)
            else:
                grid.attach(field, 0, i, 2, 1)
            if isinstance(field, Gtk.Entry):
                field.set_activates_default(True)
        footer = row(body, spacing=8)
        footer.set_halign(Gtk.Align.END)
        button(footer, 'Cancel', lambda: dialog.response(Gtk.ResponseType.CANCEL), style='action')
        apply = button(footer, action, lambda: dialog.response(Gtk.ResponseType.OK), style='action')
        apply.get_style_context().add_class('primary')
        apply.set_can_default(True)
        apply.grab_default()
        fields[0][1].grab_focus()
        dialog.show_all()
        if beside:
            x, y = self.get_position()
            width = dialog.get_size().width
            dialog.move(x + max(0, self.get_allocated_width()-width-16), y+12)
        ok = dialog.run() == Gtk.ResponseType.OK
        dialog.destroy()
        return ok

    def position_text(self, overlay, child, rect):
        if not self.text_edit:
            return False
        x, y, r, b = self.text_edit[1].box
        ox, oy = self.canvas.origin
        zoom = self.canvas.zoom
        rect.x, rect.y = round(ox + x*zoom), round(oy + y*zoom)
        rect.width = max(1, round((r-x)*zoom))
        rect.height = max(1, round((b-y)*zoom))
        return True

    def outside_text(self, gesture, count, x, y):
        if not self.text_edit:
            return
        event = gesture.get_last_event(gesture.get_current_sequence())
        target = Gtk.get_event_widget(event) if event else None
        holder = self.text_edit[2]
        if target not in (holder, self.canvas) and not (target and target.is_ancestor(holder)):
            self.finish_text()

    def text(self, mark, index=None):
        view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
        view.get_accessible().set_name('Edit text on canvas')
        font = Pango.FontDescription(mark.font)
        family = font.get_family().replace('\\', '\\\\').replace('"', '\\"')
        size = max(1, mark.width*self.canvas.zoom)
        weight = min(900, max(100, round(int(font.get_weight())/100)*100))
        css = Gtk.CssProvider()
        css.load_from_data((f'textview, textview text {{ background: transparent; padding: 0; '
                            f'color: rgb{mark.color}; caret-color: rgb{mark.color}; '
                            f'font-family: "{family}"; font-size: {size}px; '
                            f'font-weight: {weight}; font-style: {font.get_style().value_nick}; '
                            f'font-stretch: {font.get_stretch().value_nick}; }}'
                            'textview text selection {background: alpha(#8470ed, .45);}').encode())
        view.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        view.get_buffer().set_text(mark.text)
        holder = Gtk.ScrolledWindow()
        holder.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.EXTERNAL)
        holder.add(view)
        self.text_edit = index, mark, holder, view
        self.workspace.add_overlay(holder)
        holder.show_all()
        view.grab_focus()
        self.refresh()

    def finish_text(self, commit=True):
        if not self.text_edit:
            return
        index, mark, holder, view = self.text_edit
        self.text_edit = None
        buf = view.get_buffer()
        text = buf.get_text(*buf.get_bounds(), False)
        holder.destroy()
        c = self.canvas
        child = c.child
        if commit and text.strip():
            updated = replace(mark, text=text)
            if index is None:
                index = c.attach_to
                frame = c.frame.add_drawing(updated, index)
                if index is None:
                    index = len(frame.marks)-1
                else:
                    child = len(frame.marks[index].effects)-1
            elif child is not None:
                frame = c.modify_selection(c.frame, lambda _: updated)
            else:
                frame = c.frame.edit(index, updated)
            self.commit(frame)
        elif commit and index is not None:
            frame = c.modify_selection(c.frame, lambda _: None) if child is not None else c.frame.edit(index, None)
            self.commit(frame)
            index = child = None
        c.index, c.child = index, child
        c.attach_to = None
        c.grab_focus()
        self.refresh()

    def dimensions(self, title, lock=False, background=False):
        w, h = self.doc.frame.size
        width, height = spin(w), spin(h)
        fields = [('Width (px)', width), ('Height (px)', height)]
        if lock:
            linked = Gtk.CheckButton(label='Lock aspect ratio', active=True)
            fields.append(('', linked))
            syncing = False
            def sync(source, target, ratio):
                nonlocal syncing
                if linked.get_active() and not syncing:
                    syncing = True
                    target.set_value(round(source.get_value()*ratio))
                    syncing = False
            width.connect('value-changed', sync, height, h/w)
            height.connect('value-changed', sync, width, w/h)
        transparent = Gtk.CheckButton(label='Transparent background')
        if background:
            fields.append(('', transparent))
        preview = size_preview(width, height, transparent)
        if self.ask(title, fields, 'Create' if background else 'Apply', preview):
            try:
                size = check_size((width.get_value_as_int(), height.get_value_as_int()))
                return size, transparent.get_active()
            except ValueError as exc:
                self.error(exc)

    def new(self):
        result = self.dimensions('New image', background=True)
        if result:
            size, clear = result
            background = (0, 0, 0, 0) if clear else 'white'
            self.after_confirm(lambda: self.replace_image(Image.new('RGBA', size, background)))

    def canvas_size(self):
        result = self.dimensions('Canvas size · centered')
        if result:
            w, h = result[0]
            old_w, old_h = self.doc.frame.size
            x, y = (old_w-w)//2, (old_h-h)//2
            self.commit(self.doc.frame.crop((x, y, x+w, y+h)))

    def transform(self, operation, **geometry):
        frame = self.doc.frame
        self.work(lambda: operation(frame.base.image),
                  lambda result: self.commit(frame.transform(result, **geometry)))

    def resize_image(self):
        result = self.dimensions('Resize image', lock=True)
        if result:
            self.transform(lambda image: image.resize(result[0], Image.Resampling.LANCZOS))

    def rotate(self, degrees=None):
        if degrees is None:
            angle = spin(0, -360, 360)
            if not self.ask('Rotate', [('Clockwise (°)', angle)]):
                return
            degrees = angle.get_value_as_int()
        if degrees % 360:
            self.transform(lambda image: image.rotate(-degrees, Image.Resampling.BICUBIC, expand=True),
                           degrees=degrees)

    def flip(self, horizontal):
        mode = Image.Transpose.FLIP_LEFT_RIGHT if horizontal else Image.Transpose.FLIP_TOP_BOTTOM
        self.transform(lambda image: image.transpose(mode), flip=horizontal)

    def add_adjustment(self, tool, levels=(1, 1)):
        frame = self.doc.frame
        self.commit(frame.edit(None, Mark(tool, ((0, 0), frame.size), levels=levels)))

    def gray(self):
        self.add_adjustment('Grayscale')

    def adjust(self, edit=False):
        def slider():
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 300, 1)
            scale.set_size_request(200, -1)
            scale.set_value_pos(Gtk.PositionType.RIGHT)
            scale.set_value(100)
            scale.add_mark(100, Gtk.PositionType.BOTTOM, None)
            return scale

        light, contrast = slider(), slider()
        levels = light.get_adjustment(), contrast.get_adjustment()
        if edit:
            index = self.canvas.index
            original = self.doc.frame.marks[index]
            for level, value in zip(levels, original.levels):
                level.set_value(value*100)
        preview = Gtk.CheckButton(label='Live preview', active=True)
        source = self.doc.frame.render()
        sample = source
        if max(source.size) > 1200:
            factor = 1200/max(source.size)
            size = tuple(max(1, round(n*factor)) for n in source.size)
            sample = source.resize(size, Image.Resampling.BILINEAR)

        def values():
            return tuple(level.get_value()/100 for level in levels)

        # Coalesce rapid slider changes and always start from the original.
        pending = None
        def update():
            nonlocal pending
            pending = None
            if edit and preview.get_active():
                mark = replace(original, levels=values())
                self.canvas.adjustment = Bitmap(self.doc.frame.edit(index, mark).render())
            elif preview.get_active() and values() != (1, 1):
                self.canvas.adjustment = Bitmap(adjusted(sample, *values()))
            else:
                self.canvas.adjustment = None
            self.canvas.queue_draw()

        def schedule(_):
            nonlocal pending
            if pending is None:
                pending = GLib.timeout_add(32, update)

        light.connect('value-changed', schedule)
        contrast.connect('value-changed', schedule)
        preview.connect('toggled', schedule)
        fields = [('Brightness (%)', light), ('Contrast (%)', contrast), ('', preview)]
        accepted = self.ask('Adjust image', fields, beside=True)
        if pending is not None:
            GLib.source_remove(pending)
        self.canvas.adjustment = None
        self.canvas.queue_draw()
        settings = values()
        if accepted and edit:
            self.style(levels=settings)
        elif accepted and settings != (1, 1):
            self.add_adjustment('Adjust', settings)

    def work(self, job, success):
        self.busy = True
        if self.history_window:
            self.sync_history()
        self.get_child().set_sensitive(False)
        self.status()
        def finish(result, error):
            if self.closed:
                return
            self.busy = False
            if self.history_window:
                self.sync_history()
            self.get_child().set_sensitive(True)
            self.canvas.grab_focus()
            self.status()
            if error is not None:
                self.error(error)
            else:
                success(result)
        def run():
            try:
                result = job()
                if isinstance(result, Image.Image):
                    check_size(result.size)
            except Exception as exc:
                GLib.idle_add(finish, None, exc)
            else:
                GLib.idle_add(finish, result, None)
        threading.Thread(target=run, daemon=True).start()

    def confirm(self, continuation):
        self.finish_text()
        if self.busy:
            return False
        if self.doc.frame is self.doc.saved:
            return True
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, text='Save changes before continuing?')
        dialog.add_buttons('Discard', Gtk.ResponseType.REJECT, 'Cancel', Gtk.ResponseType.CANCEL,
                           'Save', Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        response = dialog.run()
        dialog.destroy()
        if response == Gtk.ResponseType.ACCEPT:
            self.save(continuation)
        return response == Gtk.ResponseType.REJECT

    def after_confirm(self, action):
        if self.confirm(action):
            action()

    def replace_image(self, image, path=None):
        self.doc = Document(image)
        self.initial_blank = False
        self.quality = 92
        self.path = path
        self.choose('Select')
        self.canvas.fit(False)

    def drop(self, widget, context, x, y, data, info, time):
        uris = data.get_uris()
        if uris and not self.busy:
            path = Gio.File.new_for_uri(uris[0]).get_path()
            if path:
                self.open(Path(path))

    def show_recent(self):
        self.recent_popup = RecentFiles(self)
        self.recent_popup.popup()

    def open_press(self, widget, event):
        if event.button == 3:
            self.show_recent()
            return True
        return False

    def open(self, path=None):
        if path is None:
            dlg = Gtk.FileChooserDialog(title='Open image', transient_for=self, action=Gtk.FileChooserAction.OPEN)
            dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Open', Gtk.ResponseType.OK)
            dlg.set_current_folder(str(self.settings.folder(self.path)))
            FilePreview(dlg, min(240, max(140, self.get_allocated_width()//5)))
            dlg.connect('map-event', self.fit_chooser)
            if dlg.run() == Gtk.ResponseType.OK:
                path = Path(dlg.get_filename())
            dlg.destroy()
        if path:
            def loaded(image):
                self.replace_image(image, path)
                self.settings.remember(path)
            self.after_confirm(lambda: self.work(lambda: load(path), loaded))

    def fit_chooser(self, dialog, event):
        # GTK's remembered chooser size can exceed the current Xorg work area.
        area = self.get_display().get_monitor_at_window(self.get_window()).get_workarea()
        width, height = dialog.get_size()
        w, h = min(width, area.width-24), min(height, area.height-64)
        if (w, h) != (width, height):
            dialog.resize(w, h)
            dialog.move(area.x+(area.width-w)//2, area.y+(area.height-h)//2)

    def save_target(self, title, filename):
        dlg = Gtk.FileChooserDialog(title=title, transient_for=self, action=Gtk.FileChooserAction.SAVE)
        dlg.connect('map-event', self.fit_chooser)
        dlg.add_buttons('Cancel', Gtk.ResponseType.CANCEL, 'Save', Gtk.ResponseType.OK)
        dlg.set_do_overwrite_confirmation(True)
        dlg.set_current_folder(str(self.settings.folder(self.path)))
        dlg.set_current_name(filename)
        extra = Gtk.Box(spacing=8)
        extra.add(Gtk.Label(label='JPEG / WebP quality'))
        quality = spin(self.quality, 1, 100)
        extra.add(quality)
        extra.show_all()
        dlg.set_extra_widget(extra)
        path = Path(dlg.get_filename()) if dlg.run() == Gtk.ResponseType.OK else None
        value = quality.get_value_as_int()
        dlg.destroy()
        return path, value

    def save_selection(self):
        box = self.canvas.region
        if not box or self.canvas.tool not in ('Area', 'Crop'):
            return
        filename = f'{self.path.stem}-selection.png' if self.path else 'Selection.png'
        path, quality = self.save_target('Save selection', filename)
        if not path:
            return
        if self.path and path.resolve() == self.path.resolve():
            self.error('Choose a different file to avoid replacing the open image.')
            return
        image = self.doc.frame.render().crop(box)
        self.work(lambda: save(image, path, quality), lambda _: self.settings.remember(path, selection=True))

    def save_as(self, continuation=None):
        path, value = self.save_target('Save image', self.path.name if self.path else 'Untitled.png')
        if path:
            self.write(path, continuation, value)

    def save(self, continuation=None):
        if not self.path:
            self.save_as(continuation)
        else:
            self.write(self.path, continuation, self.quality)

    def write(self, path, continuation, quality=92):
        frame = self.doc.frame
        image = frame.render()
        def saved(_):
            self.doc.saved = frame
            self.path = path
            self.quality = quality
            self.settings.remember(path)
            self.refresh()
            if continuation:
                continuation()
        self.work(lambda: save(image, path, quality), saved)


def main():
    editor = Editor()
    if len(sys.argv) > 1:
        editor.open(Path(sys.argv[1]))
    Gtk.main()
