"""Conservative per-execution deltas from PostgreSQL's aggregate counters."""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from operator import sub
from typing import NamedTuple

import psycopg
from psycopg import sql

SNAPSHOT_LIMIT = 10_000
ACTIVITY = """
    SELECT backend_start, datid, query_start, query_id
    FROM pg_catalog.pg_stat_activity WHERE pid = %s
"""
GAP = r"(?:\s+|/\*.*?\*/|--[^\n]*\n)+"
ROLE_SETTING = re.compile(
    rf'^\s*(?:SET{GAP}(?:(?:LOCAL|SESSION){GAP})?(?:ROLE\b|"role"|SESSION{GAP}AUTHORIZATION\b)'
    rf'|RESET{GAP}(?:ROLE\b|"role"|SESSION{GAP}AUTHORIZATION\b|ALL\b)|DISCARD{GAP}ALL\b)',
    re.IGNORECASE | re.DOTALL,
)


class Counters(NamedTuple):
    calls: int
    rows: int
    shared_hit: int
    shared_read: int
    temp_read: int
    temp_write: int
    wal_bytes: Decimal

    def summary(self):
        return (f"Server rows: {self.rows:,}  │  "
                f"Shared blocks: {self.shared_hit:,} hits / {self.shared_read:,} read  │  "
                f"Temp blocks: {self.temp_read:,} read / {self.temp_write:,} written  │  "
                f"WAL: {self.wal_bytes:,.0f} bytes")


@dataclass(frozen=True)
class Entry:
    since: datetime
    counters: Counters


def single_execution(before: Entry | None, after: Entry, sampled_at: datetime):
    """Return counters only when the entry was neither replaced nor incremented twice."""
    if before is None:
        if after.since is None or after.since < sampled_at:
            return None
        delta = after.counters
    else:
        if before.since != after.since:
            return None
        delta = Counters(*map(sub, after.counters, before.counters))
    return delta if delta.calls == 1 and all(value >= 0 for value in delta) else None


class PostgresStats:
    label = "PostgreSQL"

    def __init__(self, primary):
        self.primary = primary
        self.observer = None
        self.disabled = False
        self.ready = False
        self.result = None
        self.warning = None

    def close(self):
        if self.observer is not None:
            self.observer.close()

    def _disable(self, reason):
        self.warning = reason
        self.disabled = True
        self.close()

    def _open(self):
        # Check the backend's start time as well as its PID before observing it.
        # A proxy can otherwise point the second connection at another server.
        self.pid = self.primary.info.backend_pid
        self.authorization = self.primary.info.parameter_status("session_authorization")
        with self.primary.execute("""
            SELECT a.backend_start, a.datid, CURRENT_USER::pg_catalog.regrole::oid
            FROM pg_catalog.pg_stat_activity a WHERE a.pid = pg_catalog.pg_backend_pid()
        """) as cursor:
            self.backend_start, self.database, self.user = cursor.fetchone()

        info = self.primary.info
        settings = {opt.keyword.decode(): opt.val.decode(info.encoding)
                    for opt in info.pgconn.info if opt.val is not None}
        settings.pop("service", None)
        settings.update(host=info.host, hostaddr=info.hostaddr or "", port=str(info.port),
                        dbname=info.dbname, user=info.user, password=info.password, connect_timeout=3)
        self.observer = psycopg.connect(**settings, autocommit=True)
        self.observer.execute("SET statement_timeout = '2s'").close()
        with self.observer.execute("""
            SELECT n.nspname FROM pg_catalog.pg_extension e
            JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace
            WHERE e.extname = 'pg_stat_statements'
        """) as cursor:
            row = cursor.fetchone()
        if row is None:
            self._disable("install pg_stat_statements in this database and preload it on the server")
            return
        schema = sql.Identifier(row[0])
        self.info_query = sql.SQL(
            "SELECT dealloc, stats_reset, pg_catalog.clock_timestamp() FROM {}.pg_stat_statements_info"
        ).format(schema)
        self.entries = sql.SQL("""
            SELECT queryid, stats_since, calls, rows, shared_blks_hit,
                   shared_blks_read, temp_blks_read, temp_blks_written, wal_bytes
            FROM {}.pg_stat_statements(false)
            WHERE dbid = %s AND userid = %s AND toplevel AND queryid IS NOT NULL
        """).format(schema)

    def _activity(self):
        with self.observer.execute(ACTIVITY, (self.pid,)) as cursor:
            row = cursor.fetchone()
        if row is not None and row[:2] == (self.backend_start, self.database):
            return row[2:]
        return None

    def _info(self):
        with self.observer.execute(self.info_query) as cursor:
            return cursor.fetchone()

    def prepare(self, statement):
        self.result = None
        self.ready = False
        if self.disabled:
            return
        self.warning = None
        # pg_stat_activity exposes the login, not a session's current SET ROLE.
        # Stop rather than attribute a different role's counters to later SQL.
        if ROLE_SETTING.match(statement):
            self._disable("role-changing commands require reconnecting before collecting stats again")
            return
        try:
            if self.observer is None:
                self._open()
                if self.disabled:
                    return
            activity = self._activity()
            if activity is None:
                self._disable("the observer cannot identify the query backend")
                return
            self.previous_start = activity[0]
            dealloc, reset, self.sampled_at = self._info()
            self.generation = dealloc, reset
            query = self.entries + sql.SQL(" LIMIT %s")
            with self.observer.execute(query, (self.database, self.user, SNAPSHOT_LIMIT + 1)) as cursor:
                self.before = {qid: Entry(since, Counters(*fields)) for qid, since, *fields in cursor}
            if len(self.before) > SNAPSHOT_LIMIT:
                self.warning = "too many entries for a bounded statement snapshot"
                return
            self.ready = True
        except (psycopg.Error, OSError):
            self._disable("requires PostgreSQL 17+ pg_stat_statements with preload and read access")

    def finish(self):
        if not self.ready:
            return
        try:
            if self.authorization != self.primary.info.parameter_status("session_authorization"):
                self._disable("session authorization changed; reconnect to collect stats again")
                return
            activity = self._activity()
            if not activity or activity[0] == self.previous_start or activity[1] is None:
                self.warning = "no query ID for the completed statement; check compute_query_id and track_activities"
                return
            query_id = activity[1]
            query = self.entries + sql.SQL(" AND queryid = %s")
            with self.observer.execute(query, (self.database, self.user, query_id)) as cursor:
                row = cursor.fetchone()
            if self._info()[:2] != self.generation:
                self.warning = "statement statistics were reset or evicted during execution"
            elif row is None:
                self.warning = "the completed statement wasn't tracked by pg_stat_statements"
            else:
                self.result = single_execution(self.before.get(query_id), Entry(row[1], Counters(*row[2:])),
                                               self.sampled_at)
                if self.result is None:
                    self.warning = "the counter change could not be attributed to a single execution"
        except (psycopg.Error, OSError):
            self._disable("could not read pg_stat_statements for the completed statement")
