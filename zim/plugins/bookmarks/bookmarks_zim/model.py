"""Ordering and legacy import rules, independent of GTK and Zim."""

from dataclasses import dataclass
import json


@dataclass(frozen=True)
class Bookmark:
    path: str
    label: str = ''

    @property
    def title(self):
        return self.label or self.path.rsplit(':', 1)[-1]


def load_bookmarks(rows, valid_path):
    bookmarks = []
    seen = set()
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            continue
        path, label = row
        if isinstance(path, str) and path not in seen and valid_path(path):
            bookmarks.append(Bookmark(path, label if isinstance(label, str) else ''))
            seen.add(path)
    return bookmarks


def _decode(value, expected):
    # Zim returns raw INI strings if BookmarksBar has not been enabled this session.
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    return value if isinstance(value, expected) else expected()


def import_bookmarks(existing, legacy, page_exists):
    paths = _decode(legacy.get('bookmarks'), list)
    labels = _decode(legacy.get('bookmarks_names'), dict)
    result = list(existing)
    seen = {bookmark.path for bookmark in existing}
    for path in paths:
        if isinstance(path, str) and path not in seen and page_exists(path):
            label = labels.get(path)
            result.append(Bookmark(path, label if isinstance(label, str) else ''))
            seen.add(path)
    return result


def reorder(bookmarks, source, target, *, after):
    by_path = {bookmark.path: bookmark for bookmark in bookmarks}
    if source == target or source not in by_path or target not in by_path:
        return list(bookmarks)
    reordered = [bookmark for bookmark in bookmarks if bookmark.path != source]
    index = reordered.index(by_path[target]) + int(after)
    reordered.insert(index, by_path[source])
    return reordered


def move_one(bookmarks, path, offset):
    index = next((i for i, bookmark in enumerate(bookmarks) if bookmark.path == path), None)
    if index is None or not 0 <= index + offset < len(bookmarks):
        return list(bookmarks)
    return reorder(bookmarks, path, bookmarks[index + offset].path, after=offset > 0)


def in_namespace(path, namespace):
    return path == namespace or path.startswith(namespace + ':')


def retarget(bookmarks, old, new):
    keep = {bookmark.path for bookmark in bookmarks if not in_namespace(bookmark.path, old)}
    result = []
    for bookmark in bookmarks:
        if not in_namespace(bookmark.path, old):
            result.append(bookmark)
            continue
        path = new + bookmark.path[len(old):]
        if path not in keep:
            result.append(Bookmark(path, bookmark.label))
    return result
