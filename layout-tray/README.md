# Layout Tray

A small keyboard-layout indicator for **Debian 13, Fluxbox, and Xorg**. It shows a US or Russian flag for the active XKB layout, with the layout name in a tooltip.

- **Left-click** to switch between `us` and `ru`.
- **Right-click** to see the current layout, **About** and **Exit**.
- A window inherits the active layout when first focused. After that it remembers its own layout until it closes. Existing XKB shortcuts still work and update the flag.

## Install and run

`layout_tray.py` is a standalone script with both flags embedded. No Python package installation is needed; you can copy just the script wherever you want to run it. The old `layout-tray.py` path remains a symlink for existing startup commands.

```sh
sudo apt install python3-gi gir1.2-gtk-3.0 libx11-6 librsvg2-common x11-xkb-utils
/usr/bin/python3 /path/to/layout_tray.py
```

Run this from your Fluxbox session. The toolbar must include `systemtray` in `session.screen0.toolbar.tools` (in `~/.fluxbox/init`; reconfigure Fluxbox after changing it). The app uses the Xorg system tray protocol, not Wayland or a D-Bus indicator service.

Both `us` and `ru` must already be configured as XKB layouts. If either is missing, the app shows instructions instead of changing your configuration. To configure both for the current Xorg session, run:

```sh
setxkbmap -layout us,ru
```

To also set Alt+Shift as an XKB shortcut, use `setxkbmap -layout us,ru -option grp:alt_shift_toggle` instead. Keep any existing keyboard options you want. If you have other configured layouts, the app can remember those too, but the tray click only switches between `us` and `ru`.

For automatic startup, put this line **before** `exec fluxbox` in `~/.fluxbox/startup` (after your `setxkbmap` command, if you use one):

```sh
/usr/bin/python3 /absolute/path/to/layout_tray.py &
```

Layout history is not saved across app restarts. Layout Tray uses one process, listens to XKB and window-manager events instead of polling, and does not spawn commands when switching layouts.

## Tests

```sh
/usr/bin/python3 -m unittest discover -s tests
```

To also test GTK and XKB against a disposable X server (requires `xvfb` and `xauth`):

```sh
LAYOUT_TRAY_X11_TEST=1 xvfb-run -a -s '-screen 0 800x600x24 -noreset' \
  /usr/bin/python3 -m unittest discover -s tests
```
