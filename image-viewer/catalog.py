"""Disposable SQLite directory listings and lazy, versioned photo metadata."""

import json
import os
import sqlite3
from contextlib import closing
from concurrent.futures import CancelledError
from typing import NamedTuple

HEADER_ERROR = '{"error":true}'


def location_counts(cache):
    """Count committed GPS records across the cache, not still-unchecked files."""
    path = cache / 'index.db'
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True, timeout=.5)) as db:
        return db.execute('''SELECT latitude IS NOT NULL AND longitude IS NOT NULL AS tagged, place, count(*)
                             FROM photos WHERE gps_known=1 AND details IS NOT ?
                             GROUP BY tagged, place''', (HEADER_ERROR,)).fetchall()


class Metadata(NamedTuple):
    year: int | None = None
    month: int | None = None
    width: int | None = None
    height: int | None = None
    sphere: bool | None = None
    details: str | None = None
    gps_known: bool | None = None
    latitude: float | None = None
    longitude: float | None = None
    place: str | None = None

    @property
    def gps(self):
        if self.latitude is not None and self.longitude is not None:
            return self.latitude, self.longitude


class Catalog:
    # One connection per worker operation. Never hold a write lock while
    # walking an HDD, reading headers or waiting for the UI.
    def __init__(self, cache, formats, cancel, *, background=False, cache_only=False):
        self.cache = cache
        self.formats = formats
        self.cancel = cancel
        self.db = None
        self.metadata = {}
        self.complete = {} if background else None
        self.cache_only = cache_only
        self.pending = {}

    def __enter__(self):
        try:
            if self.cache_only:
                path = (self.cache / 'index.db').absolute()
                self.db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=.5)
                return self
            if not os.path.isdir(self.cache):
                self.cache.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.db = sqlite3.connect(self.cache / 'index.db', timeout=.5)
            self.db.execute('PRAGMA synchronous=NORMAL')
            self.db.executescript('''
                CREATE TABLE IF NOT EXISTS directories (
                    path BLOB PRIMARY KEY, stamp INTEGER, inode TEXT, children TEXT);
                CREATE TABLE IF NOT EXISTS photos (
                    folder BLOB, name BLOB, stamp INTEGER, size INTEGER, inode TEXT,
                    year INTEGER, month INTEGER, width INTEGER, height INTEGER, sphere INTEGER, details TEXT,
                    gps_known INTEGER, latitude REAL, longitude REAL, place TEXT,
                    PRIMARY KEY(folder, name)) WITHOUT ROWID;
            ''')
            columns = {row[1] for row in self.db.execute('PRAGMA table_info(photos)')}
            if 'place' not in columns:
                with self.db:
                    self.db.execute('BEGIN IMMEDIATE')
                    columns = {row[1] for row in self.db.execute('PRAGMA table_info(photos)')}
                    for column in ('details TEXT', 'gps_known INTEGER', 'latitude REAL', 'longitude REAL', 'place TEXT'):
                        if column.split()[0] not in columns:
                            self.db.execute('ALTER TABLE photos ADD COLUMN ' + column)
                    # Previously indexed photos already have coordinates; migrate without opening them.
                    self.db.execute('''UPDATE photos SET gps_known=1,latitude=json_extract(details,'$.gps[0]'),
                        longitude=json_extract(details,'$.gps[1]') WHERE json_valid(details) AND gps_known IS NULL''')
        except (sqlite3.Error, OSError):
            if self.cache_only:
                raise
            self.disable()
        return self

    def disable(self):
        if self.db:
            self.db.close()
            self.db = None

    def __exit__(self, *exc):
        try:
            self.flush()
        finally:
            self.disable()

    def check(self):
        if self.cancel and self.cancel.is_set():
            raise CancelledError()

    def listing(self, folder, refresh, cached, verify, count_only=False):
        key = os.fsencode(folder)
        version = None
        if self.cache_only:
            cached, refresh, verify = True, False, False
        if not cached or refresh:
            stat = folder.stat()
            version = (stat.st_mtime_ns, str(stat.st_ino))
        old = {}
        row = None
        children = None
        if self.db:
            try:
                row = self.db.execute('SELECT stamp,inode,children FROM directories WHERE path=?', (key,)).fetchone()
                if self.cache_only and not row:
                    return (), ()
                if row and (cached or row[:2] == version) and not refresh:
                    children = json.loads(row[2])
                    if not isinstance(children, list) or not all(isinstance(s, str) and s not in ('', '.', '..')
                                                                 and '/' not in s for s in children):
                        raise ValueError('Invalid cached directory')
                    if count_only:
                        total = self.db.execute('SELECT count(*) FROM photos WHERE folder=?', (key,)).fetchone()[0]
                        return total, children
                # Foreground queries never need to fetch the extra EXIF fields.
                if self.complete is not None:
                    # Release the read cursor before a worker can pause at a checkpoint.
                    rows = self.db.execute('''SELECT name,stamp,size,inode,details=?,latitude,longitude,place
                                              FROM photos WHERE folder=?''', (HEADER_ERROR, key)).fetchall()
                else:
                    rows = self.db.execute('''SELECT name,stamp,size,inode,year,month,width,height,sphere,
                                              NULL,gps_known,latitude,longitude,place
                                              FROM photos WHERE folder=?''', (key,))
                for name, stamp, size, inode, *meta in rows:
                    self.check()
                    if not isinstance(name, bytes) or b'/' in name or name in (b'', b'.', b'..'):
                        raise ValueError('Invalid cached filename')
                    item = (folder / os.fsdecode(name), stamp, size, int(inode))
                    old[name] = item
                    if self.complete is not None:
                        if meta[0] is not None:
                            self.complete[item] = bool(meta[0])
                            if meta[1] is not None:
                                self.metadata[item] = Metadata(gps_known=True, latitude=meta[1], longitude=meta[2], place=meta[3])
                    elif any(v is not None for v in meta):
                        self.metadata[item] = Metadata(*meta)
            except (sqlite3.Error, ValueError, TypeError):
                if self.cache_only:
                    raise
                self.disable()
                children = None
        # A rewrite in place need not change its parent directory's mtime.
        # Validate versions once for a metadata search, never on each keystroke.
        if children is not None and verify and not cached:
            for path, stamp, size, inode in old.values():
                self.check()
                try:
                    stat = path.stat()
                    if (stat.st_mtime_ns, stat.st_size, stat.st_ino) == (stamp, size, inode):
                        continue
                except OSError:
                    pass
                children = None
                break
        if children is not None:
            return old.values(), children

        if version is None:
            stat = folder.stat()
            version = (stat.st_mtime_ns, str(stat.st_ino))
        files = {}
        children = []
        with os.scandir(folder) as entries:
            for entry in entries:
                self.check()
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if folder / entry.name != self.cache:
                            children.append(entry.name)
                    elif os.path.splitext(entry.name)[1].lower() in self.formats and entry.is_file():
                        stat = entry.stat()
                        files[os.fsencode(entry.name)] = (folder / entry.name, stat.st_mtime_ns,
                                                         stat.st_size, stat.st_ino)
                except OSError:
                    continue
        if self.db and (row != (*version, json.dumps(children)) or old != files):
            try:
                with self.db:
                    self.db.executemany('DELETE FROM photos WHERE folder=? AND name=?',
                                        ((key, name) for name in old.keys() - files.keys()))
                    self.db.executemany('''INSERT OR REPLACE INTO photos(folder,name,stamp,size,inode)
                                           VALUES (?,?,?,?,?)''',
                                        ((key, name, it[1], it[2], str(it[3])) for name, it in files.items()
                                         if old.get(name) != it))
                    self.db.execute('INSERT OR REPLACE INTO directories VALUES (?,?,?,?)',
                                    (key, *version, json.dumps(children)))
            except sqlite3.Error:
                self.disable()
        return (len(files) if count_only else files.values()), children

    def listings(self, root, recursive=True, refresh=False, cached=False, verify=False, count_only=False):
        pending = [root]
        while pending:
            self.check()
            folder = pending.pop()
            try:
                files, children = self.listing(folder, refresh, cached, verify, count_only)
            except OSError:
                if folder == root:
                    raise
                continue
            if recursive:
                pending.extend(folder / name for name in reversed(children))
            yield folder, files

    def files(self, root, recursive=True, refresh=False, cached=False, verify=False):
        for _, files in self.listings(root, recursive, refresh, cached, verify):
            for item in files:
                self.check()
                yield item

    def remember(self, item, **values):
        meta = self.metadata.get(item, Metadata())._replace(**values)
        self.metadata[item] = meta
        self.pending[item] = meta
        if len(self.pending) >= 128:
            self.flush()

    def relocate(self, item, dest):
        """Keep header reads across same-filesystem moves, never across replacements."""
        if not self.db:
            return
        path, stamp, size, inode = item
        source = (os.fsencode(path.parent), os.fsencode(path.name), stamp, size, str(inode))
        try:
            if dest:
                stat = dest.stat()
                if (stat.st_mtime_ns, stat.st_size, stat.st_ino) != item[1:]:
                    return
            with self.db:
                if dest:
                    self.db.execute('''UPDATE OR REPLACE photos SET folder=?,name=?
                        WHERE folder=? AND name=? AND stamp=? AND size=? AND inode=?''',
                        (os.fsencode(dest.parent), os.fsencode(dest.name), *source))
                else:
                    self.db.execute('''DELETE FROM photos WHERE folder=? AND name=?
                        AND stamp=? AND size=? AND inode=?''', source)
        except (sqlite3.Error, OSError):
            self.disable()

    def flush(self):
        if self.db and self.pending:
            try:
                with self.db:
                    self.db.executemany('''UPDATE photos SET year=coalesce(?,year),month=coalesce(?,month),
                        width=coalesce(?,width),height=coalesce(?,height),sphere=coalesce(?,sphere),
                        details=coalesce(?,details),gps_known=coalesce(?,gps_known),
                        latitude=coalesce(?,latitude),longitude=coalesce(?,longitude),place=coalesce(?,place)
                        WHERE folder=? AND name=? AND stamp=? AND size=? AND inode=?''',
                        ((*meta, os.fsencode(p.parent), os.fsencode(p.name), stamp, size, str(inode))
                         for (p, stamp, size, inode), meta in self.pending.items()))
            except sqlite3.Error:
                self.disable()
        self.pending.clear()
