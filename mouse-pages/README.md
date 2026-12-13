# mouse-pages

A small Python daemon for Xorg that remaps mouse button **8 → Page Down** and
button **9 → Page Up**. Each press sends one keystroke (no hold repeat) to the
window with keyboard focus. The original Back/Forward events are suppressed.
Keyboard modifiers still apply, just as when pressing a physical key.

On Debian 13, install the runtime dependencies if needed:

```sh
sudo apt install python3 libx11-6 libxtst6
```

Run from a terminal in your Fluxbox session, as your desktop user:

```sh
/usr/bin/python3 -S mouse-pages.py
```

The daemon runs in the foreground; stop it with **Ctrl+C**. It uses Python's
standard library and calls Xlib/XTEST directly, with no GTK or Python Xlib.
It blocks waiting for X events when idle. `-S` skips loading Python's `site`
module at startup.

Xorg holds the pointer grab until all mouse buttons are released, so other
mouse clicks may be suppressed while you hold a remapped button.

If startup fails with `BadAccess` on `X_GrabButton`, another client (such as
Fluxbox with a matching mouse binding, imwheel, or another instance of this
script) already owns a conflicting grab. Disable that binding or stop the other
process before retrying. Restart the daemon if you change the keyboard map.
