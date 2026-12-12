"""Terminal and batch entry point."""

import argparse
import os
import shlex
import sqlite3
import subprocess
import sys
from contextlib import closing, nullcontext
from dataclasses import dataclass
from importlib.metadata import version
from itertools import islice
from pathlib import Path
from time import perf_counter
from urllib.parse import unquote, urlsplit

from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.history import DummyHistory, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.output import ColorDepth
from pygments.lexers.sql import MySqlLexer, PostgresLexer, SqlLexer

from .backends import DB_ERRORS, Database
from .completion import RelationCompleter
from .display import clip, preview_cells, safe_text, table_lines
from .errors import ClientError, ScriptError
from .export import export_to
from .history import SENSITIVE, DatabaseHistory, history_path
from .scripts import ready_to_run, statements
from .sql_lexer import SemanticSqlLexer
from .targets import mysql_defaults, profile_names, read_profiles, resolve, service_names
from .theme import DEFAULT_THEME, Palette, Theme, color_depth

USER_ERRORS = (ClientError, OSError, UnicodeError, subprocess.SubprocessError, *DB_ERRORS)
HELP = r"""Enter: run SQL ending in ;, otherwise newline. Alt+Enter: run without ;.
Tab: complete table or view names after FROM, JOIN, and similar clauses.
Ctrl+C: cancel    Ctrl+D: exit empty prompt
\help             Show this help
\quit             Exit sqlc
\source FILE      Run a SQL script; exit sqlc on the first error

PostgreSQL: SHOW TABLES, SHOW VIEWS, SHOW SCHEMAS, SHOW DATABASES,
DESCRIBE [schema.]table, SHOW CREATE TABLE [schema.]table
Aliases: \dt, \dv, \dn, \l, \d [schema.]table"""


def at_least(minimum):
    def check(value):
        number = int(value)
        if number < minimum:
            raise argparse.ArgumentTypeError(f"must be at least {minimum}")
        return number
    return check


def parser():
    cli = argparse.ArgumentParser(
        prog="sqlc", description="Query a SQLite file, MySQL profile, PostgreSQL service or database URI.",
        epilog="Examples: sqlc ./app.db | sqlc nextcloud | sqlc postgresql:///analytics",
    )
    cli.add_argument("target", nargs="?", help="SQLite path, MySQL profile, PostgreSQL service or database URI")
    cli.add_argument("--version", action="version", version=f"%(prog)s {version('sqlc-client')}")
    cli.add_argument("--engine", choices=("sqlite", "mysql", "postgres"))
    cli.add_argument("--create", action="store_true", help="allow creating a SQLite file")
    cli.add_argument("--my-cnf", type=Path, default=Path("~/.my.cnf"), help="MySQL option file")
    cli.add_argument("--list-profiles", action="store_true", help="list MySQL profiles with a configured host")
    cli.add_argument("--service", metavar="NAME", help="connect using a named PostgreSQL service")
    cli.add_argument("--list-services", action="store_true", help="list discovered PostgreSQL service names")
    cli.add_argument("--host")
    cli.add_argument("--port", type=at_least(1))
    cli.add_argument("--user")
    cli.add_argument("--database", "--dbname", dest="database")
    cli.add_argument("--socket", dest="unix_socket", help="MySQL Unix socket path")
    cli.add_argument("--pg-dump", default="pg_dump", metavar="PATH",
                     help="pg_dump executable for PostgreSQL SHOW CREATE TABLE")
    cli.add_argument("--source", metavar="FILE", help="run SQL from a local file; '-' reads stdin")
    cli.add_argument("--output", type=Path, metavar="FILE", help="export one full result to a new file")
    cli.add_argument("--format", choices=("csv", "tsv", "jsonl"), help="export format (default: infer)")
    cli.add_argument("--max-rows", type=at_least(1), default=1000, help="preview rows (default: 1000)")
    cli.add_argument("--max-cell-width", type=at_least(4), default=80,
                     help="preview cell width (default: 80)")
    cli.add_argument("--max-columns", type=at_least(1), default=32,
                     help="preview columns (default: 32)")
    cli.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    cli.add_argument("--color-depth", choices=("auto", "ansi", "truecolor"), default="auto")
    cli.add_argument("--theme", type=Path, metavar="FILE", help="TOML overrides for semantic colors")
    cli.add_argument("--no-history", action="store_true", help="do not load or record interactive history")
    cli.add_argument("--stats", action="store_true", help="report MySQL or PostgreSQL statement statistics")
    return cli


@dataclass(frozen=True)
class QuerySummary:
    message: str
    timing: str
    success: bool = True

    def show(self, palette, details=""):
        timing = f"{self.timing}  │  {details}" if details else self.timing
        progress(palette, self.message, timing, success=self.success)


class Runner:
    def __init__(self, db, options, palette, diagnostics, secrets=()):
        self.db = db
        self.options = options
        self.palette = palette
        self.diagnostics = diagnostics
        self.secrets = secrets
        self.sources = []
        self.histories = {}
        self.last_stats_warning = None
        self.in_editor = False

    def history(self, scope):
        if scope not in self.histories:
            if self.options.no_history or (scope is None and self.db.engine != "sqlite"):
                history = DummyHistory()
            elif scope is None:  # Every SQLite :memory: connection is its own database.
                history = InMemoryHistory()
            else:
                history = DatabaseHistory(history_path(scope), lambda msg: progress(self.diagnostics, safe_text(msg)))
            self.histories[scope] = history
        return self.histories[scope]

    def remember(self, sql):
        if SENSITIVE.search(sql) or any(secret and secret in sql for secret in self.secrets):
            return
        history = self.history(self.db.history_scope())
        if history.get_strings()[-1:] != [sql]:
            history.append_string(sql)

    def run(self, sql, export):
        stats = self.db.statement_stats
        if stats is not None:
            stats.prepare(sql)
        started = perf_counter()
        pending = None
        with closing(self.db.results(sql)) as results:
            for result in results:
                # Only the last result summary gets statement-wide stats. Keep
                # one summary pending until the backend finishes draining rows.
                if pending is not None:
                    pending.show(self.diagnostics)
                    pending = None
                if result.rows is None:
                    pending = QuerySummary(f"{result.status}.", f"Elapsed: {perf_counter() - started:.3f}s.")
                elif export is not None:
                    export.write(result.columns, result.rows)
                    if stats is not None:
                        pending = QuerySummary(f"Fetched {export.count:,} row(s) for export.",
                                               f"Elapsed: {perf_counter() - started:.3f}s.")
                else:
                    pending = self.preview(result, started, deferred=stats is not None)
                    # The next iteration drains unread rows and checks the final status.
                    sys.stdout.flush()
                if stats is None and pending is not None:
                    pending.show(self.diagnostics)
                    pending = None
        details = ""
        if stats is not None and stats.result is not None:
            details = stats.result.summary()
        if pending is not None:
            pending.show(self.diagnostics, details)
        if stats is not None:
            if stats.warning and stats.warning != self.last_stats_warning:
                progress(self.diagnostics, f"{stats.label} stats unavailable: {stats.warning}.")
            self.last_stats_warning = stats.warning
        if self.in_editor:
            status("")

    def preview(self, result, started, *, deferred=False):
        opts = self.options
        width = opts.max_cell_width
        rows = []
        count = 0
        formatting = 0.0
        for row in islice(result.rows, opts.max_rows):
            count += 1
            before = perf_counter()
            if result.text_column is None:
                rows.append(preview_cells(row, width, opts.max_columns))
            else:
                # Preserve plan and DDL lines, but never pass terminal control codes through.
                for line in row[result.text_column].split("\n"):
                    print(self.palette.paint("fg.primary", safe_text(line)))
            formatting += perf_counter() - before
        truncated = next(result.rows, None) is not None
        elapsed = perf_counter() - started - formatting
        if result.text_column is None:
            headers = tuple(clip(name, width) for name in result.columns[:opts.max_columns])
            for line in table_lines(headers, rows, self.palette):
                print(line)
        if result.text_column is None and len(result.columns) > opts.max_columns:
            progress(self.diagnostics, f"Showing first {opts.max_columns:,} of {len(result.columns):,} columns.")
        if truncated:
            label = "preview" if deferred else "preview; discarding unread rows"
            return QuerySummary(f"Showing first {opts.max_rows:,} rows; more rows available.",
                                f"Elapsed: {elapsed:.3f}s ({label}).", success=False)
        return QuerySummary(f"{count:,} row(s).", f"Elapsed: {elapsed:.3f}s.")

    def script(self, path: Path, export):
        path = path.expanduser()
        if not path.is_absolute() and self.sources:
            path = self.sources[-1].parent / path
        try:
            path = path.resolve()
            if path in self.sources or len(self.sources) >= 32:
                raise ClientError(r"recursive \source or source nesting exceeds 32 files")
            text = path.read_text(encoding="utf-8-sig")
        except USER_ERRORS as exc:
            raise ScriptError(f"{path}: {exc}") from None
        self.sources.append(path)
        try:
            self.execute(text, export, label=str(path))
        finally:
            self.sources.pop()

    def execute(self, text, export=None, *, label=None, record=False):
        line = 1
        try:
            for statement in statements(text, self.db.engine,
                                        backslash_escapes=self.db.backslash_escapes):
                line = statement.line
                sql = statement.text
                command = sql.split(maxsplit=1)[0].lower()
                if record and command not in (r"\quit", r"\q"):
                    # Record each statement in its starting scope. A buffer can contain USE
                    # followed by statements for another MySQL database.
                    self.remember(sql)
                if command == r"\source":
                    try:
                        args = shlex.split(sql[1:])
                    except ValueError as exc:
                        raise ClientError(f"invalid \\source path: {exc}") from None
                    if len(args) != 2:
                        raise ClientError(r"usage: \source FILE")
                    self.script(Path(args[1]), export)
                elif label is None and sql.lower() in (r"\quit", r"\q"):
                    return False
                elif label is None and sql.lower() in (r"\help", r"\?"):
                    print(self.palette.paint("fg.primary", HELP))
                elif sql.startswith("\\") and not (
                    self.db.engine == "postgres" and command in {r"\dt", r"\dv", r"\dn", r"\l", r"\d"}
                ):
                    raise ClientError(f"unsupported client command: {command}")
                else:
                    self.run(sql, export)
        except ScriptError:
            raise
        except (KeyboardInterrupt, *USER_ERRORS) as exc:
            if label is None:
                raise
            interrupted = cancelled(exc)
            detail = "query cancelled" if interrupted else str(exc)
            if self.db.disconnected:
                detail += "; connection closed, statement outcome may be unknown"
            raise ScriptError(f"{label}:{getattr(exc, 'line', line)}: {detail}",
                              status=130 if interrupted else 1) from None
        return True

    def interactive(self, export):
        self.in_editor = True
        self.db.track_database()
        keys = KeyBindings()

        @keys.add("enter")
        def enter(event):
            buffer = event.current_buffer
            # Keep Enter useful for editing when the cursor is inside the buffer.
            if buffer.document.is_cursor_at_the_end and ready_to_run(
                buffer.text, self.db.engine, backslash_escapes=self.db.backslash_escapes
            ):
                event.app.exit(result=buffer.text)
            else:
                buffer.newline(copy_margin=not event.app.paste_mode())

        @keys.add("escape", "enter")
        def execute_buffer(event):
            # Bypass Buffer's automatic history append; execute() records each statement.
            event.app.exit(result=event.current_buffer.text)

        @keys.add("c-d")
        def exit_empty(event):
            if not event.current_buffer.text:
                event.app.exit(exception=EOFError())
            else:
                event.current_buffer.delete()

        lexer = {"sqlite": SqlLexer, "mysql": MySqlLexer, "postgres": PostgresLexer}[self.db.engine]
        depth = {"none": ColorDepth.DEPTH_1_BIT, "ansi": ColorDepth.DEPTH_4_BIT,
                 "truecolor": ColorDepth.DEPTH_24_BIT}[self.palette.depth]
        session = None
        previous_scope = None
        while True:
            scope = self.db.history_scope()
            if session is None or scope != previous_scope:
                session = PromptSession(
                    multiline=True, key_bindings=keys, history=self.history(scope),
                    completer=RelationCompleter(self.db), complete_while_typing=False,
                    lexer=SemanticSqlLexer(lexer) if self.palette.depth != "none" else None,
                    style=self.palette.editor_style(), include_default_pygments_style=False,
                    color_depth=depth,
                    bottom_toolbar="Tab: tables  |  Enter: run after ;  |  Alt+Enter: run without ;",
                )
                previous_scope = scope
            tx = self.db.transaction()
            prompt = f"{self.db.engine}:{safe_text(self.db.name)}{f' [{tx}]' if tx else ''}> "
            try:
                value = session.prompt(FormattedText([("class:ui.header", prompt)]))
            except EOFError:
                return
            except KeyboardInterrupt:
                continue
            try:
                if not self.execute(value, export, record=not self.options.no_history):
                    return
            except ScriptError:
                raise
            except (KeyboardInterrupt, *USER_ERRORS) as exc:
                error = "query cancelled" if cancelled(exc) else str(exc)
                if self.db.disconnected:
                    raise ClientError(error + "; connection closed, statement outcome may be unknown") from None
                report(error, self.diagnostics, self.secrets)


def cancelled(exc):
    return isinstance(exc, KeyboardInterrupt) or getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT


def status(message):
    print(message, file=sys.stderr, flush=True)


def progress(palette, message, timing=None, *, success=False):
    text = palette.paint("status.success", "✔ " + message) if success else palette.paint("ui.muted", message)
    if timing:
        text += palette.paint("ui.muted", " " + timing)
    status(text)


def report(message, palette, secrets=()):
    for secret in secrets:
        if secret:
            message = message.replace(secret, "<redacted>")
    status(palette.paint("status.error", "error:") + palette.paint("fg.primary", " " + safe_text(message)))


def show_known_targets(my_cnf, diagnostics):
    def mysql_names():
        cfg = read_profiles(my_cnf)
        names = profile_names(cfg, require_host=True)
        if mysql_defaults(cfg).get("host", "").strip():
            names.insert(0, "[client] (use --engine mysql)")
        return names

    failed = False
    for heading, discover in (("MySQL profiles", mysql_names), ("PostgreSQL services", service_names)):
        print(f"{heading}:")
        try:
            names = discover()
        except ClientError as exc:
            report(str(exc), diagnostics)
            print("  (unavailable)")
            failed = True
        else:
            for name in names or ["(none configured)"]:
                print(f"  {safe_text(name)}")
    print("\nConnect with sqlc NAME, sqlc --engine mysql NAME, or sqlc --service NAME.")
    return int(failed)


def main(argv=None):
    cli = parser()
    options = cli.parse_args(argv)
    if options.format and not options.output:
        cli.error("--format requires --output")
    if options.output and options.source is None and sys.stdin.isatty():
        cli.error("--output requires --source or SQL on stdin")
    secrets = []
    started = perf_counter()
    stderr_depth = color_depth(options.color, options.color_depth, sys.stderr)
    diagnostics = Palette(DEFAULT_THEME, stderr_depth)
    try:
        if options.list_profiles or options.list_services:
            names = profile_names(read_profiles(options.my_cnf), require_host=True) if options.list_profiles else []
            if options.list_services:
                names.extend(service_names())
            for name in names:
                print(safe_text(name))
            return 0
        overrides = {name: getattr(options, name) for name in
                     ("host", "port", "user", "database", "unix_socket")}
        if (all(value is None for value in (
            options.target, options.engine, options.service, options.source, options.output, *overrides.values(),
        )) and not (options.create or options.stats)):
            return show_known_targets(options.my_cnf, diagnostics)
        theme = Theme.load(options.theme)
        diagnostics = Palette(theme, stderr_depth)
        palette = Palette(theme, color_depth(options.color, options.color_depth, sys.stdout))
        target = resolve(options.target, options.engine, options.my_cnf,
                         create=options.create, overrides=overrides, service=options.service)
        if options.stats and target.engine == "sqlite":
            raise ClientError("--stats is currently available only for MySQL and PostgreSQL")
        if target.engine == "postgres":
            secrets.extend((target.location, os.environ.get("PGPASSWORD")))
            try:
                password = urlsplit(target.location).password
                if password:
                    secrets.extend((password, unquote(password)))
            except ValueError:
                pass  # libpq supplies the connection error; do not print the URI ourselves.
        else:
            secrets.append(target.options.get("password"))
        # Open the destination before executing SQL, to catch bad paths early.
        with export_to(options.output, options.format) if options.output else nullcontext() as export:
            db = Database(target, options.pg_dump, stats=options.stats)
            with closing(db):
                if target.engine == "postgres":
                    secrets.append(db.conn.info.password)
                runner = Runner(db, options, palette, diagnostics, secrets)
                if options.source is not None and options.source != "-":
                    runner.script(Path(options.source), export)
                elif options.source == "-" or not sys.stdin.isatty():
                    runner.execute(sys.stdin.read(), export, label="<stdin>")
                else:
                    runner.interactive(export)
        if export is not None:
            progress(diagnostics, f"Exported {export.count:,} row(s).",
                     f"Elapsed: {perf_counter() - started:.3f}s.", success=True)
        return 0
    except BrokenPipeError:
        return 1
    except (KeyboardInterrupt, *USER_ERRORS) as exc:
        message = "query cancelled" if cancelled(exc) else str(exc)
        report(message, diagnostics, secrets)
        return exc.status if isinstance(exc, ScriptError) else 130 if cancelled(exc) else 1


if __name__ == "__main__":
    raise SystemExit(main())
