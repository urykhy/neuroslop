"""Run Debian's PlantUML CLI without a shell, asynchronously in the editor."""

import re
from pathlib import Path
import shutil
import struct


ARGS = ('-pipe', '-tpng', '-nometadata', '-charset', 'UTF-8', '-stdrpt:1')
MAX_SOURCE = 256 * 1024
MAX_PNG = 32 * 1024 * 1024
EXTERNAL = re.compile(r'^\s*(?:!(?:include\w*|import|theme)\b|@import\b)|'
                      r'<img\b|%(?:load_json|file_exists)\s*\(', re.I | re.M)


def input_bytes(source):
    data = source.encode('utf-8')
    if not source.strip() or len(data) > MAX_SOURCE:
        raise ValueError('Enter PlantUML source of at most 256 KiB.')
    if EXTERNAL.search(re.sub(r'\\\r?\n', '', source)):
        raise ValueError('Use a self-contained diagram. Includes and external images are disabled.')
    return data


def png_image(data):
    if not (32 <= len(data) <= MAX_PNG and data.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR')):
        raise ValueError('No PNG was generated. Check the @start and @end lines in your source.')
    width, height = struct.unpack_from('>II', data, 16)
    if not (0 < width <= 4096 and 0 < height <= 4096):
        raise ValueError('The PNG must fit within 4096 × 4096 pixels.')
    pos = 8
    while pos + 12 <= len(data):
        size = int.from_bytes(data[pos:pos + 4], 'big')
        kind = data[pos + 4:pos + 8]
        pos += size + 12
        if kind == b'IEND' and size == 0:
            if pos != len(data):
                raise ValueError('Use one diagram block per Zim diagram.')
            return data
    raise ValueError('PlantUML did not return a complete PNG.')


def renderer_id():
    """Invalidate cached images when this renderer or Debian's tools change."""
    stamps = [str(ARGS), str(Path(__file__).stat().st_mtime_ns)]
    paths = [shutil.which(tool) for tool in ('plantuml', 'java', 'dot')]
    paths.append('/usr/share/plantuml/plantuml.jar')
    for path in filter(None, paths):
        try:
            info = Path(path).stat()
        except OSError:
            continue
        stamps.append(f'{path}:{info.st_mtime_ns}:{info.st_size}')
    return '\n'.join(stamps).encode()


def render_result(status, png, stderr):
    detail = stderr.decode('utf-8', 'replace').strip()
    report = dict(line.split('=', 1) for line in detail.splitlines() if '=' in line)
    # Older PlantUML exits successfully with a placeholder PNG for unrecognized blocks.
    if report.get('status') == 'NO_DATA':
        raise ValueError('No diagram found. Check the @start/@end markers and Debian PlantUML version.')
    if status or report.get('status') == 'ERROR':
        if label := report.get('label'):
            line = report.get('lineNumber', '')
            raise ValueError(f'{label} (PlantUML line {line})' if line.isdigit() else label)
        raise ValueError(detail or f'PlantUML failed (exit {status}).')
    return png_image(png)


class RenderJob:
    def __init__(self, source, callback):
        from gi.repository import Gio, GLib

        data = input_bytes(source)
        exe = shutil.which('plantuml')
        if exe is None:
            raise OSError('Install the Debian plantuml package.')
        flags = Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE
        launcher = Gio.SubprocessLauncher.new(flags)
        launcher.unsetenv('DISPLAY')
        launcher.unsetenv('PLANTUML_INCLUDE_PATH')
        launcher.setenv('PLANTUML_LIMIT_SIZE', '4096', True)
        self.proc = launcher.spawnv([exe, *ARGS])
        self.callback = callback
        self.timer = GLib.timeout_add_seconds(15, self._timeout)
        self.expired = False
        self.proc.communicate_async(GLib.Bytes.new(data), None, self._done)

    def _timeout(self):
        self.timer = None
        self.expired = True
        self.proc.force_exit()
        return False

    def _stop_timer(self):
        from gi.repository import GLib

        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def _done(self, proc, result):
        from gi.repository import GLib

        self._stop_timer()
        callback, self.callback = self.callback, None
        if callback is None:
            return
        try:
            _ok, stdout, stderr = proc.communicate_finish(result)
            if self.expired:
                raise ValueError('PlantUML took too long to render. Try a smaller diagram.')
            status = proc.get_exit_status() if proc.get_if_exited() else -1
            png = render_result(status, stdout.get_data(), stderr.get_data())
        except (ValueError, GLib.Error) as error:
            callback(None, str(error))
        else:
            callback(png, None)

    def cancel(self):
        self.callback = None
        self._stop_timer()
        self.proc.force_exit()
