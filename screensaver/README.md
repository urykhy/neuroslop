# Digital Rain

Standalone Xorg screensaver for Linux. C++20, SDL3 GPU and Vulkan. This is a
visual effect, **not a screen locker**. The optional `--xtrlock` mode delegates
locking and authentication to Debian's `xtrlock` on native Xorg.

## Debian 13

Install a working Vulkan driver for your GPU. With go-task, run `task deps`
(alias `task install-deps`) to update APT and install the Debian build
packages as root or via sudo, then `task build`. This does not install a GPU
driver, a locker or Python packages. Alternatively, build manually:

```sh
sudo apt install g++ meson ninja-build pkgconf libsdl3-dev glslc \
    libx11-dev libxext-dev libxss-dev libglib2.0-dev
meson setup build --buildtype=release --prefix="$HOME/.local"
meson compile -C build
./build/digital-rain --windowed --show-fps
```

With go-task, use `task build`, `task run -- --show-fps`, `task fullscreen`,
or `task install`. In this workspace use `.dev/task` instead of `task`.
The binary embeds the shaders and glyphs and runs from any directory with
compatible SDL3, Vulkan, X11/Xext/Xss and GLib/GIO libraries. Installation is optional.

Run `./build/digital-rain` for native fullscreen with VSync. The target is
2560×1440 at 59.95 Hz; no display mode change or fixed 60 FPS timer is needed.
Press any key, click, scroll, or move the pointer 8 pixels to dismiss it.

## Source layout

| Mode | C++ | Vulkan shaders |
| --- | --- | --- |
| Matrix (default) | [`src/matrix/`](src/matrix/) — glyphs, controls and draw call | [`shaders/matrix/`](shaders/matrix/) — rain layers, trails and glow |
| Shared | `src/main.cpp` — CLI, window, events and timing; `src/gpu.*` and `src/atlas.h` — rendering helpers | [`shaders/shared/`](shaders/shared/) — fullscreen triangle, FPS and bloom |

`src/idle.*` and `src/locker.*` handle activation and locking.
## Matrix — green digital rain

Select `--mode matrix` or omit `--mode` entirely:

```sh
./build/digital-rain --windowed --mode matrix --speed 0.7 --brightness 0.85 --show-fps
```

| Parameter | Default | Range | Preview keys |
| --- | --- | --- | --- |
| `--speed` | 1× (6–19 foreground rows/s) | 0.1–4 | ↑ / ↓ |
| `--density` | 1× (32–70 rows between heads) | 0.1–3 | → / ← |
| `--glyph-size` | 28 px tall (20 px wide) | 10–80 | + / − |
| `--brightness` | 1× | 0.1–2 | ] / [ |
| `--bloom` | off | 0–2 | G |
| `--fps` | VSync | 1–240, still limited by VSync | |

At 2560×1440 that gives 128 columns and 51 full rows. These are project
defaults, not measurements from a film. In preview use R to restore defaults,
B for glow, F for FPS, Space to pause and Esc to exit. The glyph atlas has
separate stroke and blurred halo channels, generated once per activation.

For a softer look, try `./build/digital-rain --windowed --speed 0.7 --bloom 0.8`.
`--bloom` alone sets strength 1. This optional Vulkan pass extracts bright
pixels, blurs at quarter width and height, and blends the result over the
original image. Use Space then G to compare the same frame. B independently
toggles the original per-glyph glow. The default renderer skips all bloom passes.

## Fluxbox and idle activation

Try `./build/digital-rain --daemon --idle 10 --inhibit fullscreen,media`
in a terminal. The watcher stays in the foreground; stop it with Ctrl+C.
After `task install`, add this before `exec fluxbox` in `~/.fluxbox/startup`:

```sh
"$HOME/.local/bin/digital-rain" --daemon --speed 0.7 --idle 300 --inhibit fullscreen,media &
```

Only one watcher runs per X display. It reads the X11 idle counter (default
300 seconds) without creating a GPU device while waiting. XScreenSaver the
application is not needed. Keep the idle timeout shorter than your X server
blanking and monitor power-off timeouts. The watcher skips activation while
DPMS reports a powered-down display. Dismissing the animation returns to idle
monitoring, not a password prompt, unless you explicitly add `--xtrlock`.

`--inhibit fullscreen` (default without locking) checks the active window's EWMH fullscreen
state. `media` checks session D-Bus MPRIS players reporting `Playing` and
can include audio-only playback. `fullscreen,media` enables both; `none`
disables both. Windowed video without MPRIS or idle resets can be missed.
Inhibitors block startup only: if already idle, the animation can start as
soon as playback pauses or fullscreen ends.

For mpv on Debian install `sudo apt install mpv-mpris` and restart mpv.
Chrome and Firefox can report playback directly, but not every site or
muted video creates a media session. To check a specific video, install
`playerctl` and run `playerctl -a status` during playback. A `Playing`
line means the media check should inhibit. Fullscreen inhibition needs no
plugin and can keep blocking even when the video is paused.

## Optional xtrlock integration (Debian 13, native Xorg only)

Install `xtrlock` separately if needed (`sudo apt install xtrlock`). Test
`/usr/bin/xtrlock` on its own first. It locks immediately. Confirm you see
the padlock cursor before typing your login password and pressing Enter.
There is no password dialog. Do not use this on Wayland or Xwayland.

To lock manually and display rain, run `digital-rain --xtrlock --speed 0.7`.
For a Fluxbox shortcut, use the actual absolute installed path in
`~/.fluxbox/keys`, for example:

```text
Mod4 l :Exec /home/YOUR_USER/.local/bin/digital-rain --xtrlock --speed 0.7
```

For locking at idle activation, **replace** the normal watcher with:

```sh
"$HOME/.local/bin/digital-rain" --daemon --idle 300 --xtrlock --speed 0.7 &
```

For rain after five minutes and locking after ten **total** minutes of X11
inactivity, use this instead:

```sh
"$HOME/.local/bin/digital-rain" --daemon --idle 300 --xtrlock --lock-after 600 \
    --speed 0.7 --bloom 0.8 --inhibit fullscreen,media &
```

`--lock-after` requires `--daemon --xtrlock` and must be at least `--idle`.
Before that deadline the animation is **unlocked** and dismissible. X11
activity resets the idle clock. If inhibition ends after the deadline, locking
is attempted immediately. Once rain starts, inhibitors are not checked again.

Lock mode defaults to **no inhibitors**. Adding `--inhibit fullscreen,media`
postpones the lock itself, potentially indefinitely. This is not a suspend
hook. The daemon attempts locking even if DPMS has powered down the screen,
and pauses drawing while it is off.

In immediate mode Digital Rain waits for `/usr/bin/xtrlock -f` to report
successful input grabs before showing rain. In delayed mode the rain is
already visible; check for the padlock cursor before typing a password.
If startup fails, it reports an error and exits, including
in daemon mode. Check stderr; do not assume a lock was acquired. The locker
owns authentication and outlives renderer failure. It is transparent: desktop
contents can be visible if the animation closes. Digital Rain stops showing
rain when the locker exits; it cannot protect against locker failure.
## Verification

`task test` checks CLI handling and locker lifecycle.
`task smoke` renders Matrix with and without bloom under Xvfb
using Mesa software Vulkan on Debian amd64 (`xvfb xauth mesa-vulkan-drivers`).
`task test-idle` uses isolated Xvfb and D-Bus sessions to test fullscreen,
mock MPRIS playback, dismissal, reactivation and delayed locking with a fake
locker. It also needs `dbus-daemon`, `python3-gi`, `xdotool` and `uv`.
The task uses `.dev/test-venv` with Debian's system GI bindings and
resolves `python-xlib` via uv.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
