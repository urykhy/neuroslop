"""Terminal and batch entry point."""

import argparse
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from contextlib import closing, nullcontext
from dataclasses import dataclass
from importlib.metadata import version
from itertools import islice
from pathlib import Path
from time import perf_counter
from urllib.parse import unquote, urlsplit

from prompt_toolkit import PromptSession
from prompt_toolkit.application import get_app, run_in_terminal
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.history import DummyHistory, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.output import ColorDepth
from wcwidth import wcswidth

from .backends import DB_ERRORS, Database
from .completion import LEXERS, RelationCompleter
from .display import clip, preview_cells, safe_text, table_lines
from .errors import ClientError, ScriptError
from .export import export_to
from .history import SENSITIVE, DatabaseHistory, history_path
from .scripts import ready_to_run, statements
from .sql_lexer import SemanticSqlLexer
from .targets import (
    clickhouse_services,
    mysql_defaults,
    profile_names,
    read_profiles,
    resolve,
    service_names,
)
from .theme import DEFAULT_THEME, Palette, Theme, color_depth
from .transfer import import_file, parse_command

USER_ERRORS = (ClientError, OSError, UnicodeError, subprocess.SubprocessError, *DB_ERRORS)
HELP = r"""Enter: run SQL ending in ;, otherwise newline. Alt+Enter: run without ;.
Tab: complete table or view names after FROM, JOIN, and similar clauses.
Ctrl+C: cancel    Ctrl+D: exit empty prompt
\help             Show this help
\quit             Exit sqlc
\source FILE      Run a SQL script; exit sqlc on the first error
\import TABLE FROM FILE        Append local CSV, TSV or JSON Lines rows (.gz supported)
\import TABLE FROM FILE SELECT ... FROM input   Transform text fields with SQL; alias destination columns
\export TABLE TO FILE          Export all rows without overwriting
\export (SELECT ...) TO FILE   Export a query result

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
        prog="sqlc", allow_abbrev=False, description="Query SQLite, MySQL, PostgreSQL or ClickHouse.",
        epilog="Examples: sqlc ./app.db | sqlc nextcloud | sqlc postgresql:///analytics",
    )
    cli.add_argument("target", nargs="?", help="SQLite path, MySQL profile, PostgreSQL/ClickHouse service or database URI")
    cli.add_argument("--version", action="version", version=f"%(prog)s {version('sqlc-client')}")
    cli.add_argument("--engine", choices=("sqlite", "mysql", "postgres", "clickhouse"))
    cli.add_argument("--create", action="store_true", help="allow creating a SQLite file")
    cli.add_argument("--my-cnf", type=Path, default=Path("~/.my.cnf"), help="MySQL option file")
    cli.add_argument("--list-profiles", action="store_true", help="list MySQL profiles with a configured host")
    cli.add_argument("--service", metavar="NAME", help="named PostgreSQL service (or use --engine clickhouse)")
    cli.add_argument("--list-services", action="store_true", help="list PostgreSQL and ClickHouse service names")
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
    cli.add_argument("--stats", action="store_true", help="report MySQL, PostgreSQL or ClickHouse statement statistics")
    return cli


@dataclass(frozen=True)
class QuerySummary:
    message: str
    timing: str
    success: bool = True

    def show(self, palette, details=""):
        timing = f"{self.timing}  │  {details}" if details else self.timing
        progress(palette, self.message, timing, success=self.success)


def stats_row(label, number, details, width):
    # The first row is already on screen when the second arrives. Use the same
    # column stops for both, but don't add padding that would force a wrap.
    tag = f"[{label:<6} #{number}]"
    cells = details.split(" │ ")
    padded = cells.copy()
    for i, size in enumerate((13, 16, 34, 36)[:len(cells) - 1]):
        padded[i] = cells[i].ljust(size)
    row = " │ ".join([tag, *padded])
    return row if len(row) + 2 <= width else " │ ".join([tag, *cells])


def editor_prompt(prompt, slots, width):
    # Keep the reserved rows inside the editor's layout. A redraw can fill
    # them without scrolling or touching the current input buffer.
    fragments = FormattedText()
    if slots:
        for line in slots.values():
            tag, end, metrics = textwrap.fill(line, max(1, width)).partition("]")
            fragments.append(("class:fg.primary", tag + end))
            fragments.append(("class:ui.muted", metrics + "\n"))
        fragments.append(("", "\n"))  # Separate results from the input.
    fragments.append(("class:ui.header", prompt))
    return fragments


class ProfileRows:
    """Remember where completed prompts left their blank statistics rows."""

    def __init__(self, size):
        self.size = size
        self.row = 0
        self.anchors = {}
        self.current = None

    def begin_prompt(self, pending):
        # A query gets a new slot only once. Older queries already have a
        # reserved line in the transcript, not under the most recent result.
        self.anchors = {k: v for k, v in self.anchors.items() if k in pending}
        number, self.current = self.current, None
        return {number: ""} if number in pending else {}

    def advance(self, line):
        if self.anchors:
            plain = re.sub(r"\033\[[0-9;]*m", "", line)
            cells = wcswidth(plain)
            if cells < 0 or (cells > self.size.columns and cells != len(plain)):
                # Do not guess where a wide character wrapped at the margin.
                self.anchors.clear()
            else:
                self.row += max(1, (cells + self.size.columns - 1) // self.size.columns)
                if self.row - max(self.anchors.values()) >= self.size.rows:
                    self.anchors.clear()

    def submitted(self, slots, height):
        if slots:
            number, line = next(iter(slots.items()))
            if not line:
                self.anchors[number] = self.row
            self.row += max(1, len(textwrap.wrap(line, self.size.columns))) + 1
        self.row += height

    def offset(self, number, width, available):
        anchor = self.anchors.pop(number, None)
        if anchor is not None and width == self.size.columns and 0 < self.row - anchor <= available:
            return self.row - anchor
        return None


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
        self.profile_rows = None

    def result_line(self, line):
        if self.profile_rows:
            self.profile_rows.advance(line)
        print(line)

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
        rows = self.profile_rows
        if rows and rows.current is not None:
            # Multiple statements submitted together have no prompt between them.
            rows.submitted({rows.current: ""}, 0)
            rows.current = None
            status("\n")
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
        if pending is not None:
            if self.in_editor and self.db.engine == "clickhouse" and stats is not None:
                fields = [pending.message, pending.timing]
                if stats.result is not None:
                    fields.append(stats.result.summary(table=True))
                number = stats.track()
                row = stats_row("query", number, " │ ".join(fields), shutil.get_terminal_size().columns)
                if rows:
                    rows.advance("  " + row)
                    rows.current = number
                marker = "" if pending.success else "  "
                tag, metrics = row.split(" │ ", 1)
                progress(self.diagnostics, marker + tag, "│ " + metrics, success=pending.success)
            else:
                details = stats.result.summary() if stats is not None and stats.result is not None else ""
                pending.show(self.diagnostics, details)
        if stats is not None:
            if stats.warning and stats.warning != self.last_stats_warning:
                message = f"{stats.label} stats unavailable: {stats.warning}."
                if rows:
                    rows.advance(message)
                progress(self.diagnostics, message)
            self.last_stats_warning = stats.warning
        if self.in_editor and not (self.db.engine == "clickhouse" and stats is not None and stats.pending):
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
                    self.result_line(self.palette.paint("fg.primary", safe_text(line)))
            formatting += perf_counter() - before
        truncated = next(result.rows, None) is not None
        elapsed = perf_counter() - started - formatting
        if result.text_column is None:
            headers = tuple(clip(name, width) for name in result.columns[:opts.max_columns])
            for line in table_lines(headers, rows, self.palette):
                self.result_line(line)
        if result.text_column is None and len(result.columns) > opts.max_columns:
            message = f"Showing first {opts.max_columns:,} of {len(result.columns):,} columns."
            if self.profile_rows:
                self.profile_rows.advance(message)
            progress(self.diagnostics, message)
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
                elif command in (r"\import", r"\export"):
                    if export is not None:
                        raise ClientError(f"cannot combine {command} with --output")
                    base = self.sources[-1].parent if self.sources else Path.cwd()
                    target, path, fmt, transform = parse_command(sql, self.db, base)
                    started = perf_counter()
                    if command == r"\import":
                        count = import_file(self.db, target, path, fmt, transform)
                        action = "Processed" if transform else "Imported"
                    else:
                        with export_to(path, fmt, transfer=True) as output:
                            self.run(target, output)
                        count = output.count
                        action = "Exported"
                    if self.profile_rows:
                        self.profile_rows.anchors.clear()
                    unit = "input row(s)" if transform else "row(s)"
                    progress(self.diagnostics, f"{action} {count:,} {unit}.",
                             f"Elapsed: {perf_counter() - started:.3f}s.", success=True)
                elif label is None and sql.lower() in (r"\quit", r"\q"):
                    return False
                elif label is None and sql.lower() in (r"\help", r"\?"):
                    if self.profile_rows:
                        self.profile_rows.anchors.clear()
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
        stats = self.db.statement_stats if self.db.engine == "clickhouse" else None
        shared_terminal = stats is not None and sys.stderr.isatty() and sys.stdout.isatty() and (
            os.path.samestat(os.fstat(sys.stdout.fileno()), os.fstat(sys.stderr.fileno()))
        )

        def render_prompt():
            size = get_app().output.get_size()
            if self.profile_rows and size != self.profile_rows.size:
                self.profile_rows.anchors.clear()
            return editor_prompt(prompt, slots, size.columns)

        async def show_profile(number, details, *, remote):
            label = "remote" if remote else "stats"
            line = "  " + stats_row(label, number, details, get_app().output.get_size().columns)
            if number in slots:
                slots[number] = line
                get_app().invalidate()
            else:
                tag, end, metrics = line.partition("]")
                text = self.diagnostics.paint("fg.primary", tag + end) + self.diagnostics.paint("ui.muted", metrics)
                if not self.profile_rows:
                    await run_in_terminal(lambda: status(text))
                    return
                app = get_app()
                size = app.output.get_size()
                screen = app.renderer.last_rendered_screen
                if not screen or len(line) > size.columns:
                    return
                available = size.rows - screen.height
                if app.renderer.height_is_known:
                    available = min(available, app.renderer.rows_above_layout)
                offset = self.profile_rows.offset(number, size.columns, available)
                if offset is None:
                    return  # The original row is no longer safely addressable.

                def fill_previous_row():
                    # run_in_terminal parks the cursor at the start of the prompt.
                    output = app.output
                    output.cursor_up(offset)
                    output.write_raw(text + "\r")
                    output.cursor_down(offset)
                    output.flush()

                await run_in_terminal(fill_previous_row)

        def watch_profiles():
            if stats is not None and stats.pending:
                get_app().create_background_task(stats.follow(self.db.conn, show_profile))

        if shared_terminal:
            @keys.add("c-l")
            def clear(event):
                self.profile_rows.anchors.clear()
                event.app.renderer.clear()

        @keys.add("enter")
        def enter(event):
            buffer = event.current_buffer
            if ready_to_run(buffer.text, self.db.engine, backslash_escapes=self.db.backslash_escapes):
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

        lexer = LEXERS[self.db.engine]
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
            slots = {}
            if shared_terminal:
                size = session.app.output.get_size()
                if not self.profile_rows or self.profile_rows.size != size:
                    self.profile_rows = ProfileRows(size)
                slots = self.profile_rows.begin_prompt({item.number for item in stats.pending.values()})
            try:
                value = session.prompt(render_prompt, pre_run=watch_profiles)
            except EOFError:
                return
            except KeyboardInterrupt:
                if self.profile_rows:
                    self.profile_rows.anchors.clear()
                continue
            if self.profile_rows:
                info = session.app.layout.current_window.render_info
                if info and self.profile_rows.size == session.app.output.get_size():
                    self.profile_rows.submitted(slots, info.window_height)
                else:
                    self.profile_rows.anchors.clear()
            try:
                if not self.execute(value, export, record=not self.options.no_history):
                    return
            except ScriptError:
                raise
            except (KeyboardInterrupt, *USER_ERRORS) as exc:
                if self.profile_rows:
                    self.profile_rows.anchors.clear()
                    self.profile_rows.current = None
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
    for heading, discover in (("MySQL profiles", mysql_names), ("PostgreSQL services", service_names),
                              ("ClickHouse services", clickhouse_services)):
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
    print("\nConnect with sqlc NAME, sqlc --engine ENGINE NAME, or sqlc --service NAME.")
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
                if options.engine in (None, "postgres"):
                    names.extend(service_names())
                if options.engine in (None, "clickhouse"):
                    names.extend(clickhouse_services())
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
            raise ClientError("--stats is available only for MySQL, PostgreSQL and ClickHouse")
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
