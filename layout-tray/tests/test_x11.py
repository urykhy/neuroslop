"""Run only on a disposable X server; this test changes its keyboard map."""

import ctypes as C
import os
import subprocess
import unittest

from layout_tray import (
    Display, GLib, Gtk, Int, Tray, UInt, ULong, WindowLayouts, X11, XID, XA_WINDOW,
    XKB_CORE_KEYBOARD,
)


@unittest.skipUnless(os.environ.get('LAYOUT_TRAY_X11_TEST') == '1', 'requires a disposable Xorg display')
class X11Tests(unittest.TestCase):
    def test_focus_switch_restore_and_destroy_notifications(self):
        self.assertTrue(Gtk.init_check()[0])
        subprocess.run(['setxkbmap', '-layout', 'us,ru'], check=True)
        x11 = X11()
        self.addCleanup(x11.close)
        lib = x11.lib

        for name, result, args in [
            ('XSync', Int, (Display, Int)),
            ('XCreateSimpleWindow', XID, (Display, XID, Int, Int, UInt, UInt, UInt, ULong, ULong)),
            ('XDestroyWindow', Int, (Display, XID)),
            ('XDeleteProperty', Int, (Display, XID, XID)),
            ('XChangeProperty', Int, (Display, XID, XID, XID, Int, Int, C.c_void_p, Int)),
        ]:
            getattr(lib, name).argtypes = args
            getattr(lib, name).restype = result

        wm = lib.XOpenDisplay(None)
        self.assertTrue(wm)
        self.addCleanup(lib.XCloseDisplay, wm)
        self.addCleanup(lib.XDeleteProperty, wm, x11.root, x11.active_atom)

        state = WindowLayouts(x11.layouts(), x11.group())
        tray = Tray(x11, state)
        self.addCleanup(tray.icon.set_visible, False)

        def drain():
            lib.XSync(wm, 0)
            lib.XSync(x11.display, 0)
            tray.drain()

        def focus(window):
            lib.XChangeProperty(wm, x11.root, x11.active_atom, XA_WINDOW, 32, 0,
                                C.byref(XID(window)), 1)
            drain()
            self.assertEqual(state.window, window)

        first, second = [lib.XCreateSimpleWindow(wm, x11.root, 0, 0, 20, 20, 0, 0, 0)
                         for _ in range(2)]
        focus(first)
        tray.icon.emit('activate')
        self.assertEqual(x11.group(), 1)
        self.assertIn('RU', tray.icon.props.tooltip_text)
        self.assertEqual(tray.current_layout.get_label(), tray.icon.props.tooltip_text)
        self.assertEqual(tray.icon.props.pixbuf, tray.flags['ru'])

        focus(second)
        self.assertEqual(state.saved[second], 1)
        loop = GLib.MainLoop()

        def on_io(fd, condition):
            tray.on_io(fd, condition)
            if state.group == 0:
                loop.quit()
            return GLib.SOURCE_CONTINUE

        watch = GLib.io_add_watch(x11.fd, GLib.PRIORITY_DEFAULT, GLib.IO_IN, on_io)
        timeout = GLib.timeout_add(2000, loop.quit)
        try:
            lib.XkbLockGroup(wm, XKB_CORE_KEYBOARD, 0)  # External change, like a hotkey.
            lib.XSync(wm, 0)
            loop.run()
            self.assertEqual(state.group, 0)
        finally:
            GLib.source_remove(watch)
            if loop.get_context().find_source_by_id(timeout):
                GLib.source_remove(timeout)
        self.assertIn('EN', tray.icon.props.tooltip_text)
        self.assertEqual(tray.icon.props.pixbuf, tray.flags['us'])
        self.assertEqual(state.saved[second], 0)

        focus(first)
        self.assertEqual(x11.group(), 1)
        focus(second)
        self.assertEqual(x11.group(), 0)
        drain()
        self.assertEqual(state.saved, {first: 1, second: 0})

        lib.XDestroyWindow(wm, first)
        drain()
        self.assertNotIn(first, state.saved)
        self.assertNotIn(first, x11.watched)

        tray.icon.emit('popup-menu', 3, Gtk.get_current_event_time())
        self.assertTrue(tray.menu.get_visible())
        current, separator, about, exit_item = tray.menu.get_children()
        self.assertFalse(current.get_sensitive())
        self.assertEqual(current.get_label(), 'EN — English (US)')
        self.assertIsInstance(separator, Gtk.SeparatorMenuItem)
        self.assertEqual((about.get_label(), exit_item.get_label()), ('About', 'Exit'))
        tray.menu.popdown()
        about.activate()
        self.assertTrue(tray.about.get_visible())
        tray.about.response(Gtk.ResponseType.CLOSE)
        self.assertFalse(tray.about.get_visible())
        tray.about.destroy()
