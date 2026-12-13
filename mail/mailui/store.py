import json
import logging
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from .message import fingerprint, parse, thread_ids
from .morphology import russian_index_text
from .previews import searchable_attachment_text
from .search import search_filter


RETENTION_LOG = logging.getLogger('mailui.retention')
MESSAGE_FIELDS = ('subject', 'sender', 'recipients', 'body')
INDEX_FIELDS = (*MESSAGE_FIELDS, 'pdf_text', 'attachment_text')
INDEX_COLUMNS = ', '.join(INDEX_FIELDS)
INSERT_INDEX = f'INSERT INTO mail_index(rowid, {INDEX_COLUMNS}) VALUES (?,?,?,?,?,?,?)'
INSERT_RUSSIAN = f'INSERT INTO mail_index_ru(rowid, {INDEX_COLUMNS}) VALUES (?,?,?,?,?,?,?)'


class Store:
    def __init__(self, settings):
        self.settings = settings
        imap = settings.imap
        self.imap_account = json.dumps([imap['host'].lower(), imap['port'], imap['username']])
        self.path = Path(settings.database)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        with closing(self._connect()) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
              CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, digest TEXT NOT NULL UNIQUE, raw BLOB NOT NULL,
                subject TEXT NOT NULL, sender TEXT NOT NULL, recipients TEXT NOT NULL,
                body TEXT NOT NULL, html TEXT NOT NULL, starred INTEGER NOT NULL DEFAULT 0,
                is_read INTEGER NOT NULL DEFAULT 0, labels TEXT NOT NULL DEFAULT '[]', trashed_at REAL,
                thread_ids TEXT NOT NULL DEFAULT '[]'
              );
              CREATE TABLE IF NOT EXISTS memberships (
                message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                kind TEXT NOT NULL, folder TEXT NOT NULL, arrival REAL NOT NULL,
                PRIMARY KEY (message_id, kind, folder)
              );
              CREATE INDEX IF NOT EXISTS by_folder ON memberships (kind, folder, arrival DESC);
              CREATE TABLE IF NOT EXISTS seen (
                folder TEXT NOT NULL, validity INTEGER NOT NULL, uid INTEGER NOT NULL,
                PRIMARY KEY (folder, validity, uid)
              );
              CREATE TABLE IF NOT EXISTS imap_messages (
                account TEXT NOT NULL, folder TEXT NOT NULL, validity INTEGER NOT NULL, uid INTEGER NOT NULL,
                message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL, pending_read INTEGER,
                PRIMARY KEY (account, folder, validity, uid)
              );
              CREATE INDEX IF NOT EXISTS imap_by_message ON imap_messages (message_id);
              CREATE INDEX IF NOT EXISTS imap_pending ON imap_messages (account, folder) WHERE pending_read IS NOT NULL;
              CREATE TABLE IF NOT EXISTS pruned (
                digest TEXT NOT NULL, folder TEXT NOT NULL, PRIMARY KEY (digest, folder)
              );
              CREATE TABLE IF NOT EXISTS discarded (digest TEXT PRIMARY KEY);
              CREATE TABLE IF NOT EXISTS attachments (
                message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                ordinal INTEGER NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL,
                ocr_state TEXT NOT NULL, pdf_text TEXT NOT NULL DEFAULT '', size_bytes INTEGER,
                PRIMARY KEY (message_id, ordinal)
              );
            ''')
            if not any(row['name'] == 'size_bytes' for row in db.execute('PRAGMA table_info(attachments)')):
                db.execute('ALTER TABLE attachments ADD COLUMN size_bytes INTEGER')
                db.commit()
            self._setup_search_indexes(db)
            self._setup_threads(db)

    @staticmethod
    def _setup_threads(db):
        if any(row['name'] == 'thread_ids' for row in db.execute('PRAGMA table_info(messages)')):
            return
        with db:
            db.execute('BEGIN IMMEDIATE')
            if not any(row['name'] == 'thread_ids' for row in db.execute('PRAGMA table_info(messages)')):
                db.execute("ALTER TABLE messages ADD COLUMN thread_ids TEXT NOT NULL DEFAULT '[]'")
                rows = db.execute('SELECT id, raw FROM messages')
                db.executemany('UPDATE messages SET thread_ids=? WHERE id=?',
                               ((json.dumps(thread_ids(raw)), mid) for mid, raw in rows))

    @staticmethod
    def _register_threads(db):
        # Connect messages sharing a Message-ID or a reply reference, including
        # replies to a common ancestor that isn't in the local database.
        parents = {}
        owners = {}

        def root(mid):
            while mid != parents[mid]:
                parents[mid] = parents[parents[mid]]
                mid = parents[mid]
            return mid

        for mid, links in db.execute('SELECT id, thread_ids FROM messages ORDER BY id'):
            parents[mid] = mid
            for link in json.loads(links):
                first, second = sorted((root(mid), root(owners.setdefault(link, mid))))
                parents[second] = first
        groups = {mid: root(mid) for mid in parents}
        db.create_function('mail_thread', 1, groups.get, deterministic=True)
        return groups

    @staticmethod
    def _setup_search_indexes(db):
        # FTS5 tables don't support ADD COLUMN. Replace both indexes atomically,
        # keeping the already extracted PDF text in each message's original row.
        with db:
            db.execute('BEGIN IMMEDIATE')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(mail_index)')}
            legacy = bool(columns) and 'attachment_text' not in columns
            if legacy:
                db.execute('ALTER TABLE mail_index RENAME TO mail_index_legacy')
                db.execute('DROP TABLE IF EXISTS mail_index_ru')
            db.execute(f'CREATE VIRTUAL TABLE IF NOT EXISTS mail_index USING fts5({INDEX_COLUMNS})')
            if legacy:
                rows = db.execute('''SELECT i.rowid, i.subject, i.sender, i.recipients, i.body, i.pdf_text, m.raw
                                     FROM mail_index_legacy i JOIN messages m ON m.id=i.rowid''')
                for mid, *values, raw in rows:
                    _, attachments = parse(raw)
                    db.execute(INSERT_INDEX, (mid, *values, searchable_attachment_text(attachments)))
                db.execute('DROP TABLE mail_index_legacy')
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mail_index_ru'").fetchone():
                db.execute(f'CREATE VIRTUAL TABLE mail_index_ru USING fts5({INDEX_COLUMNS}, detail=column)')
                rows = db.execute(f'SELECT rowid, {INDEX_COLUMNS} FROM mail_index')
                db.executemany(INSERT_RUSSIAN, ((mid, *map(russian_index_text, values)) for mid, *values in rows))

    def _connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def transaction(self, write=False):
        db = self._connect()
        try:
            db.create_function('mail_sort_key', 1, str.casefold, deterministic=True)
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _insert(self, db, raw, digest):
        fields, attachments = parse(raw)
        inserted = db.execute('''INSERT INTO messages
            (digest, raw, subject, sender, recipients, body, html, thread_ids) VALUES (?,?,?,?,?,?,?,?)''',
            (digest, raw, *(fields[f] for f in (*MESSAGE_FIELDS, 'html')), json.dumps(thread_ids(raw))))
        mid = inserted.lastrowid
        values = (*(fields[f] for f in MESSAGE_FIELDS), '', searchable_attachment_text(attachments))
        db.execute(INSERT_INDEX, (mid, *values))
        db.execute(INSERT_RUSSIAN, (mid, *map(russian_index_text, values)))
        db.executemany('INSERT INTO attachments(message_id,ordinal,name,mime,ocr_state,size_bytes) VALUES (?,?,?,?,?,?)',
                       ((mid, i, a.name, a.mime, 'pending' if a.pdf else 'none', len(a.data))
                        for i, a in enumerate(attachments)))
        return mid

    def missing(self, folder, validity, uids):
        with self.transaction() as db:
            if self.settings.update_read_status:
                # Re-fetch legacy UIDs in the poll window to link their payloads to local messages.
                seen = {r[0] for r in db.execute('SELECT uid FROM imap_messages WHERE account=? AND folder=? AND validity=?',
                                                 (self.imap_account, folder, validity))}
            else:
                seen = {r[0] for r in db.execute('SELECT uid FROM seen WHERE folder=? AND validity=?', (folder, validity))}
        return [uid for uid in uids if uid not in seen]

    def ingest(self, folder, validity, batch):
        if not batch:
            return
        with self.transaction(write=True) as db:
            for uid, raw, arrival in batch:
                new_uid = db.execute('INSERT OR IGNORE INTO seen VALUES (?,?,?)', (folder, validity, uid)).rowcount
                digest = fingerprint(raw)
                existing = db.execute('SELECT id, trashed_at FROM messages WHERE digest=?', (digest,)).fetchone()
                mid = existing['id'] if existing else None
                if new_uid and (not existing or existing['trashed_at'] is None) and not db.execute(
                        'SELECT 1 FROM discarded WHERE digest=? UNION ALL SELECT 1 FROM pruned WHERE digest=? AND folder=?',
                        (digest, digest, folder)).fetchone():
                    mid = mid if existing else self._insert(db, raw, digest)
                    db.execute("INSERT OR IGNORE INTO memberships VALUES (?, 'received', ?, ?)", (mid, folder, arrival))
                elif not db.execute("SELECT 1 FROM memberships WHERE message_id=? AND kind='received' AND folder=?",
                                    (mid, folder)).fetchone():
                    mid = None
                db.execute('''INSERT OR IGNORE INTO imap_messages (account, folder, validity, uid, message_id)
                              VALUES (?,?,?,?,?)''', (self.imap_account, folder, validity, uid, mid))
            self._trim(db)

    def pending_imap_reads(self, folder):
        with self.transaction() as db:
            return [tuple(row) for row in db.execute('''SELECT validity, uid, pending_read FROM imap_messages
                WHERE account=? AND folder=? AND pending_read IS NOT NULL AND message_id IS NOT NULL''',
                (self.imap_account, folder))]

    def finish_imap_reads(self, folder, updates):
        with self.transaction(write=True) as db:
            # Keep any newer change that arrived while the IMAP request was in flight.
            db.executemany('''UPDATE imap_messages SET pending_read=NULL
                WHERE account=? AND folder=? AND validity=? AND uid=? AND pending_read=?''',
                ((self.imap_account, folder, *update) for update in updates))

    def add_sent(self, raw, sent_at=None):
        with self.transaction(write=True) as db:
            digest = fingerprint(raw)
            existing = db.execute('SELECT id FROM messages WHERE digest=?', (digest,)).fetchone()
            mid = existing['id'] if existing else self._insert(db, raw, digest)
            db.execute("INSERT OR IGNORE INTO memberships VALUES (?, 'sent', '', ?)", (mid, time.time() if sent_at is None else sent_at))
            db.execute('UPDATE messages SET is_read=1 WHERE id=?', (mid,))
            self._trim(db)
            return mid

    def _evictions(self, db):
        return list(db.execute('''WITH ranked AS (
          SELECT x.*, m.digest, ROW_NUMBER() OVER (PARTITION BY x.kind, x.folder
           ORDER BY x.arrival DESC, x.message_id DESC) AS position
          FROM memberships x JOIN messages m ON m.id=x.message_id
          WHERE m.trashed_at IS NULL AND m.starred=0
        ), global_ranked AS (
          SELECT message_id FROM ranked WHERE kind='received' AND position<=?
          GROUP BY message_id ORDER BY MAX(arrival) DESC, message_id DESC LIMIT -1 OFFSET ?
        ) SELECT message_id, kind, folder, digest FROM ranked WHERE
           (kind='sent' AND position>?) OR (kind='received' AND
            (position>? OR message_id IN (SELECT message_id FROM global_ranked)))''',
            (self.settings.folder_limit, self.settings.global_limit, self.settings.sent_limit, self.settings.folder_limit)))

    def _remove(self, db, mid):
        db.execute('DELETE FROM mail_index WHERE rowid=?', (mid,))
        db.execute('DELETE FROM mail_index_ru WHERE rowid=?', (mid,))
        db.execute('DELETE FROM messages WHERE id=?', (mid,))

    def _trim(self, db):
        evictions = self._evictions(db)
        for mid, kind, folder, digest in evictions:
            if kind == 'received':
                db.execute('INSERT OR IGNORE INTO pruned VALUES (?,?)', (digest, folder))
            db.execute('DELETE FROM memberships WHERE message_id=? AND kind=? AND folder=?', (mid, kind, folder))
        orphaned = db.execute('''SELECT id FROM messages m WHERE trashed_at IS NULL
                                AND NOT EXISTS(SELECT 1 FROM memberships WHERE message_id=m.id)''').fetchall()
        for row in orphaned:
            self._remove(db, row[0])
        if evictions:
            RETENTION_LOG.info('Retention pruned %d folder memberships and removed %d messages', len(evictions), len(orphaned))

    def maintain(self, now=None):
        now = time.time() if now is None else now
        with self.transaction(write=True) as db:
            expired = db.execute('SELECT id,digest FROM messages WHERE trashed_at<=?',
                                 (now - self.settings.trash_days * 86400,)).fetchall()
            for mid, digest in expired:
                db.execute('INSERT OR IGNORE INTO discarded VALUES (?)', (digest,))
                self._remove(db, mid)
            self._trim(db)
        if expired:
            RETENTION_LOG.info('Trash expiry purged %d messages', len(expired))

    def change(self, mid, change):
        with self.transaction(write=True) as db:
            row = db.execute('SELECT trashed_at, labels FROM messages WHERE id=?', (mid,)).fetchone()
            if row is None:
                raise LookupError('Message is no longer available')
            action = change.get('action')
            if action == 'restore':
                if row['trashed_at'] is None:
                    return {'auto_starred': False}
                db.execute('UPDATE messages SET trashed_at=NULL WHERE id=?', (mid,))
                auto = any(r['message_id'] == mid for r in self._evictions(db))
                if auto:
                    db.execute('UPDATE messages SET starred=1 WHERE id=?', (mid,))
                self._trim(db)
                return {'auto_starred': auto}
            if action == 'delete':
                db.execute('UPDATE messages SET trashed_at=? WHERE id=? AND trashed_at IS NULL', (time.time(), mid))
            elif row['trashed_at'] is not None:
                raise ValueError('Restore the message before changing it')
            elif action in ('star', 'read'):
                value = change.get('value')
                if type(value) is not bool:
                    raise ValueError('Expected a boolean state')
                column = 'starred' if action == 'star' else 'is_read'
                db.execute(f'UPDATE messages SET {column}=? WHERE id=?', (value, mid))
                if action == 'read':
                    pending = value if self.settings.update_read_status else None
                    db.execute('''UPDATE imap_messages SET pending_read=?
                                  WHERE account=? AND message_id=? AND pending_read IS NOT ?''',
                               (pending, self.imap_account, mid, pending))
                if action == 'star' and not value:
                    self._trim(db)
            elif action == 'labels':
                labels = change.get('value')
                if not isinstance(labels, list) or not all(label in self.settings.labels for label in labels):
                    raise ValueError('Labels must be configured in YAML')
                labels = list(dict.fromkeys(labels))
                added = bool(set(labels).difference(json.loads(row['labels'])))
                db.execute('UPDATE messages SET labels=?, starred=CASE WHEN ? THEN 1 ELSE starred END WHERE id=?',
                           (json.dumps(labels), added, mid))
            else:
                raise ValueError('Unknown message action')
            return {}

    @staticmethod
    def _row(row):
        record = dict(row)
        record['labels'] = json.loads(record['labels'])
        return record

    def storage_stats(self):
        searches = self.settings.searches()
        keys = ('message_count', 'message_bytes', 'attachment_count', 'attachment_bytes')

        def empty():
            return dict.fromkeys(keys, 0)

        groups = {name: empty() for name in ('all', 'starred', 'unstarred', 'trash')}
        labels = {label: empty() for label in self.settings.labels}
        saved = {name: empty() for name in searches}
        sizes = {}
        legacy = []

        def add(target, values):
            for key, value in zip(keys, values):
                target[key] += value

        with self.transaction() as db:
            rows = db.execute('''SELECT m.id, length(m.raw) AS raw_bytes, m.starred, m.trashed_at, m.labels,
                COUNT(a.ordinal) AS files, COUNT(a.size_bytes) AS sized, COALESCE(SUM(a.size_bytes),0) AS file_bytes
                FROM messages m LEFT JOIN attachments a ON a.message_id=m.id GROUP BY m.id''')
            for row in rows:
                file_bytes = row['file_bytes']
                if row['files'] != row['sized']:
                    # Existing databases can fill missing sizes lazily, without reparsing during startup.
                    raw = db.execute('SELECT raw FROM messages WHERE id=?', (row['id'],)).fetchone()[0]
                    _, files = parse(raw)
                    file_bytes = sum(len(file.data) for file in files)
                    legacy.extend((len(file.data), row['id'], ordinal) for ordinal, file in enumerate(files))
                values = (1, row['raw_bytes'], row['files'], file_bytes)
                add(groups['all'], values)
                if row['trashed_at'] is not None:
                    add(groups['trash'], values)
                    continue
                sizes[row['id']] = values
                add(groups['starred' if row['starred'] else 'unstarred'], values)
                for label in dict.fromkeys(json.loads(row['labels'])):
                    add(labels.setdefault(label, empty()), values)
            for name, query in searches.items():
                predicate, params = search_filter(query)
                for (mid,) in db.execute(f'SELECT m.id FROM messages m WHERE m.trashed_at IS NULL AND ({predicate})', params):
                    add(saved[name], sizes[mid])
        if legacy:
            with self.transaction(write=True) as db:
                db.executemany('UPDATE attachments SET size_bytes=? WHERE message_id=? AND ordinal=? AND size_bytes IS NULL',
                               legacy)
        return {**groups, 'labels': labels, 'search_folders': saved}

    def folders(self):
        return list(self.sidebar_counts()['folders'])

    def sidebar_counts(self):
        with self.transaction() as db:
            local = dict(db.execute('''SELECT x.folder, COUNT(DISTINCT CASE WHEN m.is_read=0 THEN m.id END)
                FROM memberships x JOIN messages m ON m.id=x.message_id
                WHERE x.kind='received' AND m.trashed_at IS NULL GROUP BY x.folder ORDER BY x.folder''').fetchall())
            unread = db.execute('''SELECT COUNT(*) FROM messages m WHERE m.is_read=0 AND m.trashed_at IS NULL
                AND EXISTS (SELECT 1 FROM memberships x WHERE x.message_id=m.id)''').fetchone()[0]
        return {'all': unread, 'folders': {**dict.fromkeys(self.settings.folders, 0), **local}}

    def list(self, view='all', name='', query='', limit=100, offset=0, order='desc', sort_by='date'):
        return self._messages(view, name, query, limit, offset, order, sort_by)[0]

    def page(self, **options):
        return self._messages(with_total=True, **options)

    def _messages(self, view='all', name='', query='', limit=100, offset=0, order='desc', sort_by='date', *,
                  with_total=False, threaded=False):
        if order not in ('asc', 'desc'):
            raise ValueError('Sort order must be asc or desc')
        columns = {'date': 'date', 'star': 'm.starred', 'subject': 'mail_sort_key(m.subject)',
                   'from': 'mail_sort_key(m.sender)'}
        if not isinstance(sort_by, str) or sort_by not in columns:
            raise ValueError('Sort column must be star, subject, from, or date')
        direction = 'ASC' if order == 'asc' else 'DESC'
        ties = f'm.id {direction}' if sort_by == 'date' else 'date DESC, m.id DESC'
        ordering = f'{columns[sort_by]} {direction}, {ties}'
        visibility = 'm.trashed_at IS NOT NULL' if view == 'trash' else 'm.trashed_at IS NULL'
        where = [visibility]
        parameters = []
        date = 'COALESCE(MAX(CASE WHEN x.kind=\'received\' THEN x.arrival END),MAX(x.arrival))'
        if view == 'folder':
            where.append("x.kind='received' AND x.folder=?")
            parameters.append(name)
        elif view == 'sent':
            where.append("x.kind='sent'")
        elif view == 'label':
            where.append('EXISTS(SELECT 1 FROM json_each(m.labels) WHERE value=?)')
            parameters.append(name)
        elif view == 'starred':
            where.append('m.starred=1')
        elif view not in ('all', 'trash', 'search'):
            raise ValueError('Unknown view')
        if query.strip():
            predicate, params = search_filter(query)
            if predicate == '0':
                return [], 0
            where.append(predicate)
            parameters.extend(params)
        source = f"FROM messages m JOIN memberships x ON x.message_id=m.id WHERE {' AND '.join(where)}"
        count_column = ', COUNT(*) OVER () AS page_total' if with_total else ''
        total = 0
        with self.transaction() as db:
            if threaded:
                self._register_threads(db)
                sql = f'''WITH candidates AS (
                    SELECT m.id,m.subject,m.sender,m.recipients,m.starred,m.is_read,m.labels,
                           {date} AS date, mail_thread(m.id) AS thread_id {source} GROUP BY m.id
                ), activity AS (
                    SELECT thread_id, MAX(date) AS latest FROM (
                        SELECT mail_thread(m.id) AS thread_id, {date} AS date
                        FROM messages m JOIN memberships x ON x.message_id=m.id WHERE {visibility} GROUP BY m.id
                    ) GROUP BY thread_id
                ), ranked AS (
                    SELECT *, ROW_NUMBER() OVER (PARTITION BY thread_id ORDER BY date, id) AS position,
                           COUNT(*) OVER (PARTITION BY thread_id) AS thread_count,
                           MIN(is_read) OVER (PARTITION BY thread_id) AS thread_is_read FROM candidates
                ) SELECT m.id,m.subject,m.sender,m.recipients,m.starred,m.is_read,m.labels,
                         m.thread_id,m.thread_count,m.thread_is_read,a.latest AS date{count_column}
                  FROM ranked m JOIN activity a USING(thread_id)
                  WHERE m.position=1 ORDER BY {ordering} LIMIT ? OFFSET ?'''
            else:
                sql = f'''SELECT m.id,m.subject,m.sender,m.recipients,m.starred,m.is_read,m.labels,
                    {date} AS date{count_column} {source}
                    GROUP BY m.id ORDER BY {ordering} LIMIT ? OFFSET ?'''
            rows = db.execute(sql, (*parameters, limit, offset)).fetchall()
            if with_total:
                if rows:
                    total = rows[0]['page_total']
                elif offset or not limit:
                    # A page that disappeared after retention/delete has no row carrying the count.
                    counted = 'mail_thread(m.id)' if threaded else 'm.id'
                    total = db.execute(f'SELECT COUNT(DISTINCT {counted}) {source}', parameters).fetchone()[0]
        records = [self._row(row) for row in rows]
        if with_total:
            for record in records:
                del record['page_total']
        return records, total

    def thread_members(self, mid):
        with self.transaction() as db:
            groups = self._register_threads(db)
            if mid not in groups:
                raise LookupError('Message is no longer available')
            return [dict(row) for row in db.execute('''SELECT m.id,m.subject,m.sender,m.is_read,
                COALESCE(MAX(CASE WHEN x.kind='received' THEN x.arrival END),MAX(x.arrival)) AS date
                FROM messages m JOIN memberships x ON x.message_id=m.id WHERE mail_thread(m.id)=?
                AND (m.trashed_at IS NULL)=(SELECT trashed_at IS NULL FROM messages WHERE id=?)
                GROUP BY m.id ORDER BY date,m.id''', (groups[mid], mid))]

    def detail(self, mid):
        with self.transaction() as db:
            row = db.execute('''SELECT id,subject,sender,recipients,body,html,starred,is_read,labels,trashed_at,
                COALESCE(MAX(CASE WHEN x.kind='received' THEN x.arrival END), MAX(x.arrival)) AS date
                FROM messages m JOIN memberships x ON x.message_id=m.id WHERE m.id=? GROUP BY m.id''', (mid,)).fetchone()
            if not row:
                raise LookupError('Message is no longer available')
            record = self._row(row)
            record['attachments'] = [dict(a) for a in db.execute('''SELECT ordinal,name,mime,ocr_state
                FROM attachments WHERE message_id=? ORDER BY ordinal''', (mid,))]
            return record

    def raw(self, mid):
        with self.transaction() as db:
            row = db.execute('SELECT raw FROM messages WHERE id=?', (mid,)).fetchone()
            if not row:
                raise LookupError('Message is no longer available')
            return row['raw']

    def next_ocr(self):
        with self.transaction() as db:
            return db.execute('''SELECT a.message_id, a.ordinal FROM attachments a JOIN messages m ON m.id=a.message_id
                WHERE a.ocr_state='pending' AND m.trashed_at IS NULL ORDER BY a.message_id,a.ordinal LIMIT 1''').fetchone()

    def finish_ocr(self, mid, ordinal, text, error=False):
        with self.transaction(write=True) as db:
            if not db.execute('UPDATE attachments SET ocr_state=?, pdf_text=? WHERE message_id=? AND ordinal=?',
                              ('failed' if error else 'done', text, mid, ordinal)).rowcount:
                return
            pdf_text, = db.execute('''SELECT COALESCE(group_concat(pdf_text, char(10)), '')
                                      FROM attachments WHERE message_id=?''', (mid,)).fetchone()
            db.execute('UPDATE mail_index SET pdf_text=? WHERE rowid=?', (pdf_text, mid))
            db.execute('UPDATE mail_index_ru SET pdf_text=? WHERE rowid=?', (russian_index_text(pdf_text), mid))
