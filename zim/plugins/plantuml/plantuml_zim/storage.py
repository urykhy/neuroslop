"""Attachment pair and disposable preview cache, separate from the notebook."""

from hashlib import sha256
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def write_atomic(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(data)
            file.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def attachment(folder, src):
    name = (src or '').removeprefix('./')
    if name.endswith('.png') and name != '.png' and not any(c in name for c in '/\\\0'):
        return Path(folder) / name
    return None


class Diagram:
    def __init__(self, preview):
        self.preview = preview
        self.source = preview.with_suffix('.puml')

    @classmethod
    def new(cls, folder):
        index = 0
        while True:
            suffix = f'-{index:03d}' if index else ''
            item = cls(Path(folder) / f'plantuml-diagram{suffix}.png')
            if not any(path.exists() or path.is_symlink() for path in (item.preview, item.source)):
                return item
            index += 1

    def save(self, source, png, *, new=False):
        paths = (self.source, self.preview)
        if any(path.is_symlink() for path in paths):
            raise OSError('Cannot replace a symbolic link.')
        if new and any(path.exists() for path in paths):
            raise FileExistsError('The diagram name is already in use.')
        self.source.parent.mkdir(parents=True, exist_ok=True)
        original = self.source.read_bytes() if self.source.exists() else None
        write_atomic(self.source, source.encode('utf-8'))
        try:
            write_atomic(self.preview, png)
        except OSError:
            if original is None:
                self.source.unlink()
            else:
                write_atomic(self.source, original)
            raise


class PreviewCache:
    def __init__(self, folder, version, limit=32 * 1024 * 1024, count=64):
        self.folder = Path(folder)
        self.version = sha256(version).digest()
        self.limit = limit
        self.count = count

    def _file(self, source):
        key = sha256(self.version + source.encode('utf-8')).hexdigest()
        return self.folder / (key + '.png')

    def read(self, source):
        path = self._file(source)
        try:
            if not path.is_symlink() and path.stat().st_size <= self.limit:
                data = path.read_bytes()
                try:
                    os.utime(path, None, follow_symlinks=False)
                except OSError:
                    pass
                return data
        except OSError:
            pass
        return None

    def write(self, source, data):
        if len(data) > self.limit:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            write_atomic(self._file(source), data)
            entries = []
            for path in self.folder.glob('*.png'):
                if path.is_file() and not path.is_symlink():
                    stat = path.stat()
                    entries.append((stat.st_mtime_ns, path, stat.st_size))
            size = 0
            for index, (_, path, length) in enumerate(sorted(entries, reverse=True)):
                size += length
                if index >= self.count or size > self.limit:
                    path.unlink(missing_ok=True)
        except OSError:
            # A cache failure must not prevent editing the diagram.
            pass
