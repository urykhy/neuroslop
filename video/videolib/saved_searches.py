"""Persist named search queries without rewriting unrelated YAML settings."""

import os
import stat
import tempfile
import threading

import yaml
from yaml.nodes import MappingNode, ScalarNode


KEY = 'saved_searches'
MAX_SEARCHES = 50


def search_text(value, label, limit):
    if not isinstance(value, str):
        raise ValueError(f'Saved search {label} must be text.')
    value = value.strip()
    if not value or len(value) > limit or not value.isprintable():
        raise ValueError(f'Saved search {label} must be 1–{limit} printable characters.')
    return value


def validate_searches(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict) or len(raw) > MAX_SEARCHES:
        raise ValueError(f'{KEY} must map up to {MAX_SEARCHES} names to queries.')
    result = {}
    for name, query in raw.items():
        name = search_text(name, 'name', 64)
        if name in result:
            raise ValueError('Saved search names must be unique.')
        result[name] = search_text(query, 'query', 300)
    return result


def load_mapping(text):
    try:
        config = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError('The configuration is not valid YAML.') from exc
    if not isinstance(config, dict):
        raise ValueError('Expected a configuration YAML mapping.')
    return config


def update_yaml(text, before, searches):
    # Replacing only this value preserves comments, quoting, and configuration
    # outside saved_searches. Check equivalence before touching the real file.
    value = yaml.safe_dump(searches, allow_unicode=True, default_flow_style=True, width=1_000_000, sort_keys=False).strip()
    root = yaml.compose(text)
    if not isinstance(root, MappingNode):
        raise ValueError('Expected a configuration YAML mapping.')
    matches = [(k, v) for k, v in root.value if isinstance(k, ScalarNode) and k.value == KEY]
    tokens = list(yaml.scan(text))
    if len(matches) > 1:
        raise ValueError(f'The YAML contains more than one {KEY} setting.')
    if matches:
        key, node = matches[0]
        start, end = node.start_mark.index, node.end_mark.index
        if start < key.end_mark.index:
            raise ValueError(f'{KEY} must be a mapping, not a YAML alias.')
        if start == end:
            value = ' ' + value  # A key with an implicit null directly after its colon.
        elif isinstance(node, MappingNode) and not node.flow_style:
            # Block mapping end marks include following whitespace/comments.
            end = max(token.end_mark.index for token in tokens
                      if start <= token.start_mark.index < token.end_mark.index <= end)
        changed = text[:start] + value + text[end:]
    elif root.flow_style:
        end = root.end_mark.index - 1
        previous = next((token for token in reversed(tokens) if token.start_mark.index < token.end_mark.index <= end), None)
        separator = ', ' if root.value and not isinstance(previous, yaml.tokens.FlowEntryToken) else ' '
        changed = text[:end] + f'{separator}{KEY}: {value}' + text[end:]
    else:
        end = root.end_mark.index
        newline = '\r\n' if '\r\n' in text else '\n'
        prefix = '' if text[:end].endswith('\n') else newline
        changed = text[:end] + f'{prefix}{" " * root.start_mark.column}{KEY}: {value}{newline}' + text[end:]
    after = load_mapping(changed)
    if after.get(KEY) != searches or ({k: v for k, v in before.items() if k != KEY}
                                     != {k: v for k, v in after.items() if k != KEY}):
        raise ValueError(f'Could not update {KEY} without changing other configuration.')
    return changed


def fingerprint(info):
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size


class SavedSearches:
    def __init__(self, filename):
        self.filename = filename
        self.lock = threading.Lock()

    def _read(self):
        with self.filename.open(encoding='utf-8', newline='') as source:
            return source.read(), os.fstat(source.fileno())

    @staticmethod
    def entries(searches):
        return [{'name': name, 'query': query} for name, query in searches.items()]

    def get(self):
        if self.filename is None:
            return {'enabled': False, 'entries': []}
        with self.lock:
            text, _ = self._read()
            return {'enabled': True, 'entries': self.entries(validate_searches(load_mapping(text).get(KEY)))}

    def change(self, action, name, query=None):
        if action not in ('save', 'delete'):
            raise ValueError('Choose save or delete for the saved search.')
        name = search_text(name, 'name', 64)
        with self.lock:
            text, info = self._read()
            config = load_mapping(text)
            searches = validate_searches(config.get(KEY))
            previous = searches.copy()
            if action == 'save':
                searches[name] = search_text(query, 'query', 300)
                validate_searches(searches)
            else:
                searches.pop(name, None)
            if previous != searches:
                self._write(update_yaml(text, config, searches), info)
            return {'enabled': True, 'entries': self.entries(searches)}

    def _write(self, text, info):
        if not os.access(self.filename, os.W_OK):
            raise PermissionError('Configuration is read-only.')
        handle = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.filename.parent, prefix='.saved-searches-', delete=False) as output:
                handle = output.name
                owner = os.fstat(output.fileno())
                if (owner.st_uid, owner.st_gid) != (info.st_uid, info.st_gid):
                    os.fchown(output.fileno(), info.st_uid, info.st_gid)
                os.fchmod(output.fileno(), stat.S_IMODE(info.st_mode))
                output.write(text.encode('utf-8'))
                output.flush()
                os.fsync(output.fileno())
            if fingerprint(self.filename.stat()) != fingerprint(info):
                raise ValueError('The YAML was edited while saving. Please try again.')
            os.replace(handle, self.filename)
        finally:
            if handle is not None:
                try:
                    os.unlink(handle)
                except FileNotFoundError:
                    pass
