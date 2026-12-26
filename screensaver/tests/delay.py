# SPDX-License-Identifier: GPL-3.0-or-later
"""Check total idle time and dismissal on the isolated Xvfb test display."""
import select
import subprocess
import time


def key():
    subprocess.run(['xdotool', 'key', 'a'], check=True)


def visible():
    return subprocess.run(['xdotool', 'search', '--onlyvisible', '--name', '^Digital Rain$'],
                          stdout=subprocess.DEVNULL).returncode == 0


with subprocess.Popen(['./build/test-fake-lock', '--daemon', '--idle', '2', '--xtrlock',
                       '--lock-after', '4'], stdout=subprocess.PIPE) as watcher:
    try:
        key()
        time.sleep(2.9)
        assert visible(), 'rain did not start before lock'
        key()
        restarted = time.monotonic()
        time.sleep(.5)
        assert not visible(), 'input did not dismiss unlocked rain'
        assert select.select([watcher.stdout], [], [], 4.5)[0], 'no lock at total idle deadline'
        assert watcher.stdout.readline() == b'mock lock\n'
        assert 3.9 <= time.monotonic() - restarted < 5, 'wrong lock deadline'
        key()
        time.sleep(.4)
        assert visible(), 'input dismissed locked animation'
    finally:
        watcher.terminate()
