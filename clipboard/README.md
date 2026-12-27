# Clipboard

A small, manually launched clipboard manager for Fluxbox on Xorg. It syncs the
X11 `PRIMARY` selection (highlighted text) and `CLIPBOARD` (explicit copy).
The latest supported selection wins: **highlighting text can replace an explicit
copy**. The app leaves existing selections alone at startup. It syncs plain
text and PNG images, and skips file copies and unsupported formats. When a
browser offers plain text alongside HTML or WebKitGTK's custom clipboard data,
Clipboard mirrors and stores only the plain text. For highlighted text (`PRIMARY`),
other browser-specific formats are also ignored, but file copies and text mixed
with URI lists are still skipped. If an app offers PNG
alongside other image formats, Clipboard mirrors just PNG.
It leaves the source selection owned by the copying app while it is available,
so highlighting in a terminal stays visible. Once captured, the item remains
available after the source app closes.

Open the tray menu to see the last 10 distinct text or image items, newest first.
If a new text selection is longer and contains the most recent text item, it
replaces that item in history. Click an item to put it in both selections and
paste into the window that had focus before the menu opened. It sends Ctrl+V
in normal apps and Shift+Insert in recognized
terminals. If the intended window no longer has focus, the item is copied but no
keystroke is sent. Terminal-native Shift+Insert and middle-click still work for
text. Pasting an image requires a destination that accepts PNG clipboard data.

If your terminal's class isn't recognized, run `xprop WM_CLASS`, click its
window, and pass either listed value as `--terminal-class CLASS`. The option may
be repeated. Make sure `systemtray` is present in Fluxbox's toolbar tools.

To use your own local icon in the tray and About dialog, launch with
`clipboard --icon /path/to/icon.png`. The file is not copied or bundled.
The default icon is **Clipboard Copy** by Axialis Team ([credits and license](ICON-CREDITS.md)).

## Debian 13

```sh
sudo apt install python3 python3-gi gir1.2-gtk-3.0 python3-xlib meson ninja-build
meson setup build
meson compile -C build
sudo meson install -C build
clipboard
```

To try it without installing, run `/usr/bin/python3 src/clipboard` from
this directory. There is no daemon, autostart entry, or second process. To run
the integration tests, install `xvfb` and `xauth`, then run
`meson test -C build --print-errorlogs`.

The app accepts text up to **1 MiB** and PNG images up to **8 MiB** per item.
History is kept in memory as UTF-8 or compressed PNG bytes, shared with the
selections. Old items are evicted when history exceeds **12 MiB** in total or
10 entries. Small thumbnails are decoded on demand, one at a time, while the
menu is open. Very large images show a generic image icon and dimensions.
It doesn't write clipboard content to disk or log it. Tray previews are visible
on-screen, including any secrets you copy. On exit, history is discarded and
selections still owned by the app are released. Don't run it alongside another
clipboard manager.

If an image doesn't appear in history, make sure you used **Copy Image** rather
than **Copy Image Link** or copying the file itself in a file manager. If a copy
doesn't appear in history, restart the app with `clipboard --debug` and
copy again to see which formats the source offered or why the transfer was
rejected. The option shows format and transfer metadata, not the clipboard payload.
