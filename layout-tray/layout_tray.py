#!/usr/bin/python3
"""XKB keyboard layout indicator for the Fluxbox system tray."""

import ctypes as C
import os
import signal
import sys
import warnings

import gi

# PyGObject may initialize GTK at import time. This app needs neither Wayland nor GL.
os.environ['GDK_BACKEND'] = 'x11'
os.environ.setdefault('GDK_GL', 'disable')
gi.require_versions({'GdkPixbuf': '2.0', 'Gtk': '3.0'})
from gi.repository import GdkPixbuf, GLib, Gtk


FLAGS = {
    'ru': b'''<svg xmlns="http://www.w3.org/2000/svg" width="24" height="16" viewBox="0 0 3 2">
  <path fill="#fff" d="M0 0h3v2H0z"/>
  <path fill="#0039a6" d="M0 .667h3V2H0z"/>
  <path fill="#d52b1e" d="M0 1.333h3V2H0z"/>
</svg>''',
    'us': b'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="24" height="16" viewBox="0 0 190 100" preserveAspectRatio="none">
  <path fill="#fff" d="M0 0h190v100H0z"/>
  <path stroke="#b31942" stroke-width="7.6923" d="M0 3.846h190m-190 15.385h190m-190 15.385h190m-190 15.384h190m-190 15.385h190m-190 15.384h190m-190 15.385h190"/>
  <path fill="#0a3161" d="M0 0h76v53.846H0z"/>
  <defs>
    <path id="star" fill="#fff" d="M0-2.85 .67-.92 2.71-.88 1.08.35 1.67 2.31 0 1.14-1.67 2.31-1.08.35-2.71-.88-.67-.92z"/>
    <g id="five">
      <use xlink:href="#star" x="12.67"/><use xlink:href="#star" x="25.33"/>
      <use xlink:href="#star" x="38"/><use xlink:href="#star" x="50.67"/>
      <use xlink:href="#star" x="63.33"/>
    </g>
    <g id="six">
      <use xlink:href="#star" x="6.33"/><use xlink:href="#five" x="6.33"/>
    </g>
  </defs>
  <use xlink:href="#six" y="5.385"/><use xlink:href="#five" y="10.769"/>
  <use xlink:href="#six" y="16.154"/><use xlink:href="#five" y="21.538"/>
  <use xlink:href="#six" y="26.923"/><use xlink:href="#five" y="32.308"/>
  <use xlink:href="#six" y="37.692"/><use xlink:href="#five" y="43.077"/>
  <use xlink:href="#six" y="48.462"/>
</svg>''',
}
LABELS = {'us': 'EN — English (US)', 'ru': 'RU — Russian'}
BROKEN_CONNECTION = GLib.IO_HUP | GLib.IO_ERR | GLib.IO_NVAL
warnings.filterwarnings('ignore', message=r'Gtk\.StatusIcon\..* is deprecated',
                        category=DeprecationWarning, module=__name__)


Display = C.c_void_p
XID = C.c_ulong
Bool = C.c_int
Int = C.c_int
UInt = C.c_uint
ULong = C.c_ulong
UByte = C.c_ubyte
Pointer = C.POINTER

XKB_CORE_KEYBOARD = 0x0100
XKB_STATE_NOTIFY = 2
XKB_GROUP_STATE_MASK = 1 << 4
XKB_LATCH_LOCK_STATE = 5
DESTROY_NOTIFY = 17
PROPERTY_NOTIFY = 28
STRUCTURE_NOTIFY_MASK = 1 << 17
PROPERTY_CHANGE_MASK = 1 << 22
XA_STRING = 31
XA_WINDOW = 33
BAD_WINDOW = 3

EVENT_HEADER = [
    ('type', Int), ('serial', ULong), ('send_event', Bool), ('display', Display),
]


class PropertyEvent(C.Structure):
    _fields_ = EVENT_HEADER + [('window', XID), ('atom', XID), ('time', ULong), ('state', Int)]


class DestroyEvent(C.Structure):
    _fields_ = EVENT_HEADER + [('event', XID), ('window', XID)]


class XkbEvent(C.Structure):
    _fields_ = EVENT_HEADER + [
        ('time', ULong), ('xkb_type', Int), ('device', Int), ('changed', UInt),
        ('group', Int), ('base_group', Int), ('latched_group', Int), ('locked_group', Int),
        ('mods', UInt), ('base_mods', UInt), ('latched_mods', UInt), ('locked_mods', UInt),
        ('compat_state', Int), ('grab_mods', UByte), ('compat_grab_mods', UByte),
        ('lookup_mods', UByte), ('compat_lookup_mods', UByte), ('ptr_buttons', Int),
        ('keycode', UByte), ('event_type', UByte), ('req_major', UByte), ('req_minor', UByte),
    ]


class Event(C.Union):
    _fields_ = [
        ('pad', C.c_long * 24), ('type', Int), ('prop', PropertyEvent),
        ('destroy', DestroyEvent), ('xkb', XkbEvent),
    ]


class XkbState(C.Structure):
    _fields_ = [
        ('group', UByte), ('locked_group', UByte), ('base_group', C.c_ushort),
        ('latched_group', C.c_ushort), ('mods', UByte), ('base_mods', UByte),
        ('latched_mods', UByte), ('locked_mods', UByte), ('compat_state', UByte),
        ('grab_mods', UByte), ('compat_grab_mods', UByte), ('lookup_mods', UByte),
        ('compat_lookup_mods', UByte), ('ptr_buttons', C.c_ushort),
    ]


class ErrorEvent(C.Structure):
    _fields_ = [
        ('type', Int), ('display', Display), ('resourceid', XID), ('serial', ULong),
        ('error_code', UByte), ('request_code', UByte), ('minor_code', UByte),
    ]


ErrorHandler = C.CFUNCTYPE(Int, Display, Pointer(ErrorEvent))


def load_xlib():
    lib = C.CDLL('libX11.so.6')
    signatures = {
        'XOpenDisplay': (Display, C.c_char_p),
        'XCloseDisplay': (Int, Display),
        'XDefaultRootWindow': (XID, Display),
        'XConnectionNumber': (Int, Display),
        'XInternAtom': (XID, Display, C.c_char_p, Bool),
        'XSelectInput': (Int, Display, XID, C.c_long),
        'XGetWindowProperty': (Int, Display, XID, XID, C.c_long, C.c_long, Bool, XID,
                               Pointer(XID), Pointer(Int), Pointer(ULong), Pointer(ULong),
                               Pointer(Display)),
        'XFree': (Int, Display),
        'XPending': (Int, Display),
        'XNextEvent': (Int, Display, Pointer(Event)),
        'XNextRequest': (ULong, Display),
        'XFlush': (Int, Display),
        'XSetErrorHandler': (ErrorHandler, ErrorHandler),
        'XkbQueryExtension': (Bool, Display, Pointer(Int), Pointer(Int), Pointer(Int),
                             Pointer(Int), Pointer(Int)),
        'XkbSelectEventDetails': (Bool, Display, UInt, UInt, ULong, ULong),
        'XkbGetState': (Int, Display, UInt, Pointer(XkbState)),
        'XkbLockGroup': (Bool, Display, UInt, UInt),
    }
    for name, (result, *args) in signatures.items():
        function = getattr(lib, name)
        function.restype = result
        function.argtypes = args
    return lib


class X11:
    def __init__(self):
        self.lib = load_xlib()
        self.display = self.lib.XOpenDisplay(None)
        if not self.display:
            raise RuntimeError('Cannot open the Xorg display. Start Layout Tray in Fluxbox.')
        self.watched = set()
        self.gone = set()
        self.locks = {}
        self.error_handler = ErrorHandler(self._on_error)
        self.previous_handler = self.lib.XSetErrorHandler(self.error_handler)
        try:
            self._subscribe()
        except Exception:
            self.close()
            raise

    def _subscribe(self):
        opcode, event, error, major, minor = Int(), Int(), Int(), Int(1), Int(0)
        if not self.lib.XkbQueryExtension(self.display, *map(C.byref, (opcode, event, error, major, minor))):
            raise RuntimeError('The Xorg display does not support XKB.')
        self.xkb_event = event.value
        self.xkb_opcode = opcode.value
        if not self.lib.XkbSelectEventDetails(self.display, XKB_CORE_KEYBOARD,
                                             XKB_STATE_NOTIFY, XKB_GROUP_STATE_MASK,
                                             XKB_GROUP_STATE_MASK):
            raise RuntimeError('Could not subscribe to XKB layout changes.')
        self.fd = self.lib.XConnectionNumber(self.display)
        self.root = self.lib.XDefaultRootWindow(self.display)
        self.active_atom = self.lib.XInternAtom(self.display, b'_NET_ACTIVE_WINDOW', 0)
        self.rules_atom = self.lib.XInternAtom(self.display, b'_XKB_RULES_NAMES', 0)
        self.lib.XSelectInput(self.display, self.root, PROPERTY_CHANGE_MASK)

    def _on_error(self, display, error):
        # A window can disappear between reading _NET_ACTIVE_WINDOW and subscribing.
        if display == self.display and error.contents.error_code == BAD_WINDOW:
            self.gone.add(error.contents.resourceid)
            return 0
        return self.previous_handler(display, error)

    def close(self):
        self.lib.XCloseDisplay(self.display)
        self.lib.XSetErrorHandler(self.previous_handler)

    def _property(self, atom, expected_type, length, expected_format):
        kind, fmt, count, remaining, data = XID(), Int(), ULong(), ULong(), Display()
        result = self.lib.XGetWindowProperty(
            self.display, self.root, atom, 0, length, 0, expected_type,
            *map(C.byref, (kind, fmt, count, remaining, data)),
        )
        try:
            if result or kind.value != expected_type or fmt.value != expected_format or not data:
                return None
            if expected_format == 32:
                # Xlib exposes format-32 items as native longs, even on 64-bit clients.
                return C.cast(data, Pointer(ULong))[0] if count.value else None
            return C.string_at(data, count.value)
        finally:
            if data:
                self.lib.XFree(data)

    def layouts(self):
        fields = (self._property(self.rules_atom, XA_STRING, 1024, 8) or b'').split(b'\0')
        if len(fields) < 4 or not fields[2]:
            return ()
        return tuple(fields[2].decode('ascii', errors='replace').split(','))

    def active_window(self):
        window = self._property(self.active_atom, XA_WINDOW, 1, 32) or 0
        if window == self.root or window in self.gone:
            return 0
        if window and window not in self.watched:
            self.lib.XSelectInput(self.display, window, STRUCTURE_NOTIFY_MASK)
            self.watched.add(window)
        return window

    def group(self):
        state = XkbState()
        if self.lib.XkbGetState(self.display, XKB_CORE_KEYBOARD, C.byref(state)):
            raise RuntimeError('Could not read the active XKB layout.')
        return state.group

    def lock_group(self, group):
        serial = self.lib.XNextRequest(self.display)
        if not self.lib.XkbLockGroup(self.display, XKB_CORE_KEYBOARD, group):
            raise RuntimeError('Could not switch the XKB layout.')
        self.locks[serial] = group
        self.lib.XFlush(self.display)

    def events(self):
        event = Event()
        # XPending checks both the Xlib buffer and the socket, and flushes requests.
        while self.lib.XPending(self.display) or self.gone:
            if self.gone:
                window = self.gone.pop()
                self.watched.discard(window)
                yield 'destroy', window
                continue
            self.lib.XNextEvent(self.display, C.byref(event))
            header = event.prop
            if self.locks:
                self.locks = {serial: group for serial, group in self.locks.items()
                              if serial >= header.serial}
            if header.send_event:
                continue
            if event.type == self.xkb_event and event.xkb.xkb_type == XKB_STATE_NOTIFY:
                state = event.xkb
                if (self.locks.get(state.serial) == state.locked_group and state.req_major == self.xkb_opcode
                        and state.req_minor == XKB_LATCH_LOCK_STATE):
                    # A focus-driven restore must not be remembered for a later window.
                    del self.locks[state.serial]
                else:
                    yield 'group', state.group
            elif event.type == DESTROY_NOTIFY:
                window = event.destroy.window
                self.watched.discard(window)
                yield 'destroy', window
            elif event.type == PROPERTY_NOTIFY and header.window == self.root:
                if header.atom == self.active_atom:
                    yield 'focus', None
                elif header.atom == self.rules_atom:
                    yield 'rules', None


class LayoutsMissing(RuntimeError):
    pass


class WindowLayouts:
    """Per-window layout history and toggle policy."""

    def __init__(self, layouts, group):
        self.window = 0
        self.saved = {}
        self.configure(layouts, group)

    def configure(self, layouts, group):
        if not {'us', 'ru'}.issubset(layouts):
            found = ', '.join(layouts) or 'none'
            raise LayoutsMissing(
                f'Xorg must already have the us and ru XKB layouts (found: {found}).\n\n'
                'Configure both in your Xorg session and restart Layout Tray. '
                'For example, run: setxkbmap -layout us,ru'
            )
        self.layouts = layouts
        self.toggle_groups = (layouts.index('us'), layouts.index('ru'))
        self.saved.clear()
        self.changed(group)

    @property
    def layout(self):
        return self.layouts[self.group] if 0 <= self.group < len(self.layouts) else ''

    def focus(self, window):
        if window == self.window:
            return None
        self.window = window
        if not window:
            return None
        target = self.saved.setdefault(window, self.group)
        return target if target != self.group else None

    def changed(self, group):
        self.group = group
        if self.window:
            self.saved[self.window] = group

    def destroy(self, window):
        self.saved.pop(window, None)
        if self.window == window:
            self.window = 0

    def toggle(self):
        en, ru = self.toggle_groups
        target = ru if self.group == en else en
        self.changed(target)
        return target


def load_flag(svg):
    loader = GdkPixbuf.PixbufLoader.new_with_type('svg')
    loader.write(svg)
    loader.close()
    return loader.get_pixbuf()


class Tray:
    def __init__(self, x11, state):
        self.x11, self.state = x11, state
        self.shown_layout = None
        self.error = None
        self.disconnected = False
        self.about = None
        self.flags = {layout: load_flag(svg) for layout, svg in FLAGS.items()}

        self.icon = Gtk.StatusIcon()
        self.icon.set_title('Layout Tray')
        self.current_layout = Gtk.MenuItem()
        self.current_layout.set_sensitive(False)
        self.update_icon()
        self.icon.connect('activate', self.activate)
        self.icon.connect('popup-menu', self.popup)

        self.menu = Gtk.Menu()
        self.menu.append(self.current_layout)
        self.menu.append(Gtk.SeparatorMenuItem())
        for label, callback in [('About', self.show_about), ('Exit', self.quit)]:
            item = Gtk.MenuItem.new_with_label(label)
            item.connect('activate', callback)
            self.menu.append(item)
        self.menu.show_all()
        self.icon.set_visible(True)

    def update_icon(self):
        layout = self.state.layout
        if layout == self.shown_layout:
            return
        self.shown_layout = layout
        if layout in self.flags:
            self.icon.set_from_pixbuf(self.flags[layout])
        else:
            self.icon.set_from_icon_name('input-keyboard')
        label = LABELS.get(layout, layout or 'Unknown keyboard layout')
        self.icon.set_tooltip_text(label)
        self.current_layout.set_label(label)

    def drain(self):
        restore = None
        for kind, value in self.x11.events():
            if kind == 'group':
                self.state.changed(value)
                restore = None  # Don't overwrite a newer layout change with a restore.
            elif kind == 'focus':
                window = self.x11.active_window()
                if window != self.state.window:
                    restore = self.state.focus(window)
            elif kind == 'destroy':
                if value == self.state.window:
                    restore = None
                self.state.destroy(value)
            elif kind == 'rules':
                self.state.configure(self.x11.layouts(), self.x11.group())
                restore = None
        if restore is not None:
            self.x11.lock_group(restore)
            self.state.changed(restore)
        self.update_icon()

    def on_io(self, _fd=None, condition=0):
        if condition & BROKEN_CONNECTION:
            self.disconnected = True
            self.quit(error='Lost the connection to Xorg.')
            return GLib.SOURCE_CONTINUE  # Removed after Gtk.main() returns.
        try:
            self.drain()
        except RuntimeError as err:
            self.quit(error=str(err))
        return GLib.SOURCE_CONTINUE

    def activate(self, _icon):
        try:
            self.drain()  # Apply pending focus and hotkey events before toggling.
            self.x11.lock_group(self.state.toggle())
            self.update_icon()
        except RuntimeError as err:
            self.quit(error=str(err))

    def popup(self, icon, button, timestamp):
        self.menu.popup(None, None, Gtk.StatusIcon.position_menu, icon, button, timestamp)

    def show_about(self, _item):
        if self.about is None:
            self.about = Gtk.AboutDialog(
                program_name='Layout Tray',
                comments='Shows the Xorg keyboard layout and remembers it per window.\n'
                         'Left-click the tray icon to switch between English and Russian.',
            )
            self.about.connect('response', lambda dialog, _response: dialog.hide())
            self.about.connect('delete-event', lambda dialog, _event: dialog.hide_on_delete())
        self.about.present()

    def quit(self, *_args, error=None):
        self.error = error
        Gtk.main_quit()
        return GLib.SOURCE_CONTINUE  # Also used as a signal source callback.


def show_error(message):
    print(f'Layout Tray: {message}', file=sys.stderr)
    dialog = Gtk.MessageDialog(message_type=Gtk.MessageType.ERROR,
                               buttons=Gtk.ButtonsType.CLOSE, text='Layout Tray',
                               secondary_text=message)
    dialog.run()
    dialog.destroy()


def main():
    if not Gtk.init_check()[0]:
        print('Layout Tray: cannot initialize GTK on Xorg. Run it from your Xorg session.',
              file=sys.stderr)
        return 1

    x11 = tray = None
    sources = []
    error = None
    try:
        x11 = X11()
        state = WindowLayouts(x11.layouts(), x11.group())
        state.focus(x11.active_window())
        tray = Tray(x11, state)
        # Synchronous Xlib calls at startup may already have buffered events.
        tray.drain()
        sources.append(GLib.io_add_watch(x11.fd, GLib.PRIORITY_DEFAULT,
                                         GLib.IO_IN | BROKEN_CONNECTION, tray.on_io))
        for sig in (signal.SIGINT, signal.SIGTERM):
            sources.append(GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, tray.quit))
        Gtk.main()
        error = tray.error
    except (OSError, RuntimeError, GLib.Error) as err:
        error = str(err)
    finally:
        for source in sources:
            GLib.source_remove(source)
        if x11 and not (tray and tray.disconnected):
            x11.close()
    if error:
        if tray and tray.disconnected:
            print(f'Layout Tray: {error}', file=sys.stderr)
        else:
            if tray:
                tray.icon.set_visible(False)
            show_error(error)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
