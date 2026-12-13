#!/usr/bin/python3 -S
"""Translate Xorg mouse buttons 8 and 9 into Page Down and Page Up."""

import sys
from ctypes import (
    CDLL, POINTER, Structure, Union, byref, c_char_p, c_int, c_long, c_ubyte,
    c_uint, c_ulong, c_void_p,
)
from select import POLLIN, poll


class XButtonEvent(Structure):
    # Xlib's public XButtonEvent layout, through the button field.
    _fields_ = [
        ("type", c_int), ("serial", c_ulong), ("send_event", c_int),
        ("display", c_void_p), ("window", c_ulong), ("root", c_ulong),
        ("subwindow", c_ulong), ("time", c_ulong), ("x", c_int), ("y", c_int),
        ("x_root", c_int), ("y_root", c_int), ("state", c_uint), ("button", c_uint),
    ]


class XEvent(Union):
    _fields_ = [("type", c_int), ("button", XButtonEvent), ("pad", c_long * 24)]


BUTTON_PRESS = 4
BUTTON_PRESS_MASK = 1 << 2
ANY_MODIFIER = 1 << 15
GRAB_MODE_ASYNC = 1
BUTTON_TO_KEYSYM = {8: 0xFF56, 9: 0xFF55}  # XK_Page_Down, XK_Page_Up


def bind(lib, name, result, *args):
    func = getattr(lib, name)
    func.restype = result
    func.argtypes = args
    return func


def run():
    x11 = CDLL("libX11.so.6")
    xtst = CDLL("libXtst.so.6")
    display_t = c_void_p
    window_t = c_ulong

    open_display = bind(x11, "XOpenDisplay", display_t, c_char_p)
    close_display = bind(x11, "XCloseDisplay", c_int, display_t)
    screen_count = bind(x11, "XScreenCount", c_int, display_t)
    root_window = bind(x11, "XRootWindow", window_t, display_t, c_int)
    connection_number = bind(x11, "XConnectionNumber", c_int, display_t)
    keysym_to_keycode = bind(x11, "XKeysymToKeycode", c_ubyte, display_t, c_ulong)
    grab_button = bind(x11, "XGrabButton", c_int, display_t, c_uint, c_uint,
                       window_t, c_int, c_uint, c_int, c_int, window_t, c_ulong)
    sync = bind(x11, "XSync", c_int, display_t, c_int)
    pending = bind(x11, "XPending", c_int, display_t)
    next_event = bind(x11, "XNextEvent", c_int, display_t, POINTER(XEvent))
    flush = bind(x11, "XFlush", c_int, display_t)
    query_xtest = bind(xtst, "XTestQueryExtension", c_int, display_t,
                       *([POINTER(c_int)] * 4))
    fake_key = bind(xtst, "XTestFakeKeyEvent", c_int, display_t, c_uint, c_int, c_ulong)

    display = open_display(None)  # Use DISPLAY and the session's X authority.
    if not display:
        raise RuntimeError("cannot open the X display; run inside your Xorg session")

    try:
        info = [c_int() for _ in range(4)]
        if not query_xtest(display, *(byref(value) for value in info)):
            raise RuntimeError("the X server does not provide XTEST")

        keycodes = {button: keysym_to_keycode(display, keysym)
                    for button, keysym in BUTTON_TO_KEYSYM.items()}
        if not all(keycodes.values()):
            raise RuntimeError("the X keyboard map is missing Page Up or Page Down")

        for screen in range(screen_count(display)):
            root = root_window(display, screen)
            for button in keycodes:
                grab_button(display, button, ANY_MODIFIER, root, False,
                            BUTTON_PRESS_MASK, GRAB_MODE_ASYNC, GRAB_MODE_ASYNC, 0, 0)
        # Report conflicting grabs immediately via Xlib's default error handler.
        sync(display, False)

        socket_waiter = poll()
        socket_waiter.register(connection_number(display), POLLIN)
        event = XEvent()
        while True:
            # Drain Xlib's queue before sleeping on the socket. Waiting in poll
            # rather than XNextEvent lets Ctrl+C interrupt an idle daemon.
            if not pending(display):
                socket_waiter.poll()
                continue
            next_event(display, byref(event))
            if event.type == BUTTON_PRESS:
                keycode = keycodes.get(event.button.button)
                if keycode:
                    fake_key(display, keycode, True, 0)
                    fake_key(display, keycode, False, 0)
                    flush(display)
    finally:
        close_display(display)


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError) as exc:
        sys.exit(f"mouse-pages: {exc}")
