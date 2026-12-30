"""Streaming adapters. A preview never changes the statement the server sees."""

import os
import re
import sqlite3
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass

import psycopg
import pymysql
from psycopg import adapt, errors, generators, pq
from pymysql.constants import SERVER_STATUS

from . import metadata
from .clickhouse import ClickHouse, ClickHouseStats
from .errors import ClientError
from .mysql_stats import MysqlStats
from .postgres_stats import PostgresStats
from .targets import Target

DB_ERRORS = (sqlite3.Error, pymysql.MySQLError, psycopg.Error)

# These commands can change the selected MySQL database. Avoid metadata queries
# after ordinary statements, which can overwrite session diagnostics.
MYSQL_CONTEXT_CHANGE = re.compile(
    r"\s*(?:/\*M?!\d*\s*)?"
    r"(?:USE\b|EXECUTE\b|DROP(?:\s|/\*.*?\*/|--[^\n]*\n|\#[^\n]*\n)+(?:DATABASE|SCHEMA)\b)",
    re.IGNORECASE | re.DOTALL,
)


@dataclass
class Result:
    columns: tuple[str, ...] = ()
    rows: Iterator[tuple] | None = None
    status: str = "OK"
    text_column: int | None = None  # Display this column as plain text; exports still use all columns.


class Database:
    def __init__(self, target: Target, pg_dump: str, *, stats=False):
        self.engine = target.engine
        self.pg_dump = pg_dump
        self._track_mysql_database = False
        self._mysql_database = None
        self.statement_stats = None
        if self.engine == "sqlite":
            self.conn = sqlite3.connect(target.location, uri=True, autocommit=True)
            # Give Python periodic opportunities to process SIGINT in long SQLite VM steps.
            self.conn.set_progress_handler(lambda: 0, 1000)
            self.name = self.conn.execute("PRAGMA database_list").fetchone()[2] or ":memory:"
            if target.location.endswith("?mode=rwc") and os.stat(self.name).st_size == 0:
                self.conn.execute("PRAGMA user_version = 0")  # Materialize the SQLite header.
        elif self.engine == "clickhouse":
            self.conn = ClickHouse(**target.options)
            self.name = self.conn.database
            if stats:
                self.statement_stats = ClickHouseStats()
        elif self.engine == "mysql":
            settings = target.options.copy()
            if "password" in settings:
                settings["password"] = settings["password"].encode("utf-8")
            self.conn = pymysql.connect(**settings, autocommit=True)
            if stats:
                self.statement_stats = MysqlStats(self.conn, settings)
            self.name = target.options.get("database") or target.options.get("host") or "localhost"
        else:
            self.conn = psycopg.connect(target.location, **target.options, autocommit=True)
            if self.conn.info.server_version < 170000:
                self.conn.close()
                raise ClientError("PostgreSQL 17 or newer is required")
            if stats:
                self.statement_stats = PostgresStats(self.conn)
            self.name = self.conn.info.dbname
        self.disconnected = False

    def track_database(self):
        """Resolve the active MySQL database for the editor and its history."""
        if self.engine == "mysql":
            self._track_mysql_database = True
            self._refresh_mysql_database()

    def _refresh_mysql_database(self):
        # None means unknown, while an empty string is a verified server-only session.
        self._mysql_database = None
        with self.conn.cursor() as cursor:
            cursor.execute("SELECT DATABASE()")
            self._mysql_database = cursor.fetchone()[0] or ""
        self.name = self._mysql_database or self.conn.host

    def history_scope(self):
        if self.engine == "clickhouse":
            return ("clickhouse", str(self.conn.url), self.name, self.conn.user)
        if self.engine == "sqlite":
            return ("sqlite", self.name) if self.name != ":memory:" else None
        if self.engine == "postgres":
            info = self.conn.info
            return ("postgres", info.host, info.hostaddr, str(info.port), info.dbname, info.user)
        if self._mysql_database is not None:
            endpoint = ("socket", os.path.realpath(self.conn.unix_socket)) if self.conn.unix_socket else (
                "tcp", self.conn.host.lower(), str(self.conn.port)
            )
            user = self.conn.user
            if isinstance(user, bytes):
                user = user.decode(self.conn.encoding, errors="surrogateescape")
            return ("mysql", *endpoint, self._mysql_database, user)
        return None

    def relation_names(self, schema, prefix):
        """Fetch only matching names, from the current session's namespace."""
        if self.engine == "clickhouse":
            return self.conn.relation_names(schema, prefix)
        pattern = prefix.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        if self.engine == "postgres":
            if self.transaction() == "failed tx":
                return []
            with self.conn.execute("""
                SELECT c.relname
                FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE c.relkind IN ('r', 'p', 'f', 'v', 'm')
                  AND CASE WHEN %s::text IS NULL THEN pg_catalog.pg_table_is_visible(c.oid)
                    AND n.nspname NOT IN ('pg_catalog', 'information_schema') ELSE n.nspname = %s END
                  AND pg_catalog.has_schema_privilege(n.oid, 'USAGE')
                  AND c.relname ILIKE %s ESCAPE '!'
                ORDER BY c.relname LIMIT 100
            """, (schema, schema, pattern)) as cursor:
                return [name for (name,) in cursor]
        if self.engine == "mysql":
            with self.conn.cursor() as cursor:
                cursor.execute("""
                    SELECT TABLE_NAME FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA = COALESCE(%s, DATABASE()) AND TABLE_NAME LIKE %s ESCAPE '!'
                    ORDER BY TABLE_NAME LIMIT 100
                """, (schema, pattern))
                return [name for (name,) in cursor]
        with closing(self.conn.execute("""
            SELECT DISTINCT name FROM pragma_table_list
            WHERE type IN ('table', 'view', 'virtual') AND name NOT GLOB 'sqlite_*'
              AND (? IS NULL OR schema = ? COLLATE NOCASE) AND name LIKE ? ESCAPE '!'
            ORDER BY name LIMIT 100
        """, (schema, schema, pattern))) as cursor:
            return [name for (name,) in cursor]

    def close(self):
        if self.statement_stats is not None:
            self.statement_stats.close()
        if not self.disconnected:
            try:
                if self.engine != "mysql" or self.conn.open:
                    self.conn.close()
            finally:
                self.disconnected = True

    def transaction(self):
        if self.engine == "clickhouse":
            return ""
        if self.engine == "postgres":
            return {pq.TransactionStatus.INTRANS: "tx", pq.TransactionStatus.INERROR: "failed tx"}.get(
                self.conn.info.transaction_status, ""
            )
        if self.engine == "mysql":
            return "tx" if self.conn.server_status & SERVER_STATUS.SERVER_STATUS_IN_TRANS else ""
        return "tx" if self.conn.in_transaction else ""

    def backslash_escapes(self):
        if self.engine == "clickhouse":
            return True
        if self.engine == "postgres":
            return self.conn.info.parameter_status("standard_conforming_strings") == "off"
        if self.engine == "mysql":
            return not self.conn.server_status & SERVER_STATUS.SERVER_STATUS_NO_BACKSLASH_ESCAPES
        return False

    def results(self, sql: str):
        if self.engine == "clickhouse":
            with self.conn.query(sql, self.statement_stats) as (columns, rows):
                if columns:
                    ddl = len(columns) == 1 and re.match(r"\s*SHOW\s+CREATE\b", sql, re.IGNORECASE)
                    yield Result(columns, rows, text_column=0 if ddl else None)
                else:
                    yield Result()
            if re.match(r"\s*USE\b", sql, re.IGNORECASE):
                self.name = self.conn.database = self.conn.current_database()
        elif self.engine == "postgres":
            command = metadata.match(sql)
            if command:
                yield from self._metadata(*command)
            else:
                yield from self._postgres(sql)
                if self.statement_stats is not None:
                    self.statement_stats.finish()
        elif self.engine == "sqlite":
            with closing(self.conn.execute(sql)) as cursor:
                if cursor.description is None:
                    yield Result(status=affected(cursor.rowcount))
                else:
                    rows = iter(cursor)
                    yield Result(tuple(col[0] for col in cursor.description), rows)
                    consume(rows)
        else:
            yield from self._mysql(sql)

    def _mysql(self, sql):
        cursor = self.conn.cursor(pymysql.cursors.SSCursor)
        is_show = re.match(r"\s*SHOW\b", sql, re.IGNORECASE) is not None
        try:
            cursor.execute(sql)
            while True:
                if cursor.description is None:
                    yield Result(status=affected(cursor.rowcount))
                else:
                    rows = iter(cursor.fetchone, None)
                    columns = tuple(col[0] for col in cursor.description)
                    # Check the server's column names so other SHOW results keep their grid.
                    text_column = 1 if is_show and columns == ("Table", "Create Table") else None
                    yield Result(columns, rows, text_column=text_column)
                    # Preserve the outcome of writes and discover late server
                    # errors; closing an unbuffered result also requires draining.
                    consume(rows)
                if not cursor.nextset():
                    break
        except (KeyboardInterrupt, GeneratorExit):
            # A PyMySQL socket read interrupted mid-packet cannot be resumed.
            # Never reconnect silently: transaction/write outcomes may be unknown.
            self.close()
            raise
        finally:
            if self.conn.open:
                cursor.close()
            else:
                cursor.connection = None
                self.disconnected = True
        if self.statement_stats is not None:
            # The last result is fully consumed. Capture the user's event before
            # a context refresh (e.g. after USE) sends any more SQL.
            self.statement_stats.finish()
        if self._track_mysql_database and MYSQL_CONTEXT_CHANGE.match(sql):
            self._refresh_mysql_database()

    def _postgres(self, sql):
        # Cursor.stream() does not expose a header for a zero-row result and
        # rejects command-only results. Use the same libpq streaming protocol
        # directly so DDL, transactions and DML RETURNING all work in one path.
        conn, pg = self.conn, self.conn.pgconn
        encoding = conn.info.encoding
        status = pq.ExecStatus
        chunks = (status.SINGLE_TUPLE, status.TUPLES_CHUNK)
        try:
            pg.send_query_params(sql.encode(encoding), None)
            pg.set_single_row_mode()
            conn.wait(generators.send(pg))
            first = conn.wait(generators.fetch(pg))
            if first is None:
                raise ClientError("PostgreSQL returned no command status")

            decode_rows = True

            def rows(result):
                loader = adapt.Transformer(conn)
                initialize = True
                while result is not None and result.status in chunks:
                    if decode_rows:
                        loader.set_pgresult(result, set_loaders=initialize)
                        initialize = False
                        for index in range(result.ntuples):
                            yield loader.load_row(index, tuple)
                    result = conn.wait(generators.fetch(pg))
                if result is None:
                    raise ClientError("PostgreSQL result ended without a completion status")
                finish(result, status.TUPLES_OK)

            def finish(result, expected):
                if result.status in (status.COPY_IN, status.COPY_OUT, status.COPY_BOTH):
                    self.close()
                    raise ClientError("PostgreSQL COPY is not supported")
                # The protocol is ready for another statement after the trailing NULL.
                while conn.wait(generators.fetch(pg)) is not None:
                    pass
                if result.status != expected:
                    raise errors.error_from_result(result, encoding)

            if first.status in (*chunks, status.TUPLES_OK):
                columns = tuple(first.fname(i).decode(encoding) for i in range(first.nfields))
                stream = rows(first)
                # Plans are already formatted by PostgreSQL. Do not truncate their
                # lines or decode EXPLAIN's JSON/XML results as plain text.
                is_text_plan = (columns == ("QUERY PLAN",)
                                and first.ftype(0) == conn.adapters.types["text"].oid
                                and re.match(r"\s*EXPLAIN\b", sql, re.IGNORECASE) is not None)
                yield Result(columns, stream, text_column=0 if is_text_plan else None)
                # Discard remaining wire results without decoding large values.
                decode_rows = False
                consume(stream)
            else:
                finish(first, status.COMMAND_OK)
                yield Result(status=first.command_status.decode(encoding))
        finally:
            if not conn.closed and conn.info.transaction_status == pq.TransactionStatus.ACTIVE:
                # Interrupted or abandoned, not a normal truncated preview.
                try:
                    conn.cancel_safe(timeout=5)
                    while conn.wait(generators.fetch(pg), timeout=5) is not None:
                        pass
                except (KeyboardInterrupt, *DB_ERRORS, OSError):
                    self.close()
                if not conn.closed and conn.info.transaction_status == pq.TransactionStatus.ACTIVE:
                    self.close()
            if conn.closed or conn.broken:
                self.disconnected = True

    def _metadata(self, kind, name):
        if kind in metadata.LIST:
            yield from self._postgres(metadata.LIST[kind])
            return
        relation = self.conn.execute(metadata.RESOLVE, (name,)).fetchone()
        if relation is None:
            raise ClientError(f"relation not found: {name}")
        oid, schema, table, relkind, persistence = relation
        if kind == "describe":
            with psycopg.ClientCursor(self.conn) as cursor:
                query = cursor.mogrify(metadata.DESCRIBE, (oid,))
            yield from self._postgres(query)
        elif relkind not in {"r", "p", "f"}:
            raise ClientError("SHOW CREATE TABLE requires a table")
        elif persistence == "t":
            raise ClientError("pg_dump cannot see temporary tables in this session")
        elif self.transaction():
            # Avoid a separate session waiting on a lock held by our own transaction.
            raise ClientError("finish the current transaction before SHOW CREATE TABLE")
        else:
            yield from self._dump(schema, table)

    def _dump(self, schema, table):
        executable = self.pg_dump
        try:
            version_flag = subprocess.run(
                [executable, "--version"], capture_output=True, text=True, timeout=5, check=True
            )
        except FileNotFoundError:
            raise ClientError("pg_dump not found; install a compatible version or set --pg-dump PATH") from None
        match = re.search(r"pg_dump \(PostgreSQL\) (\d+)", version_flag.stdout)
        major = self.conn.info.server_version // 10000
        if not match or int(match[1]) < major:
            raise ClientError(f"PostgreSQL {major} requires pg_dump {major} or newer; use --pg-dump PATH")

        info = self.conn.info
        # Include settings at their compiled defaults too: an ambient PG* value
        # may have been explicitly overridden in the original URI.
        params = {opt.keyword.decode(): opt.val.decode(info.encoding)
                  for opt in info.pgconn.info if opt.val is not None}
        # Pin the physical server selected by libpq (even for multi-host DSNs).
        params.update(host=info.host, hostaddr=info.hostaddr or "", port=str(info.port),
                      dbname=info.dbname, user=info.user, password=info.password)
        env = os.environ.copy()
        env.pop("PGSERVICE", None)
        for option in pq.Conninfo.get_defaults():
            key = option.keyword.decode()
            if option.envvar and key in params and key != "service":
                env[option.envvar.decode()] = params[key]

        command = [executable, "--schema-only", "--strict-names", "--no-password",
                   "--lock-wait-timeout=5s", "--encoding=UTF8",
                   "--table=" + metadata.dump_pattern(schema, table)]
        # Keep credentials out of argv and stderr off the stdout data stream.
        # A temporary stderr file also prevents a full stderr pipe deadlocking stdout.
        with tempfile.TemporaryFile() as diagnostic, subprocess.Popen(
            command, env=env, stdout=subprocess.PIPE, stderr=diagnostic,
            text=True, encoding="utf-8", errors="replace",
        ) as process:
            try:
                rows = ((line,) for line in metadata.compact_dump(process.stdout))
                yield Result(("DDL",), rows, text_column=0)
                consume(rows)
                if process.wait():
                    diagnostic.seek(0)
                    message = diagnostic.read(8192).decode("utf-8", "replace").strip()
                    raise ClientError(message or f"pg_dump exited with status {process.returncode}")
            finally:
                if process.poll() is None:
                    process.kill()


def affected(count):
    return f"OK, {count:,} row(s) affected" if count >= 0 else "OK"


def consume(rows):
    for _ in rows:
        pass
