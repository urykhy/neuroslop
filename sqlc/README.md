# sqlc

An interactive client for SQLite, MySQL, PostgreSQL 17+, and ClickHouse 26+, with compact
ClickHouse-style tables and local SQL scripts and exports.

## Install and run

```bash
uv sync --locked                 # Creates the Python 3.13 environment in .venv
uv run sqlc --help
uv run sqlc                      # List configured profiles and services
uv run sqlc ./app.db             # Existing SQLite database, with or without a .db suffix
uv run sqlc --create ./new.db    # Explicitly create a SQLite database
uv run sqlc :memory:
uv run sqlc 'postgresql:///analytics'
uv run sqlc --service reporting  # A named service in ~/.pg_service.conf
uv run sqlc 'mysql://user@db.example/shop'
uv run sqlc 'clickhouse://localhost:8123/default'
uv run sqlc warehouse --stats    # A named service in ~/.clickhouse_service.conf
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

### ClickHouse named services

```ini
# ~/.clickhouse_service.conf (chmod 600)
[warehouse]
host=db.example.com
secure=true
port=8443
database=analytics
user=reader
password=your_password
```

Connect with `sqlc warehouse`. Use `sqlc --engine clickhouse warehouse` to
resolve a name collision, and `sqlc --engine clickhouse --list-services` to
list only ClickHouse names. `$CLICKHOUSE_SERVICE_FILE` selects another file.
`--host`, `--port`, `--user` and `--database` override service settings.

`clickhouse://` uses HTTP (default port 8123). Use `clickhouses://` or
`secure=true` for verified HTTPS (default port 8443). HTTP sends credentials
and SQL unencrypted. Use HTTPS outside trusted local networks. The client
uses the HTTP interface, not the native TCP port. `USE`, `SET` and temporary
tables share an HTTP session. Omit SQL `FORMAT` clauses: sqlc requests
positional JSON rows for previews and local exports. Ctrl+C attempts to
cancel the running query with `KILL QUERY`; it does not undo writes.

## Editor and result previews

- **Enter** runs the entire buffer from any cursor position if the SQL ends
  in a semicolon (trailing comments are fine). Otherwise it inserts a newline.
  **Alt+Enter**
  runs the buffer without a semicolon or submits a client command. **Ctrl+C**
  clears the input or interrupts a running query. **Ctrl+D** exits on an empty
  prompt. See `\help`, `\quit`, and `\source FILE`.
- **Up/Down** recall interactive history. Queries are saved separately for each
  SQLite file or network server/database/login, under `$XDG_STATE_HOME/sqlc/history`
  (default `~/.local/state/sqlc/history`). MySQL and ClickHouse `USE` switch the active history;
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

### ClickHouse statement statistics

`sqlc warehouse --stats` appends server time, rows and bytes read or written,
read throughput and reported memory usage (when available) to the elapsed-time line on
stderr. The client reads `X-ClickHouse-Summary` without rerunning the query.
With `--stats`, `wait_end_of_query=1` makes the
server buffer results, potentially on disk, so the header covers the entire
query. Leave `--stats` off to stream previews as soon as possible.

In the interactive editor, the immediate summary has a query number. While
the prompt is open, sqlc checks `system.query_log` in the background after
about 8–10 seconds, allowing the server to flush logs naturally. It retries
missing entries for up to 30 seconds from query completion. The follow-up
fills a reserved row above the prompt without changing your input. A blank
line separates the statistics from the prompt. If you run another query first,
sqlc updates the earlier query's own row while it is still visible. It skips
the update if the row has scrolled away, the terminal was resized, or the
statistics would wrap over later output.

```text
✔ [query  #1] │ 100 row(s).   │ Elapsed: 0.008s. │ Read: 400 rows, 82.1 KiB           │ Server: 0.006s  68,600 rows/s        │ Memory: 9.1 MiB
  [remote #1] │ Hosts: 2      │ Parts: 12/12     │ Granules: 4/102 (96.1% skipped)    │ Local CPU: 4.21 ms (0.42 avg cores)  │ Remote CPU: 11.47 ms

clickhouse:analytics>
```

Batch runs (`--source` or piped SQL) print only the immediate summary.
Exiting never waits for pending statistics. sqlc does not force any log flush.

`Parts: 6/120` means ClickHouse selected 6 of 120 MergeTree
data parts (`SelectedParts` versus `SelectedPartsTotal`). `Granules: 2/1,024 (99.8% skipped)` means
ClickHouse selected 2 of 1,024 MergeTree granules (`SelectedMarks` versus
`SelectedMarksTotal`). These are query-wide counts, not a per-index breakdown.
`CPU: 250.00 ms (2.50 avg cores)` means 250 ms of CPU time across threads
over 100 ms of wall time. This is average core usage, not a percentage of
the server's capacity. The ratio is `OSCPUVirtualTimeMicroseconds / 1000 /
query_duration_ms` and is omitted when the duration rounds down to zero.

For Distributed tables, optionally set `cluster=my_cluster` in the ClickHouse
service. This adds a batched `clusterAllReplicas` lookup for direct child
queries with matching initial query IDs. Remote parts and granules fill in
missing coordinator counters. When remote entries are available, `[remote #N]`
replaces `[stats #N]`. `Local CPU` is coordinator time and `Remote CPU` is
worker time, reported separately. Remote counts cover only hosts with visible log
entries and may be partial. Missing permissions or unavailable counters omit
the corresponding fields.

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

## Local imports and exports

Use the same commands with SQLite, MySQL, PostgreSQL and ClickHouse. Put each
command on its own line. In the editor, press **Alt+Enter** to run it.

```text
\import events FROM 'new events.csv'
\export events TO events.csv.gz
\export (SELECT id, name FROM events ORDER BY id) TO report.tsv
\import analytics.events FROM events.jsonl
```

Files are **local to sqlc**, not the server. Relative paths start at the
current directory, or the containing script's directory for `\source` and
`--source`. Quote paths with spaces. Use double quotes for unusual table
names, e.g. `\export main."order details" TO details.csv`.

- Imports append to an **existing table** in the current session. CSV and
  TSV require a header with distinct column names, in any order. An unquoted
  empty field means SQL `NULL`; `""` means an empty string. `\export` quotes
  non-null fields to preserve that distinction. Values are text and the
  database handles conversion. Binary and complex types may need explicit
  conversion; these files are not database backups.
- JSON Lines (`.jsonl` or `.ndjson`) expects one object per line, with the
  same keys on every line. All formats use UTF-8 and accept a `.gz` suffix.
- Exports stream the full table or single query result without preview limits.
  They never overwrite a file or publish a partial result. Do not combine
  either command with `--output`.
- SQLite uses a savepoint and PostgreSQL uses `COPY FROM STDIN`. MySQL uses
  batched inserts and ClickHouse streams an HTTP insert. **MySQL and ClickHouse
  can retain earlier rows after a failure or cancellation.** Check before
  retrying. For transactional MySQL tables, use `BEGIN` and `COMMIT` or
  `ROLLBACK` to control the import.

### Transform rows during import

Append a single `SELECT` to `\import`. Refer to file columns by name in
`input`. The result column names determine which destination columns to
populate, so give expressions an `AS` alias. Omitted columns follow the
database's default and constraint rules, just as with a plain import.

For example, given a ClickHouse CSV with `user_id`, `raw_time`, `label` and
other fields you don't need:

```text
\import events FROM events.csv \
  SELECT toUInt64(user_id) AS id, parseDateTimeBestEffort(raw_time) AS created_at, trim(label) AS name \
  FROM input WHERE raw_time IS NOT NULL
```

Keep the command on one line or end each continued line with `\`. Without
that marker, a following `SELECT` runs separately. Use the connected database's
SQL dialect. For example, to convert Unix seconds in SQLite:

```text
\import events FROM events.csv SELECT datetime(ts, 'unixepoch') AS created_at FROM input
```

Input fields are text or SQL `NULL`; JSON strings are unquoted, and other
non-null JSON values become JSON text. Progress counts **input rows**, before
filtering or aggregation. Omit the `SELECT` to use the direct import path.

- **ClickHouse** streams records over HTTP directly into `INSERT ... SELECT`
  using `input()`, without a staging table. A zero-row `null()` query discovers
  output names before upload. sqlc decompresses `.gz`, removes the UTF-8 BOM
  and CSV/TSV header if present, and validates rows without reformatting them.
  Reference `input` only once: the stream cannot be rewound. A late file or
  conversion error can leave earlier rows inserted.
- **SQLite, PostgreSQL and MySQL** load the full file into a temporary table
  on the database server, then run `INSERT ... SELECT`. They require temporary
  table privileges, CTE support and enough temporary storage.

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
SQLC_TEST_CLICKHOUSE_URI='clickhouse://localhost:8123/default' \
SQLC_TEST_MYSQL_URI='mysql://tester@localhost/sqlc_test?socket=/path/to/mysql.sock' \
uv run --locked pytest -m integration
```
