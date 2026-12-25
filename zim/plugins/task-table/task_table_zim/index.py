"""Per-notebook snapshots and guarded priority edits."""

from collections import deque
from dataclasses import asdict
import hashlib
import json
import logging
import os
from pathlib import Path as FilePath
import sqlite3
import time
from xml.etree.ElementTree import ParseError

from gi.repository import GLib
from zim.config import XDG_DATA_HOME
from zim.formats import ParseTree
from zim.formats.wiki import Parser
from zim.newfs import FileNotFoundError as ZimFileNotFoundError, FileUnicodeError
from zim.notebook import Path
from zim.notebook.layout import FILE_TYPE_PAGE_SOURCE, decode_filename
from zim.notebook.notebook import NotebookExtension
from zim.signals import SIGNAL_RUN_LAST

from .model import Task, change_priority, from_xml, with_updates


LOG = logging.getLogger(__name__)
EXTRACTION_VERSION = 5  # Reparse older snapshots while preserving row history.


class TaskIndex(NotebookExtension):
    __signals__ = {'tasks-changed': (SIGNAL_RUN_LAST, None, ())}

    def __init__(self, plugin, notebook):
        super().__init__(plugin, notebook)
        self.pending = deque()
        self.discovery = None
        self.idle = None
        self.pages = {}
        self.properties = plugin.notebook_properties(notebook)
        self.legacy_roots = []
        self.unreadable = set()
        self.warning = False
        self.ui = {}
        self.db = self._open_database()
        self._migrate_roots()
        self.roots = self._configured_roots()
        self.connectto(self.properties, 'changed', self._properties_changed)
        self.connectto(notebook, 'stored-page', self._stored)
        self.connectto(notebook, 'moved-page', self._moved)
        self.connectto(notebook, 'deleted-page', self._deleted)
        self.connectto(notebook.index, 'changed', self._index_changed)
        self.refresh()

    def _open_database(self):
        notebook_id = hashlib.sha256(self.notebook.folder.uri.encode()).hexdigest()
        folder = FilePath(XDG_DATA_HOME.path) / 'zim' / 'task-table'
        sql = 'CREATE TABLE IF NOT EXISTS pages (name TEXT PRIMARY KEY, payload TEXT NOT NULL)'
        db = None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(folder / (notebook_id + '.sqlite3'))
            db.execute(sql)
            db.execute('CREATE TABLE IF NOT EXISTS ui (key TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            for key, payload in db.execute('SELECT key, payload FROM ui'):
                try:
                    self.ui[key] = json.loads(payload)
                except ValueError:
                    LOG.warning('Ignoring invalid Task Table setting %s', key)
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_roots'").fetchone():
                self.legacy_roots = [row[0] for row in db.execute('SELECT name FROM project_roots ORDER BY name')]
            for name, payload in db.execute('SELECT name, payload FROM pages'):
                try:
                    filename, stamp, tasks = json.loads(payload)
                    for row in tasks:
                        old_tag = row.pop('section_tag', '')
                        row['section_tags'] = tuple(row.get('section_tags', (old_tag,) if old_tag else ()))
                    self.pages[name] = (filename, stamp, [Task(**row) for row in tasks])
                except (TypeError, ValueError):
                    LOG.warning('Ignoring invalid task snapshot for %s', name)
            return db
        except (OSError, sqlite3.Error):
            LOG.exception('Could not open Task Table history; using an in-memory index')
            self.warning = True
            if db is not None:
                db.close()
            return None

    def save_ui(self, key, value):
        self.ui[key] = value
        if self.db is not None:
            try:
                with self.db:
                    self.db.execute('INSERT OR REPLACE INTO ui VALUES (?, ?)', (key, json.dumps(value, ensure_ascii=False)))
            except sqlite3.Error:
                LOG.exception('Could not save Task Table settings')
                self.warning = True

    def set_priority(self, name, record, ordinal, priority):
        page = self.notebook.get_page(Path(name))
        if self.notebook.readonly or page.readonly:
            raise ValueError('This page is read-only.')
        if page.modified:
            raise ValueError('Save your changes in Zim before editing priority.')
        info = FilePath(page.source_file.path).stat()
        if (self.pages.get(name) is not record or
                record[1] != [info.st_mtime_ns, info.st_size, EXTRACTION_VERSION]):
            raise ValueError('Page changed. Refresh the table and try again.')
        page.check_source_changed()
        original = page.get_parsetree()
        if original is None:
            raise ValueError('Page no longer exists.')
        xml = change_priority(original.tostring(), ordinal, record[2][ordinal], priority)
        edited = ParseTree().fromstring(xml)
        edited.meta.update(original.meta)
        page.set_parsetree(edited)
        try:
            self.notebook.store_page(page)
        except Exception:
            page.set_parsetree(original)
            raise

    def set_star(self, page, key, active):
        stars = self.ui.get('stars', {}).copy()
        keys = set(stars.get(page, ()))
        if active:
            keys.add(key)
        else:
            keys.discard(key)
        if keys:
            stars[page] = sorted(keys)
        else:
            stars.pop(page, None)
        self.save_ui('stars', stars)

    def _move_stars(self, old, new):
        stars = self.ui.get('stars', {}).copy()
        changed = False
        for name in list(stars):
            if name == old or name.startswith(old + ':'):
                keys = stars.pop(name)
                if new is not None:
                    stars[new + name[len(old):]] = keys
                changed = True
        if changed:
            self.save_ui('stars', stars)

    def _configured_roots(self):
        value = self.properties['project_roots']
        names = value.split(',') if value else self.legacy_roots
        roots = []
        for raw in names:
            name = raw.strip().strip(':').replace('_', ' ')
            try:
                Path.assertValidPageName(name)
            except AssertionError:
                continue
            if name not in roots:
                roots.append(name)
        return roots

    def _in_scope(self, name):
        return not self.roots or any(name == root or name.startswith(root + ':') for root in self.roots)

    def visible_pages(self):
        """Keep old snapshots outside the scope without showing or rescanning them."""
        return ((name, record) for name, record in self.pages.items() if self._in_scope(name))

    def _migrate_roots(self):
        if self.legacy_roots and not self.notebook.readonly:
            try:
                if not self.properties['project_roots']:
                    self.properties['project_roots'] = ', '.join(self.legacy_roots)
                    self.notebook.config.write()
                with self.db:
                    self.db.execute('DROP TABLE project_roots')
                self.legacy_roots = []
            except (OSError, sqlite3.Error):
                LOG.exception('Could not migrate project roots to Notebook Properties')

    def _properties_changed(self, _properties):
        roots = self._configured_roots()
        if roots != self.roots:
            self.roots = roots
            self.discovery = None
            self.refresh()
            self.emit('tasks-changed')

    def _index_changed(self, _index):
        self.refresh(discover=False)

    def _persist(self, names):
        if self.db is None:
            return
        try:
            with self.db:
                for name in names:
                    if name not in self.pages:
                        self.db.execute('DELETE FROM pages WHERE name=?', (name,))
                    else:
                        filename, stamp, tasks = self.pages[name]
                        payload = json.dumps([filename, stamp, [asdict(task) for task in tasks]], ensure_ascii=False)
                        self.db.execute('INSERT OR REPLACE INTO pages VALUES (?, ?)', (name, payload))
        except sqlite3.Error:
            LOG.exception('Could not save Task Table history')
            self.warning = True

    def refresh(self, *, discover=True):
        self.pending = deque(item.name for item in self.notebook.pages.walk()
                             if item.hascontent and self._in_scope(item.name))
        queued = set(self.pending)
        # A stale Zim index must not erase history for pages that still exist.
        for name, _record in self.visible_pages():
            if name not in queued:
                self.pending.append(name)
        if discover and self.discovery is None:
            self.unreadable.clear()
            self.discovery = self._discover_sources()
        if self.idle is None:
            self.idle = GLib.idle_add(self._batch)

    def _discover_sources(self):
        """Find saved pages even when Zim's index has not seen their directory."""
        notebook = self.notebook
        layout = notebook.layout
        root = FilePath(notebook.folder.path)

        def on_error(error):
            self.unreadable.add(error.filename or str(root))
            LOG.warning('Could not scan Task Table folder: %s', error)

        for folder, dirs, filenames in os.walk(root, onerror=on_error):
            directory = FilePath(folder)
            dirs[:] = [name for name in dirs if not name.startswith('.') and
                       self._may_contain_roots(decode_filename(str((directory / name).relative_to(root))))]
            yield None  # Give the GTK loop a chance to run even in a tree of empty folders.
            for name in filenames:
                yield None
                if name.startswith('.') or not name.endswith(layout.default_extension):
                    continue
                candidate = directory / name
                relative = str(candidate.relative_to(root))
                if not self._in_scope(decode_filename(relative[:-len(layout.default_extension)])):
                    continue
                try:
                    if not candidate.is_file():
                        continue
                    page, kind = layout.map_filepath(relative)
                except AssertionError:
                    continue  # Not a valid Zim page name.
                except (OSError, UnicodeError, FileUnicodeError, ZimFileNotFoundError) as error:
                    self.unreadable.add(relative)
                    LOG.warning('Could not inspect Task Table source %s: %s', relative, error)
                else:
                    self.unreadable.discard(relative)
                    if kind == FILE_TYPE_PAGE_SOURCE and layout.map_page(page)[0].relpath(notebook.folder) == relative:
                        yield page.name

    def _may_contain_roots(self, name):
        return self._in_scope(name) or any(root.startswith(name + ':') for root in self.roots)

    def _batch(self):
        dirty = set()
        deadline = time.monotonic() + 0.02
        while (self.pending or self.discovery is not None) and time.monotonic() < deadline:
            if self.pending:
                name = self.pending.popleft()
            else:
                try:
                    name = next(self.discovery)
                except StopIteration:
                    self.discovery = None
                    break
            if name is not None and self._scan(name):
                dirty.add(name)
        self._persist(dirty)
        if not self.pending and self.discovery is None:
            self.idle = None
            self.emit('tasks-changed')
        return GLib.SOURCE_CONTINUE if self.idle is not None else GLib.SOURCE_REMOVE

    def _scan(self, name, *, saved=False):
        if not self._in_scope(name):
            return False
        source, _folder = self.notebook.layout.map_page(Path(name))
        filename = source.relpath(self.notebook.folder)
        previous = self.pages.get(name)
        try:
            path = FilePath(source.path)
            info = path.stat()
            stamp = [info.st_mtime_ns, info.st_size, EXTRACTION_VERSION]
            if previous is not None and previous[1] == stamp and not saved:
                return False
            tree = Parser().parse(source.read(), file_input=True)
            tasks = with_updates(previous[2] if previous else None, from_xml(tree.tostring()),
                                 int(time.time()), first_seen_is_new=saved and name not in self.pending)
        except (FileNotFoundError, ZimFileNotFoundError):
            self.unreadable.discard(filename)
            return self.pages.pop(name, None) is not None
        except (OSError, ValueError, FileUnicodeError, ParseError, AssertionError):
            self.unreadable.add(filename)
            LOG.exception('Could not read tasks from %s', name)
            return False
        self.pages[name] = (filename, stamp, tasks)
        self.unreadable.discard(filename)
        return True

    def _stored(self, _notebook, page):
        if self._scan(page.name, saved=True):
            self._persist([page.name])
            self.emit('tasks-changed')

    def _moved(self, _notebook, old, new):
        self._move_stars(old.name, new.name)
        changed = set()
        for name in list(self.pages):
            if name == old.name or name.startswith(old.name + ':'):
                renamed = new.name + name[len(old.name):]
                # Move history first, then re-read the new path for its project and tags.
                _filename, _stamp, tasks = self.pages.pop(name)
                source, _folder = self.notebook.layout.map_page(Path(renamed))
                filename = source.relpath(self.notebook.folder)
                self.pages[renamed] = (filename, None, tasks)
                self._scan(renamed)
                changed.update((name, renamed))
        self._persist(changed)
        self._update_roots(old.name, new.name)

    def _deleted(self, _notebook, path):
        self._move_stars(path.name, None)
        names = [name for name in self.pages if name == path.name or name.startswith(path.name + ':')]
        for name in names:
            self.pages.pop(name)
        self._persist(names)
        self._update_roots(path.name, None)

    def _update_roots(self, old, new):
        roots = []
        for name in self.roots:
            if name == old or name.startswith(old + ':'):
                if new is not None:
                    roots.append(new + name[len(old):])
            else:
                roots.append(name)
        if roots != self.roots and not self.notebook.readonly:
            try:
                self.properties['project_roots'] = ', '.join(roots)
                self.notebook.config.write()
                return
            except OSError:
                LOG.exception('Could not update Task Table project roots')
                self.warning = True
        self.emit('tasks-changed')

    def teardown(self):
        if self.idle is not None:
            GLib.source_remove(self.idle)
            self.idle = None
        if self.db is not None:
            self.db.close()
            self.db = None
