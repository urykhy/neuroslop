"""Per-user file dialog preferences and recent image paths."""
import json
import os
import tempfile
from pathlib import Path


def read_json(path, default):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, type(default)) else default
    except (OSError, ValueError):
        return default


def write_json(path, value):
    # A preference write failure must not turn a successful image save into
    # an error. Replace the file atomically, with user-only permissions.
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as out:
            try:
                json.dump(value, out, indent=2)
                out.close()
                os.replace(out.name, path)
            finally:
                Path(out.name).unlink(missing_ok=True)
    except OSError:
        pass


def valid_path(value):
    return isinstance(value, str) and '\0' not in value and Path(value).is_absolute()


class Settings:
    def __init__(self, directory=None):
        if directory is None:
            root = os.environ.get('XDG_CONFIG_HOME')
            directory = (Path(root) if valid_path(root) else Path.home()/'.config') / 'image-editor'
        self.preferences = directory / 'settings.json'
        self.recent_file = directory / 'recent-files.json'

    def folder(self, current=None):
        if current:
            directory = Path(os.path.abspath(current)).parent
        else:
            saved = read_json(self.preferences, {}).get('last_directory')
            directory = Path(saved) if valid_path(saved) else Path.home()
        try:
            if directory.is_dir():
                return directory
        except OSError:
            pass
        return Path.home()

    def recent(self):
        paths = read_json(self.recent_file, [])
        return list(dict.fromkeys(Path(p) for p in paths if valid_path(p)))[:20]

    def remember(self, path, *, selection=False):
        path = Path(os.path.abspath(path))
        prefs = read_json(self.preferences, {})
        prefs['last_directory'] = str(path.parent)
        write_json(self.preferences, prefs)
        if not selection:
            paths = [path] + [p for p in self.recent() if p != path]
            write_json(self.recent_file, [str(p) for p in paths[:20]])

    def forget(self, path=None):
        remaining = [] if path is None else [str(p) for p in self.recent() if p != path]
        write_json(self.recent_file, remaining)
