"""Shared command bindings and the searchable keyboard and mouse reference."""
from gi.repository import Gdk, Gtk


# Alternatives are separate chords. Within a chord, spaces separate keycaps.
COMMANDS = {
    'File': {
        'New image': ('Ctrl N',),
        'Open image': ('Ctrl O',),
        'Recent files': ('Ctrl Shift O',),
        'Save': ('Ctrl S',),
        'Save as': ('Ctrl Shift S',),
        'Save selection': ('Ctrl Alt S',),
        'Close window': ('Ctrl W', 'Ctrl Q'),
    },
    'Editing': {
        'Undo': ('Ctrl Z',),
        'Redo': ('Ctrl Shift Z', 'Ctrl Y'),
        'History': ('Ctrl H',),
        'Cut': ('Ctrl X',),
        'Copy': ('Ctrl C',),
        'Paste': ('Ctrl V',),
    },
    'Selection and objects': {
        'Select all': ('Ctrl A',),
        'Duplicate': ('Ctrl D',),
        'Group': ('Ctrl G',),
        'Ungroup': ('Ctrl Shift G',),
    },
    'Navigation': {
        'Zoom in': ('Ctrl +',),
        'Zoom out': ('Ctrl -',),
        'Actual size': ('Ctrl 1',),
        'Fit to window': ('Ctrl 0',),
    },
}
KEYS = {label: keys for group in COMMANDS.values() for label, keys in group.items()}
BY_CHORD = {chord: label for label, keys in KEYS.items() for chord in keys}
HELP_KEY = 'F1'


def tip(label):
    return f"{label} ({KEYS[label][0].replace(' ', '+')})"


def control_command(key, state):
    # On many keyboards '+' is already produced by Shift and '='.
    if key == 'plus':
        return BY_CHORD['Ctrl +']
    prefix = 'Ctrl '
    if state & Gdk.ModifierType.SHIFT_MASK:
        prefix += 'Shift '
    if state & Gdk.ModifierType.MOD1_MASK:
        prefix += 'Alt '
    return BY_CHORD.get(prefix + ('-' if key == 'minus' else key.upper()))


def sections(tools):
    yield 'File', COMMANDS['File']
    yield 'Editing', {
        **COMMANDS['Editing'],
        'Apply text': ('Ctrl Enter',),
        'New line in text': ('Enter',),
        'Apply crop': ('Enter',),
    }
    yield 'Drawing tools', {name: (key,) for name, (key, _) in tools.items()}
    yield 'Selection and objects', {
        **COMMANDS['Selection and objects'],
        'Delete selection': ('Delete',),
        'Bring forward': ('Page Up',),
        'Send backward': ('Page Down',),
        'Nudge object or Area outline 1 px': ('Arrows',),
        'Nudge object 10 px': ('Shift Arrows',),
        'Resize Area from right or bottom': ('Shift Arrows',),
        'Start moving Area pixels': ('Enter', 'Double-click'),
    }
    yield 'Drawing modifiers', {
        'Decrease brush size': ('[',),
        'Increase brush size': (']',),
        'Snap lines, arrows and strokes to 45°': ('Shift Drag',),
        'Draw a square or circle': ('Shift Drag',),
        'Move along one axis': ('Shift Drag',),
        'Keep proportions while resizing': ('Shift Drag',),
        'Snap rotation to 15°': ('Shift Rotate',),
    }
    yield 'Navigation', {
        **COMMANDS['Navigation'],
        'Zoom at pointer with mouse wheel': ('Scroll',),
        'Pan canvas': ('Space Drag', 'Middle-drag'),
    }
    yield 'Interface', {
        'Keyboard shortcuts': (HELP_KEY,),
        'Hide or show controls': ('Tab',),
        'Cancel, exit group or return to parent': ('Escape',),
    }
    yield 'Mouse interactions', {
        'Recent files on Open button': ('Right-click',),
        'Objects menu on canvas': ('Right-click',),
        'Add or remove from selection': ('Shift Click',),
        'Edit text, attachment or group member': ('Double-click',),
    }


class ShortcutWindow(Gtk.Window):
    def __init__(self, editor, tools):
        super().__init__(title='Keyboard shortcuts', name='editor-dialog', transient_for=editor,
                         destroy_with_parent=True, window_position=Gtk.WindowPosition.CENTER_ON_PARENT)
        self.set_titlebar(Gtk.HeaderBar(title=self.get_title(), show_close_button=True))
        area = editor.get_display().get_monitor_at_window(editor.get_window()).get_workarea()
        self.set_default_size(min(480, area.width-48), min(600, area.height-120))
        self.connect('key-press-event', self.key)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12, margin_top=2)
        self.add(body)
        self.search = Gtk.SearchEntry(placeholder_text='Search actions or keys…')
        body.add(self.search)
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        body.add(self.scroll)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5, margin_end=12, margin_start=6)
        self.scroll.add(content)
        self.groups = []
        for title, entries in sections(tools):
            heading = Gtk.Label(xalign=0, margin_top=10, margin_bottom=3)
            heading.set_markup(f'<b>{title}</b>')
            content.add(heading)
            rows = []
            for label, chords in entries.items():
                row = Gtk.Box(spacing=4)
                row.add(Gtk.Label(label=label, xalign=0, hexpand=True, wrap=True))
                for i, chord in enumerate(chords):
                    if i:
                        row.add(Gtk.Label(label=' / '))
                    for key in ([chord] if chord.startswith('Page ') else chord.split()):
                        cap = Gtk.Label(label=key)
                        cap.get_style_context().add_class('keycap')
                        row.add(cap)
                content.add(row)
                rows.append((row, label.casefold(), tuple(c.lower() for c in chords)))
            self.groups.append((heading, rows))
        self.empty = Gtk.Label(label='No matching shortcuts', margin=20, no_show_all=True)
        content.add(self.empty)
        self.search.connect('changed', self.filter_rows)
        self.search.grab_focus()

    def filter_rows(self, entry):
        query = entry.get_text().strip().casefold()
        # Accept both the printed keycaps and conventional Ctrl+Shift+S notation.
        keys = ' '.join(query.replace('+', ' ').split())
        if query.endswith('+'):
            keys = (keys + ' +').strip()
        found = False
        for heading, rows in self.groups:
            visible = False
            for row, label, chords in rows:
                match = (query in label or query in heading.get_text().casefold() or
                         any(f' {keys} ' in f' {chord} ' for chord in chords))
                row.set_visible(match)
                visible |= match
            heading.set_visible(visible)
            found |= visible
        self.empty.set_visible(not found)
        self.scroll.get_vadjustment().set_value(0)

    def key(self, widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        return False
