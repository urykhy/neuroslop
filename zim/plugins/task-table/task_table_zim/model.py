"""Task extraction and row-level timestamps, independent of GTK."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import PurePath
from unicodedata import normalize
from xml.etree import ElementTree


STATUSES = {
    'unchecked-box': 'Open', 'checked-box': 'Done', 'xchecked-box': 'Cancelled',
    'migrated-box': 'Migrated', 'transmigrated-box': 'Transferred',
}
LISTS = {'ul', 'ol'}


def caseless(text):
    return normalize('NFC', normalize('NFD', text).casefold())


@dataclass(frozen=True)
class Task:
    title: str
    status: str
    parent: int | None
    comments: tuple
    fingerprint: str
    updated: int | None = None
    section_tags: tuple[str, ...] = ()


def project_and_tags(filename, roots=()):
    path = PurePath(filename)
    parts = (*path.parts[:-1], path.stem)
    for root in sorted((PurePath(root) for root in roots), key=lambda root: len(root.parts), reverse=True):
        if parts[:len(root.parts)] == root.parts and root.parts:
            relative = parts[len(root.parts):]
            return (relative[0], tuple(dict.fromkeys(relative[1:]))) if relative else ('', ())
    folders = path.parts[:-1]
    project = folders[min(len(folders) - 1, 1)] if folders else ''
    return project, tuple(dict.fromkeys((*folders[2:], path.stem)))


def _text(item):
    return ''.join(item.itertext()).strip()


def _markup(item):
    # Include formatting and links in change tracking, but not unrelated tail text.
    return (item.tag, sorted(item.attrib.items()), item.text,
            [(_markup(child), child.tail) for child in item])


def extract_tasks(root):
    """Use Zim's list tree; ordinals align with checkbox lines in its editor."""
    rows = []
    headings = []

    def scan_list(node, depth, stack):
        for item in node:
            if item.tag in LISTS:
                scan_list(item, depth + 1, stack)
            elif item.tag == 'li':
                while stack and stack[-1][0] > depth:
                    stack.pop()
                status = STATUSES.get(item.get('bullet'))
                if status is not None:
                    if stack and stack[-1][0] == depth:
                        stack.pop()
                    parent = stack[-1][1] if stack else None
                    stack.append((depth, len(rows)))
                    rows.append((_text(item), status, parent, [], [_markup(item)],
                                 tuple(title for _, title in headings if title)))
                elif stack:
                    owner_depth, index = stack[-1]
                    rows[index][3].append('  ' * max(0, depth - owner_depth - 1) + _text(item))
                    rows[index][4].append((depth - owner_depth, _markup(item)))

    def scan_blocks(block):
        stack = []
        for node in block:
            if node.tag in LISTS:
                scan_list(node, int(node.get('indent', '0')), stack)
            else:
                stack.clear()
                if node.tag == 'h':
                    level = int(node.get('level', '1'))
                    while headings and headings[-1][0] >= level:
                        headings.pop()
                    title = _text(node)
                    if any(char != '=' and not char.isspace() for char in title):
                        headings.append((level, title))
                elif node.tag in ('p', 'div'):
                    scan_blocks(node)
            if node.tail and node.tail.strip():
                stack.clear()

    scan_blocks(root)
    return [Task(title, status, parent, tuple(comments),
                 sha256(repr(markup).encode('utf-8')).hexdigest(), section_tags=tags)
            for title, status, parent, comments, markup, tags in rows]


def from_xml(xml):
    return extract_tasks(ElementTree.fromstring(xml))


def with_updates(old, new, now, *, first_seen_is_new=False):
    if old is None:
        return [replace(task, updated=now if first_seen_is_new else None) for task in new]
    if [task.fingerprint for task in old] == [task.fingerprint for task in new]:
        return [replace(task, updated=previous.updated) for task, previous in zip(new, old)]

    dates = defaultdict(list)
    for task in old:
        dates[task.fingerprint].append(task.updated)
    counts = Counter(task.fingerprint for task in new)

    def updated(task):
        previous = dates.get(task.fingerprint)
        if previous is None:
            return now
        if len(previous) == counts[task.fingerprint] and len(set(previous)) == 1:
            return previous[0]
        # Ambiguous duplicates: don't assign another row's date to this one.
        return None

    return [replace(task, updated=updated(task)) for task in new]
