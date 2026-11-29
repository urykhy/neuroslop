import json
import os
import sqlite3
import stat
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from locasticsearch import Locasticsearch

from .compatibility import DEFAULT_CAPS, compatibility, quality, summarize
from .config import inside
from .media import Media
from .names import group_catalog, key, parse, words


EXTENSIONS = frozenset('.mp4 .m4v .webm .mkv .avi .mov .mpg .mpeg .ts .m2ts .ogv .ogg .wmv .flv .asf .3gp .vob'.split())
INDEX = 'video_search'
INDEX_FIELDS = ('video_id', 'filenames', 'title', 'year', 'genre', 'series', 'paths', 'quality')


class Catalog:
    def __init__(self, config):
        self.config = config
        config.data.mkdir(parents=True, exist_ok=True)
        self.database = str(config.data / 'catalog.sqlite3')
        engine = Locasticsearch(database=self.database)
        try:
            with engine.db:
                engine.db.execute('PRAGMA journal_mode=WAL')
                engine.db.executescript('''
                    CREATE TABLE IF NOT EXISTS videos (
                        id TEXT PRIMARY KEY, dev INTEGER NOT NULL, ino INTEGER NOT NULL,
                        path TEXT NOT NULL, aliases TEXT NOT NULL, active INTEGER NOT NULL,
                        size INTEGER NOT NULL, mtime INTEGER NOT NULL,
                        title TEXT NOT NULL, year INTEGER, season INTEGER, episode INTEGER,
                        series TEXT, group_id TEXT, genre TEXT, lookup_key TEXT, episode_end INTEGER, media_info TEXT,
                        UNIQUE(dev, ino)
                    );
                    CREATE INDEX IF NOT EXISTS videos_group ON videos(group_id,active);
                    CREATE INDEX IF NOT EXISTS videos_lookup ON videos(lookup_key,active);
                    CREATE TABLE IF NOT EXISTS state (
                        id TEXT PRIMARY KEY, favorite INTEGER NOT NULL DEFAULT 0,
                        position REAL NOT NULL DEFAULT 0, finished INTEGER NOT NULL DEFAULT 0,
                        watched TEXT
                    );
                    CREATE TABLE IF NOT EXISTS cache (
                        namespace TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
                        PRIMARY KEY(namespace, key)
                    );
                ''')
                columns = {column[1] for column in engine.db.execute('PRAGMA table_info(videos)')}
                if 'episode_end' not in columns:
                    engine.db.execute('ALTER TABLE videos ADD COLUMN episode_end INTEGER')
                if 'media_info' not in columns:
                    engine.db.execute('ALTER TABLE videos ADD COLUMN media_info TEXT')
                fields = tuple(column[1] for column in engine.db.execute('PRAGMA table_info(video_search)'))
                if fields != INDEX_FIELDS:
                    engine.indices.delete(INDEX)
                    engine.indices.create(INDEX, {'mappings': {'properties': dict.fromkeys(INDEX_FIELDS, {'type': 'text'})}})
                    self.reindex(engine.db)
        finally:
            engine.db.close()

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.database, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def scan(self, report=lambda **_: None):
        found = {}
        incomplete = set()
        for root in self.config.roots:
            if not root.is_dir() or root.resolve() != root:
                incomplete.add(root)
                continue
            pending = [(root, frozenset())]
            while pending:
                folder, ancestors = pending.pop()
                try:
                    actual = folder.resolve(strict=True)
                    if not inside(actual, self.config.roots):
                        continue
                    info = actual.stat()
                    identity = info.st_dev, info.st_ino
                    if identity in ancestors:
                        continue
                    with os.scandir(actual) as entries:
                        for entry in entries:
                            alias = folder / entry.name
                            try:
                                target = alias.resolve(strict=True)
                                if not inside(target, self.config.roots):
                                    continue
                                info = target.stat()
                                if stat.S_ISDIR(info.st_mode):
                                    pending.append((alias, ancestors | {identity}))
                                elif stat.S_ISREG(info.st_mode) and (alias.suffix.lower() in EXTENSIONS or target.suffix.lower() in EXTENSIONS):
                                    identity_file = info.st_dev, info.st_ino
                                    item = found.setdefault(identity_file, {'paths': set(), 'aliases': set(), 'info': info})
                                    item['paths'].add(str(target))
                                    item['aliases'].add(str(alias))
                            except (FileNotFoundError, RuntimeError):
                                continue  # Dangling link, disappearing entry, or symlink loop.
                            except OSError:
                                incomplete.add(root)
                except (OSError, RuntimeError):
                    incomplete.add(root)
            report(scanned=len(found))

        # Probe once per physical file, reusing Media's fingerprint cache. Do not
        # hold the catalog write lock while waiting for external processes.
        media = Media(self)

        def probe(entry):
            info = entry['info']
            if not info.st_size:
                return None
            try:
                return summarize(media.probe({'path': min(entry['paths']), 'dev': info.st_dev, 'ino': info.st_ino}))
            except OSError:
                return None

        report(probed=0, probe_total=len(found))
        with ThreadPoolExecutor(max_workers=4) as workers:
            for index, (entry, info) in enumerate(zip(found.values(), workers.map(probe, found.values())), 1):
                entry['media_info'] = json.dumps(info) if info else None
                report(probed=index)

        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = {(row['dev'], row['ino']): dict(row) for row in db.execute('SELECT * FROM videos')}
            items = []
            overrides = {key(name): title.strip() for name, title in (self.config.title_overrides or {}).items()}
            for identity, entry in found.items():
                old = previous.get(identity)
                paths = entry['paths']
                path = old['path'] if old and old['path'] in paths else min(paths, key=lambda p: (Path(p).suffix.lower() not in EXTENSIONS, p.casefold(), p))
                aliases = sorted(entry['aliases'] | {path})
                parse_path = path if Path(path).suffix.lower() in EXTENSIONS else next(a for a in aliases if Path(a).suffix.lower() in EXTENSIONS)
                previous_id = old['id'] if old and (old['active'] or old['path'] == path) else uuid.uuid4().hex
                naming = parse(parse_path, self.config.roots, overrides)
                items.append(dict(naming, id=previous_id, dev=identity[0], ino=identity[1], path=path,
                                  aliases=json.dumps(aliases, ensure_ascii=False), size=entry['info'].st_size,
                                  mtime=entry['info'].st_mtime_ns, media_info=entry['media_info']))
            group_catalog(items, self.config.aliases, self.config.orders)
            for identity, old in previous.items():
                if identity not in found and not any(inside(Path(p), incomplete) for p in json.loads(old['aliases'])):
                    db.execute('UPDATE videos SET active=0 WHERE id=?', (old['id'],))
            for item in items:
                item['lookup_key'] = json.dumps([bool(item['group_id']), key(item['series'] or item['title']), item['year']], ensure_ascii=False)
                old = previous.get((item['dev'], item['ino']))
                same_lookup = old and old['lookup_key'] == item['lookup_key']
                item['genre'] = old['genre'] if same_lookup else None
                if same_lookup and item['year'] is None:
                    item['year'] = old['year']
                if old and old['id'] != item['id']:
                    db.execute('DELETE FROM videos WHERE id=?', (old['id'],))
                    db.execute('DELETE FROM state WHERE id=?', (old['id'],))
                db.execute('''INSERT INTO videos (id,dev,ino,path,aliases,active,size,mtime,title,year,season,episode,
                            series,group_id,genre,lookup_key,episode_end,media_info) VALUES
                            (:id,:dev,:ino,:path,:aliases,1,:size,:mtime,:title,:year,:season,:episode,
                            :series,:group_id,:genre,:lookup_key,:episode_end,:media_info)
                            ON CONFLICT(id) DO UPDATE SET path=excluded.path,aliases=excluded.aliases,active=1,
                            size=excluded.size,mtime=excluded.mtime,title=excluded.title,year=excluded.year,
                            season=excluded.season,episode=excluded.episode,episode_end=excluded.episode_end,
                            series=excluded.series,group_id=excluded.group_id,genre=excluded.genre,lookup_key=excluded.lookup_key,
                            media_info=excluded.media_info''', item)
            self.reindex(db)
        report(scanned=len(found), warnings=[f'Root unavailable or incomplete: {root}' for root in sorted(incomplete)])

    def reindex(self, db):
        # Locasticsearch 0.0.3 builds SQL from user strings; use bound parameters
        # for documents and queries against the FTS5 index its API created.
        db.execute('DELETE FROM video_search')
        def documents():
            sql = 'SELECT id,path,aliases,title,year,genre,series,media_info FROM videos WHERE active=1'
            for video_id, path, aliases, title, year, genre, series, info in db.execute(sql):
                paths = [Path(p) for p in dict.fromkeys([path, *json.loads(aliases)])]
                filenames = ' '.join(key(p.name) for p in paths)
                path_terms = ' '.join(dict.fromkeys(key(part) for p in paths for part in p.parts if part != p.anchor))
                yield video_id, filenames, title, year, genre, series, path_terms, quality(json.loads(info) if info else None)['terms']

        db.executemany('INSERT INTO video_search VALUES (?,?,?,?,?,?,?,?)', documents())

    def list(self, search='', view='all', caps=DEFAULT_CAPS):
        parts = search[:300].split()
        filters = {part.lower() for part in parts if part.lower() in ('transcoding', '-transcoding')}
        if len(filters) > 1:
            return []
        positive = ' '.join(part for part in parts if not part.startswith('-') and part.lower() not in filters)
        excluded = [words(part[1:]) for part in parts if part.startswith('-') and part.lower() not in filters]
        with self.connect() as db:
            sql = '''WITH slots AS (
                       SELECT group_id,season,episode,episode_end,
                              CASE WHEN episode IS NULL THEN id END AS singleton, COUNT(*) AS versions
                       FROM videos WHERE active=1 AND group_id IS NOT NULL
                       GROUP BY group_id,season,episode,episode_end,singleton
                     ), groups AS (SELECT group_id, COUNT(*) AS entries FROM slots GROUP BY group_id)
                     SELECT v.id,v.path,v.title,v.year,v.season,v.episode,v.episode_end,v.series,v.group_id,v.genre,v.media_info,
                            COALESCE(s.favorite,0) AS favorite, COALESCE(s.position,0) AS position,
                            s.watched, COALESCE(s.finished,0) AS finished,
                            COALESCE(groups.entries,0) AS group_size, COALESCE(slots.versions,1) AS variant_count
                     FROM videos v LEFT JOIN state s ON s.id=v.id
                     LEFT JOIN groups ON groups.group_id=v.group_id
                     LEFT JOIN slots ON slots.group_id=v.group_id AND slots.season IS v.season
                       AND slots.episode IS v.episode AND slots.episode_end IS v.episode_end
                       AND slots.singleton IS CASE WHEN v.episode IS NULL THEN v.id END
                     WHERE v.active=1'''
            params = []
            def match_query(tokens):
                return ' AND '.join(f'"{token}"*' for token in tokens[:20])

            if positive:
                tokens = words(positive)
                if not tokens:
                    return []
                sql += ' AND v.id IN (SELECT video_id FROM video_search WHERE video_search MATCH ?)'
                params.append(match_query(tokens))
            if query := ' OR '.join(f'({match_query(tokens)})' for tokens in excluded if tokens):
                sql += ' AND v.id NOT IN (SELECT video_id FROM video_search WHERE video_search MATCH ?)'
                params.append(query)
            sql += {'favorites': ' AND s.favorite=1', 'resume': ' AND s.watched IS NOT NULL AND s.finished=0'}.get(view, '')
            if view in ('series', 'movies'):
                series = 'group_size>=4'
                if self.config.always_series:
                    series += ' OR COALESCE(v.series, \'\') IN (SELECT value FROM json_each(?))'
                    params.append(json.dumps(self.config.always_series, ensure_ascii=False))
                sql += f' AND {"NOT " if view == "movies" else ""}({series})'
            rows = [dict(r) for r in db.execute(sql, params)]
        for row in rows:
            row.update(self.media_badges(row, caps))
        if 'transcoding' in filters:
            rows = [row for row in rows if row['playback'] == 'transcoding']
        elif '-transcoding' in filters:
            rows = [row for row in rows if row['playback'] == 'direct']
        rows.sort(key=self.sort_key)
        if view == 'resume':
            rows.sort(key=lambda r: r['watched'], reverse=True)
        if view not in ('resume', 'favorites'):
            unique = {}
            for row in rows:
                slot = self.slot(row)
                if slot not in unique or self.version_rank(row) > self.version_rank(unique[slot]):
                    unique[slot] = row
            rows = unique.values()
        return [dict(self.public(row), directory=self.catalog_directory(row)) for row in rows]

    @staticmethod
    def video_format(row):
        info = json.loads(row['media_info'] or '{}') or {}
        return info.get('width') or 0, info.get('height') or 0, info.get('codec')

    def version_rank(self, row, preferred_format=None):
        video_format = self.video_format(row)
        width, height, _ = video_format
        return video_format == preferred_format, row['position'] if not row['finished'] else 0, width * height

    @staticmethod
    def media_badges(row, caps, probe=None):
        info = summarize(probe) if probe is not None else json.loads(row['media_info'] or 'null')
        label = quality(info)
        playback, reason = compatibility(info, caps)
        return {'quality': label['label'], 'quality_detail': label['tooltip'],
                'playback': playback, 'playback_detail': reason}

    @staticmethod
    def slot(row):
        if row['group_id'] and row['episode'] is not None:
            return row['group_id'], row['season'], row['episode'], row['episode_end']
        return (row['id'],)

    @staticmethod
    def public(row):
        result = dict(row)
        result['filename'] = Path(result.pop('path')).name
        result.pop('group_id', None)
        result.pop('media_info', None)
        return result

    def sort_key(self, row):
        filename = Path(row['path']).name
        overrides = (self.config.orders or {}).get(row['series'], [])
        rank = overrides.index(filename) if filename in overrides else len(overrides)
        return (key(row['series'] or row['title']), row['group_id'] or '', rank,
                row['season'] or 0, row['episode'] if row['episode'] is not None else -1,
                row['episode_end'] if row['episode_end'] is not None else -1,
                row['year'] or 0, filename.casefold(), row['id'])

    def get(self, video_id):
        with self.connect() as db:
            row = db.execute('''SELECT v.*,COALESCE(s.position,0) AS position,s.watched,
                                COALESCE(s.finished,0) AS finished, COALESCE(s.favorite,0) AS favorite
                                FROM videos v LEFT JOIN state s ON s.id=v.id WHERE v.id=? AND v.active=1''',
                             (video_id,)).fetchone()
        if row is None:
            raise FileNotFoundError('Unknown video')
        return dict(row)

    def playback_group(self, row, caps=DEFAULT_CAPS):
        if not row['group_id']:
            return {'queue': [], 'variants': [], 'next_id': None}
        with self.connect() as db:
            group = [dict(r) for r in db.execute('''SELECT v.*, COALESCE(s.favorite,0) AS favorite,
                            COALESCE(s.position,0) AS position, COALESCE(s.finished,0) AS finished
                     FROM videos v LEFT JOIN state s ON s.id=v.id
                     WHERE v.group_id=? AND v.active=1''', (row['group_id'],))]
        group.sort(key=self.sort_key)
        slots = {}
        for entry in group:
            slots.setdefault(self.slot(entry), []).append(entry)
        current = self.slot(row)
        parent = Path(row['path']).parent
        width, height, codec = self.video_format(row)
        preferred_format = (width, height, codec) if width and height and codec not in (None, '', 'unknown') else None
        queue, next_id, after_current = [], None, False
        for slot, entries in slots.items():
            if slot == current:
                entry = row
                after_current = True
            else:
                entry = max(entries, key=lambda candidate: (
                    *self.version_rank(candidate, preferred_format), Path(candidate['path']).parent == parent))
                if after_current and next_id is None and not self.overlaps(row, entry):
                    next_id = entry['id']
            public = self.public(entry)
            queue.append({k: public[k] for k in ('id', 'title', 'filename', 'season', 'episode', 'episode_end')})
        entries = slots.get(current, [])
        variants = [self.release(entry, caps) for entry in sorted(entries, key=self.version_rank, reverse=True)] if len(entries) > 1 else []
        return {'queue': queue, 'variants': variants, 'next_id': next_id}

    @staticmethod
    def overlaps(a, b):
        if a['season'] != b['season'] or a['episode'] is None or b['episode'] is None:
            return False
        return (a['episode'] <= (b['episode_end'] or b['episode'])
                and b['episode'] <= (a['episode_end'] or a['episode']))

    def relative_source(self, entry):
        path = Path(entry['path'])
        root = max((root for root in self.config.roots if path.is_relative_to(root)), key=lambda r: len(r.parts), default=None)
        return (root.name, str(path.relative_to(root))) if root is not None else ('', path.name)

    def catalog_directory(self, entry):
        root, relative_path = self.relative_source(entry)
        parent = Path(relative_path).parent
        return root if parent == Path('.') else str(parent)

    def release(self, entry, caps):
        root, path = self.relative_source(entry)
        return {'id': entry['id'], 'filename': Path(entry['path']).name, 'source': str(Path(root) / path),
                'favorite': entry['favorite'], **self.media_badges(entry, caps)}

    def favorite(self, video_id, value):
        self.get(video_id)
        with self.connect() as db:
            db.execute('''INSERT INTO state(id,favorite) VALUES (?,?) ON CONFLICT(id)
                          DO UPDATE SET favorite=excluded.favorite''', (video_id, value))

    def progress(self, video_id, position, finished, watched):
        self.get(video_id)
        with self.connect() as db:
            db.execute('''INSERT INTO state(id,position,finished,watched) VALUES (?,?,?,?)
                          ON CONFLICT(id) DO UPDATE SET position=excluded.position,
                          finished=excluded.finished,watched=excluded.watched''', (video_id, position, finished, watched))

    def cached(self, namespace, cache_key):
        with self.connect() as db:
            row = db.execute('SELECT value FROM cache WHERE namespace=? AND key=?', (namespace, cache_key)).fetchone()
        return json.loads(row['value']) if row else None

    def cache(self, namespace, cache_key, value):
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO cache VALUES (?,?,?)', (namespace, cache_key, json.dumps(value)))

    def targets(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute('SELECT lookup_key,series,title,year FROM videos WHERE active=1 GROUP BY lookup_key')]

    def enrich(self, lookup_key, year, genre):
        with self.connect() as db:
            db.execute('''UPDATE videos SET year=COALESCE(year,?),genre=COALESCE(?,genre)
                          WHERE lookup_key=? AND active=1''', (year, genre, lookup_key))
            db.execute('''UPDATE video_search SET year=COALESCE(year,?),genre=COALESCE(?,genre)
                          WHERE video_id IN (SELECT id FROM videos WHERE lookup_key=? AND active=1)''',
                       (year, genre, lookup_key))
