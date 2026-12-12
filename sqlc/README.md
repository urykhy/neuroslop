# sqlc

An interactive client for SQLite, MySQL, and PostgreSQL 17+, with compact
ClickHouse-style tables and local SQL scripts and exports.

## Install and run

```bash
uv sync --locked                 # Creates the Python 3.13 environment in .venv
uv run sqlc --help
uv run sqlc                      # List configured MySQL profiles and PostgreSQL services
uv run sqlc ./app.db             # Existing SQLite database, with or without a .db suffix
uv run sqlc --create ./new.db    # Explicitly create a SQLite database
uv run sqlc :memory:
uv run sqlc 'postgresql:///analytics'
uv run sqlc --service reporting  # A named service in ~/.pg_service.conf
uv run sqlc 'mysql://user@db.example/shop'
uv run sqlc nextcloud
```

No additional Debian packages are needed for the core client when `uv` is
available. PostgreSQL `SHOW CREATE TABLE` additionally uses a `pg_dump` at
least as new as the server. On Debian 13 for PostgreSQL 17:

```bash
sudo apt install --no-install-recommends postgresql-client-17
```

For PostgreSQL 18 or later, install a compatible `pg_dump` from a repository
that provides it and use `--pg-dump /path/to/pg_dump` if it is not the first
one on `PATH`. Other PostgreSQL commands do not depend on `pg_dump`.

### MySQL profiles

```ini
# ~/.my.cnf (keep permissions restrictive, e.g. chmod 600)
[client]
user = local_user

[client_nextcloud]
host = db.example
database = nextcloud
user = nextcloud_reader
password = your_password
ssl-mode = VERIFY_IDENTITY
```

`sqlc nextcloud` overlays `[client_nextcloud]` on `[client]`. Explicit flags
override both. A host or port at a higher precedence takes priority over an
inherited Unix socket unless a socket is also specified at that level. Use
`--list-profiles` to list names, `--my-cnf` to select another option file, and
`--engine mysql` without a target to use just `[client]`. Profiles must be
defined directly in the selected file (`!include` is not expanded).
The startup list and `--list-profiles` omit entries without a nonempty `host`
(including an inherited host). Socket-only profiles still work by name.

A MySQL URI never inherits profile credentials; supported query options are
`socket`, `charset`, and `ssl-mode`. Prefer profiles or PostgreSQL `.pgpass`
over putting passwords in command arguments.
If a bare name matches both a profile and a file, use `./name` for the file or
`--engine mysql name` for the profile.

### PostgreSQL named services

```ini
# ~/.pg_service.conf
[reporting]
host=db.example.com
port=5432
dbname=analytics
user=reader
sslmode=verify-full
```

Use `uv run sqlc reporting` or `uv run sqlc --service reporting`.
`--list-services` lists names without connection settings. Discovery uses
`~/.pg_service.conf` (or `$PGSERVICEFILE`) and also checks `pg_service.conf`
in `$PGSYSCONFDIR` if set. Explicit `--service` delegates lookup to libpq,
including its system-wide defaults. libpq also handles `.pgpass` and
`PGSERVICE`; explicit flags such as `--dbname` override service defaults.
Keep passwords in `.pgpass` rather than the service file. Use `--service reporting`
if the name also matches a MySQL profile or file.

## Editor and result previews

- At the end of the buffer, **Enter** runs SQL that ends in a semicolon
  (trailing comments are fine). Otherwise it inserts a newline. **Alt+Enter**
  runs the buffer without a semicolon or submits a client command. **Ctrl+C**
  clears the input or interrupts a running query. **Ctrl+D** exits on an empty
  prompt. See `\help`, `\quit`, and `\source FILE`.
- **Up/Down** recall interactive history. Queries are saved separately for each
  SQLite file or network server/database/login, under `$XDG_STATE_HOME/sqlc/history`
  (default `~/.local/state/sqlc/history`). MySQL `USE` switches the active history;
  each statement in a multiline buffer belongs to the database where it started.
  In-memory SQLite history lasts only for the session, and script contents are
  not recorded. Use `--no-history` to turn off recall and recording. Obvious
  password statements are skipped, but use `--no-history` for sensitive queries.
- After `FROM`, `JOIN`, `UPDATE`, `INTO`, or `SHOW CREATE TABLE`, press **Tab**
  to complete table and view names. For example, type `SELECT * FROM ord` or
  `SELECT * FROM public.ord` and press **Tab**. Simple names are inserted without
  quotes; names that need quoting keep their quotes. Unqualified names follow the
  PostgreSQL search path or the selected MySQL database. MySQL temporary tables
  aren’t listed by its catalog.
- The terminal displays up to **1,000 rows per result set**. Use `--max-rows`,
  `--max-columns`, or `--max-cell-width` to adjust the preview. Color defaults
  to terminal-only and respects `NO_COLOR`; override it with `--color`.
- The client does not add a SQL `LIMIT`. It fetches incrementally, displays
  a preview and discards unread rows before the next statement. That drain
  can still take time; it preserves writes with `RETURNING` and lets the client
  detect late server errors. Use a SQL `LIMIT` or database statement timeout
  when server work or network traffic needs bounding. A single value must
  still fit in the driver's memory.
- MySQL `SHOW CREATE TABLE` prints the full definition as multiline SQL,
  without the grid's column-width limit. Exports retain the native result columns.
- PostgreSQL text `EXPLAIN` plans print as plain text with their indentation and
  full line widths. Ordinary result cells still use the grid's column-width limit.
- Timing and progress go to stderr. A truncated result reports time to the
  preview, not time to finish the statement. Ctrl+C can leave an explicit
  PostgreSQL transaction failed until `ROLLBACK`. If MySQL loses its socket
  during interruption, the client exits and does not reconnect or retry a
  statement whose outcome might be unknown.

### MySQL statement statistics

Run `uv run sqlc nextcloud --stats` to print **rows examined** and **peak
instrumented memory** alongside elapsed time after each successful statement,
on stderr. For a truncated display the summary still waits for the full result
to be consumed.
This does not rerun your query or report disk I/O or host RAM.

This requires a MySQL server with `ROWS_EXAMINED` and `MAX_TOTAL_MEMORY` in
`performance_schema.events_statements_history` (for example MySQL 8.4), an
enabled statement-history consumer and statement instruments, and SELECT
access to that table. `sqlc` opens a second connection to read the metrics
without changing `ROW_COUNT()` or other session diagnostics. If instrumentation
or the second connection is unavailable, the query still runs normally.

### PostgreSQL statement statistics

Run `uv run sqlc --service reporting --stats` to append server rows, shared
block hits and reads, temporary blocks, and WAL bytes to
the elapsed-time line. An administrator must add `pg_stat_statements` to
`shared_preload_libraries`, restart PostgreSQL, and run
`CREATE EXTENSION pg_stat_statements;` in the target database. Query ID
computation and activity tracking must be enabled (`compute_query_id = auto`
or `on`; `track_activities = on`), and the login needs read access to the
extension. Use the extension version shipped with PostgreSQL 17 or later.

`sqlc` uses a second connection to compare counters before and after the
statement without rerunning it or fetching stored query text. It only reports
a delta for one execution. If another session executes the same normalized
statement in that interval, or the counters reset or are evicted, the stats
may be unavailable. Reconnect after changing the session role to resume
profiling. These counters do not report peak memory or physical disk reads.

### PostgreSQL discovery

`SHOW TABLES`, `SHOW VIEWS`, `SHOW SCHEMAS`, `SHOW DATABASES`,
`DESCRIBE [schema.]table`, and `SHOW CREATE TABLE [schema.]table` work as
client commands. The aliases are `\dt`, `\dv`, `\dn`, `\l`, and
`\d [schema.]table`. Table and view listings follow the current search path;
native commands such as `SHOW search_path` still go to PostgreSQL.

`SHOW CREATE TABLE` displays reconstructed, table-scoped `pg_dump` DDL,
including associated indexes and constraints as applicable. It omits SQL comments
and blank separators, but keeps executable `COMMENT ON` statements and whitespace
inside quoted values. It is not the original DDL or a dump of all dependencies.
It runs in a separate connection,
so finish any open transaction first; temporary tables aren’t supported.

### Theme overrides

Put overrides in `~/.config/sqlc/theme.toml` (or `$XDG_CONFIG_HOME/sqlc/theme.toml`),
or select a file with `--theme PATH`. Only the specified fields change:

```toml
background = true  # Opt in to bg.primary; otherwise inherit the terminal background.

[tokens."ui.header"]
hex = "#3DDBD9"
ansi = 14
bold = true

[tokens."data.null"]
italic = false
```

Available tokens are `bg.primary`, `fg.primary`, `ui.border`, `ui.muted`,
`ui.header`, `syntax.keyword`, `syntax.function`, `data.string`, `data.number`,
`data.boolean`, `data.null`, `status.success`, and `status.error`. Each accepts
`hex` (`#RRGGBB`), `ansi` (0–15 or `"default"`), `bold`, and `italic`. `bg.primary`
uses its color fields only. Force a palette with `--color-depth ansi` or
`--color-depth truecolor`; by default `COLORTERM=truecolor` or `24bit` selects
true color and other terminals use the ANSI fallback. `NO_COLOR` and
`--color never` disable styling (`--color always` explicitly forces it).
Export files never get terminal styling.

## SQL scripts and client-side files

```bash
uv run sqlc nextcloud --source report.sql
uv run sqlc ./app.db --source report.sql --output report.csv
uv run sqlc 'postgresql:///analytics' --source report.sql --output report.jsonl
printf 'select 1 as n;\n' | uv run sqlc :memory:
```

`--source -` also reads stdin. Relative nested `\source` paths are relative to
the parent script. The first script error exits the client with a nonzero
status and reports the file and statement line. This includes scripts sourced
from the editor. Normal interactive query errors leave the prompt open.
The client uses autocommit by default and honors explicit transactions; a
script failure does not roll back prior committed statements.

Scripts are UTF-8 SQL, not drop-in `mysql` or `psql` scripts. SQLite trigger
bodies and PostgreSQL dollar-quoted bodies are supported; MySQL `DELIMITER`,
PostgreSQL `COPY`, and unsupported backslash commands are rejected. Use
dollar quoting for PostgreSQL function bodies containing statement delimiters;
MySQL `ANSI_QUOTES` mode is not recognized by the script lexer.

`--output` requires batch input and exactly one result set. It streams all
rows to CSV, TSV, or JSON Lines (`--format` to override the file extension).
It never overwrites an existing file or publishes a partial export. CSV and
TSV include a header and represent `NULL` as an empty field. JSON Lines uses
named fields (aliases must be unique), retains JSON `null`, and writes types
such as decimals and timestamps as strings. BLOBs use `0x`-prefixed hex.

## Tests

```bash
uv run --locked ruff check
uv run --locked pytest
```

Live tests are skipped unless you point them at disposable databases:

```bash
SQLC_TEST_PG_DSN='postgresql:///sqlc_test' \
SQLC_TEST_PG_DUMP=/usr/lib/postgresql/17/bin/pg_dump \
SQLC_TEST_MYSQL_URI='mysql://tester@localhost/sqlc_test?socket=/path/to/mysql.sock' \
uv run --locked pytest -m integration
```
