"""Saved attachment pairs and a bounded, best-effort render cache."""

from hashlib import sha256
import os
from pathlib import Path
import re
import struct
from tempfile import NamedTemporaryFile


MAX_PNG_BYTES = 16 * 1024 * 1024
PNG_HEADER = b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR'
CACHE_NAME = re.compile(r'[0-9a-f]{64}\.png\Z')


def is_preview(data):
    if not (24 <= len(data) <= MAX_PNG_BYTES and data.startswith(PNG_HEADER)):
        return False
    width, height = struct.unpack_from('>II', data, 16)
    return 0 < width <= 2000 and 0 < height <= 2000


def atomic_write(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(data)
            file.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def attachment_path(folder, src):
    name = (src or '').removeprefix('./')
    if (name == '.png' or not name.endswith('.png') or '/' in name
            or '\\' in name or '\0' in name):
        return None
    return Path(folder) / name


def _occupied(path):
    return path.exists() or path.is_symlink()


class Diagram:
    def __init__(self, preview):
        self.preview = preview
        self.source = preview.with_suffix('.mmd')

    @classmethod
    def new(cls, folder):
        folder = Path(folder)
        index = 0
        while True:
            suffix = f'-{index:03d}' if index else ''
            diagram = cls(folder / f'mermaid-diagram{suffix}.png')
            if not (_occupied(diagram.source) or _occupied(diagram.preview)):
                return diagram
            index += 1

    def save(self, source, png, *, new=False):
        if not source.strip() or not is_preview(png):
            raise ValueError('A source and a rendered Mermaid preview are required.')
        self.preview.parent.mkdir(parents=True, exist_ok=True)
        if new and (_occupied(self.source) or _occupied(self.preview)):
            raise FileExistsError('The diagram name is already in use.')
        if self.source.is_symlink() or self.preview.is_symlink():
            raise OSError('Cannot save a diagram over a symbolic link.')
        original = self.source.read_bytes() if self.source.exists() else None
        atomic_write(self.source, source.encode('utf-8'))
        try:
            atomic_write(self.preview, png)
        except OSError:
            if original is None:
                self.source.unlink()
            else:
                atomic_write(self.source, original)
            raise


class RenderCache:
    def __init__(self, folder, version, *, max_bytes=32 * 1024 * 1024, max_entries=64):
        self.folder = Path(folder)
        self.version = version
        self.max_bytes = max_bytes
        self.max_entries = max_entries

    def _path(self, source):
        key = sha256(self.version + source.encode('utf-8')).hexdigest()
        return self.folder / (key + '.png')

    def get(self, source):
        path = self._path(source)
        try:
            if path.is_symlink() or path.stat().st_size > min(MAX_PNG_BYTES, self.max_bytes):
                return None
            png = path.read_bytes()
        except OSError:
            return None
        if not is_preview(png):
            return None
        try:
            os.utime(path, None, follow_symlinks=False)
        except OSError:
            pass
        return png

    def put(self, source, png):
        if not is_preview(png) or len(png) > self.max_bytes or self.max_entries < 1:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            atomic_write(self._path(source), png)
            entries = []
            for path in self.folder.iterdir():
                if CACHE_NAME.fullmatch(path.name) and not path.is_symlink():
                    try:
                        info = path.stat()
                    except FileNotFoundError:
                        continue
                    entries.append((info.st_mtime_ns, path, info.st_size))
            kept = total = 0
            for _time, path, size in sorted(entries, reverse=True):
                if kept >= self.max_entries or total + size > self.max_bytes:
                    path.unlink(missing_ok=True)
                else:
                    kept += 1
                    total += size
        except OSError:
            # A cache failure must not stop previewing or saving a diagram.
            pass
