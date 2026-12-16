"""The editable scene and its preview live next to each other on disk."""

import base64
import json
import os
from pathlib import Path
import tempfile


PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


def preview_path(folder, src):
    name = (src or '').removeprefix('./')
    if '/' in name or '\\' in name or '\0' in name or not name.endswith('.png'):
        return None
    return Path(folder) / name


def _occupied(path):
    return path.exists() or path.is_symlink()


class Drawing:
    def __init__(self, preview):
        self.preview = preview
        self.scene = preview.with_suffix('.excalidraw')

    @classmethod
    def new(cls, folder):
        folder = Path(folder)
        number = 1
        while True:
            name = 'drawing' if number == 1 else f'drawing{number:03d}'
            drawing = cls(folder / f'{name}.png')
            if not (_occupied(drawing.scene) or _occupied(drawing.preview)):
                return drawing
            number += 1

    def read_scene(self):
        text = self.scene.read_text(encoding='utf-8')
        validate_scene(text)
        return text

    def save(self, scene, png_url, *, new=False):
        validate_scene(scene)
        prefix = 'data:image/png;base64,'
        if not png_url.startswith(prefix):
            raise ValueError('The editor did not return a PNG preview.')
        png = base64.b64decode(png_url[len(prefix):], validate=True)
        if not png.startswith(PNG_SIGNATURE):
            raise ValueError('The preview is not a PNG image.')

        self.preview.parent.mkdir(parents=True, exist_ok=True)
        if new and (_occupied(self.scene) or _occupied(self.preview)):
            raise FileExistsError('The drawing name is already in use.')
        if self.scene.is_symlink() or self.preview.is_symlink():
            raise OSError('Cannot save a drawing over a symbolic link.')

        # Stage both writes. If replacing the preview fails, restore the previous scene.
        previous = self.scene.read_bytes() if self.scene.exists() else None
        with tempfile.TemporaryDirectory(prefix='.excalidraw-', dir=self.preview.parent) as tmp:
            staged_scene = Path(tmp) / 'scene'
            staged_preview = Path(tmp) / 'preview'
            staged_scene.write_text(scene, encoding='utf-8')
            staged_preview.write_bytes(png)
            if previous is not None:
                backup = Path(tmp) / 'previous'
                backup.write_bytes(previous)
            os.replace(staged_scene, self.scene)
            try:
                os.replace(staged_preview, self.preview)
            except OSError:
                if previous is None:
                    self.scene.unlink()
                else:
                    os.replace(backup, self.scene)
                raise


def validate_scene(text):
    scene = json.loads(text, parse_constant=_reject_non_json_number)
    if not isinstance(scene, dict) or scene.get('type') != 'excalidraw' \
            or not isinstance(scene.get('elements'), list):
        raise ValueError('This is not an Excalidraw scene.')


def _reject_non_json_number(value):
    raise ValueError(f'Invalid number in drawing: {value}')
