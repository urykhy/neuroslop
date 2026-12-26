# SPDX-License-Identifier: GPL-3.0-or-later
"""Run only through task test-idle, on an isolated X server and session bus."""
import subprocess
import sys
import time

from gi.repository import Gio, GLib
from Xlib import X, Xatom as XA, display
from Xlib.error import BadWindow


def test_idle(binary):
    server = display.Display()
    root = server.screen().root
    atom = server.intern_atom
    player = root.create_window(0, 0, 32, 32, 0, X.CopyFromParent)
    player.map()
    root.change_property(atom('_NET_ACTIVE_WINDOW'), XA.WINDOW, 32, [player.id])
    player.change_property(atom('_NET_WM_STATE'), XA.ATOM, 32, [atom('_NET_WM_STATE_FULLSCREEN')])
    server.sync()

    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    status = 'Playing'
    queries = []

    def playback_status(*args):
        queries.append(status)
        return GLib.Variant('s', status)

    node = Gio.DBusNodeInfo.new_for_xml('''<node><interface name="org.mpris.MediaPlayer2.Player">
        <property name="PlaybackStatus" type="s" access="read"/></interface></node>''')
    bus.register_object('/org/mpris/MediaPlayer2', node.interfaces[0], None, playback_status, None)
    Gio.bus_own_name_on_connection(bus, 'org.mpris.MediaPlayer2.RainTest', Gio.BusNameOwnerFlags.NONE)
    context = GLib.MainContext.default()
    daemon = subprocess.Popen([binary, '--daemon', '--idle', '2', '--inhibit', 'fullscreen,media'])

    def visible():
        for window in root.query_tree().children:
            try:
                if window.get_wm_name() == 'Digital Rain' and window.get_attributes().map_state == X.IsViewable:
                    return True
            except BadWindow:
                # Dismissal can destroy a window between query_tree and the property read.
                continue
        return False

    def wait(seconds, condition=None):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            assert daemon.poll() is None, 'watcher exited unexpectedly'
            while context.pending():
                context.iteration(False)
            if condition and condition():
                return
            time.sleep(.025)
        assert condition is None, 'timed out waiting for state transition'

    try:
        wait(3)
        assert not visible() and not queries, 'fullscreen inhibitor failed'
        player.delete_property(atom('_NET_WM_STATE'))
        server.sync()
        wait(3, lambda: len(queries) >= 2)
        assert not visible(), 'active playback did not inhibit'
        status = 'Paused'
        wait(4, visible)
        wait(.4)
        subprocess.run(['xdotool', 'key', 'a'], check=True)
        wait(1.5, lambda: not visible())
        wait(4, visible)
        wait(.4)
        subprocess.run(['xdotool', 'mousemove_relative', '2', '0'], check=True)
        wait(.25)
        assert visible(), 'minor pointer jitter dismissed the saver'
        subprocess.run(['xdotool', 'mousemove_relative', '10', '0'], check=True)
        wait(1.5, lambda: not visible())
    finally:
        daemon.terminate()
        daemon.wait(timeout=3)
        server.close()


if __name__ == '__main__':
    test_idle(sys.argv[1])
