"""Local, line-oriented import and export commands."""

import csv
import gzip
import json
import re
import shlex
import zlib
from contextlib import closing, contextmanager, nullcontext, suppress
from io import StringIO
from itertools import batched
from pathlib import Path
from uuid import uuid4

from .errors import ClientError
from .metadata import IDENT, RELATION
from .scripts import statements


def identifier(name, engine):
    if not name or "\0" in name:
        raise ClientError("expected a nonempty column or table name")
    quote = "`" if engine in ("mysql", "clickhouse") else '"'
    if engine == "clickhouse":
        name = name.replace("\\", "\\\\")
    return quote + name.replace(quote, quote * 2) + quote


def parse_command(text, db, base):
    command, *args = text.removesuffix(";").split(maxsplit=1)
    importing = command.lower() == r"\import"
    source = RELATION if importing else rf"{RELATION}|\(.*\)"
    keyword = "FROM" if importing else "TO"
    match = re.fullmatch(rf"({source})\s+{keyword}\s+(.+)", args[0] if args else "", re.IGNORECASE | re.DOTALL)
    transform = None
    try:
        if importing and match:
            # Only the path uses shell quoting. Preserve SQL literals and identifiers.
            stream = StringIO(match[2])
            lexer = shlex.shlex(stream, posix=True)
            lexer.whitespace_split = True
            lexer.commenters = ""
            paths = [lexer.get_token()]
            transform = stream.read().strip() or None
        else:
            paths = shlex.split(match[2]) if match else []
    except ValueError as exc:
        raise ClientError(f"invalid file path: {exc}") from None
    if len(paths) != 1 or not paths[0] or "\0" in paths[0]:
        raise ClientError(r"usage: \import TABLE FROM FILE [SELECT ... FROM input]" if importing else
                          r"usage: \export TABLE TO FILE or \export (SELECT ...) TO FILE")
    if transform:
        parts = list(statements(transform, db.engine, backslash_escapes=db.backslash_escapes))
        if len(parts) != 1 or not re.match(r"SELECT\b", parts[0].text, re.IGNORECASE):
            raise ClientError(r"\import requires a single SELECT ... FROM input")
        transform = parts[0].text.removesuffix(";")
    path = base / Path(paths[0]).expanduser()
    plain = path.with_suffix("") if path.suffix.lower() == ".gz" else path
    fmt = plain.suffix.lower().lstrip(".")
    if fmt not in ("csv", "tsv", "jsonl", "ndjson"):
        raise ClientError("expected .csv, .tsv, .jsonl or .ndjson, optionally followed by .gz")
    target = match[1]
    if target.startswith("("):
        sql = target[1:-1].strip()
        parts = list(statements(sql, db.engine, backslash_escapes=db.backslash_escapes))
        if len(parts) != 1 or not re.match(r"(?:SELECT|WITH|VALUES)\b", parts[0].text, re.IGNORECASE):
            raise ClientError(r"\export requires a single SELECT, WITH or VALUES query")
        target = parts[0].text
    else:
        names = []
        for name in re.findall(IDENT, target):
            if name.startswith('"'):
                name = name[1:-1].replace('""', '"')
            elif db.engine == "postgres":
                name = name.lower()
            names.append(identifier(name, db.engine))
        target = ".".join(names)
        if not importing:
            target = "SELECT * FROM " + target
    return target, path, "jsonl" if fmt == "ndjson" else fmt, transform


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def records(file, fmt):
    if fmt == "jsonl":
        for number, line in enumerate(file, 1):
            try:
                obj = json.loads(line, object_pairs_hook=unique_object)
            except (ValueError, RecursionError) as exc:
                raise ClientError(f"invalid JSON on line {number}: {exc}") from None
            if not isinstance(obj, dict) or not obj:
                raise ClientError(f"expected a JSON object on line {number}")
            if number == 1:
                columns = list(obj)
                keys = set(columns)
                yield columns
            if obj.keys() != keys:
                raise ClientError(f"different JSON columns on line {number}")
            yield tuple(obj[key] for key in columns)
        return
    reader = csv.reader(file, delimiter="\t" if fmt == "tsv" else ",", strict=True, quoting=csv.QUOTE_NOTNULL)
    columns = next(reader, [])
    yield columns
    for row in reader:
        if not row and len(columns) == 1:
            row = [None]
        if len(row) != len(columns):
            raise ClientError(f"expected {len(columns)} fields on line {reader.line_num}, got {len(row)}")
        yield tuple(row)


@contextmanager
def sqlite_savepoint(conn):
    with closing(conn.cursor()) as cursor:
        cursor.execute("SAVEPOINT sqlc_import")
        try:
            yield cursor
            cursor.execute("RELEASE sqlc_import")
        except BaseException:
            if conn.in_transaction:
                cursor.execute("ROLLBACK TO sqlc_import")
                cursor.execute("RELEASE sqlc_import")
            raise


def insert(db, table, columns, rows):
    fields = ", ".join(identifier(name, db.engine) for name in columns)
    destination = f"{table} ({fields})"
    if db.engine == "clickhouse":
        def chunks():
            for batch in batched(rows, 500):
                yield "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in batch).encode()

        sql = f"INSERT INTO {destination} FORMAT JSONCompactEachRow"
        with db.conn.query(sql, data=chunks()) as (headers, _):
            if headers:
                raise ClientError("unexpected ClickHouse insert response")
    elif db.engine == "postgres":
        with db.conn.cursor() as cursor, cursor.copy(f"COPY {destination} FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
    elif db.engine == "sqlite":
        placeholders = ", ".join("?" for _ in columns)
        with sqlite_savepoint(db.conn) as cursor:
            cursor.executemany(f"INSERT INTO {destination} VALUES ({placeholders})", rows)
    else:
        placeholders = ", ".join("%s" for _ in columns)
        sql = f"INSERT INTO {destination.replace('%', '%%')} VALUES ({placeholders})"
        try:
            with db.conn.cursor() as cursor:
                for batch in batched(rows, 500):
                    cursor.executemany(sql, batch)
        except KeyboardInterrupt:
            db.close()
            raise
        finally:
            if not db.conn.open:
                db.disconnected = True


def transform_fields(db, query):
    # Ask the engine for aliases and expanded stars without fetching data.
    result, = db.results(f"SELECT * FROM ({query}) AS sqlc_output LIMIT 0")
    names = result.columns
    if not names or len(set(names)) != len(names):
        raise ClientError("import SELECT requires distinct output column names")
    return ", ".join(identifier(name, db.engine) for name in names)


def clickhouse_transform(db, table, columns, transform, fmt, chunks):
    structure = ", ".join(f"{identifier(name, db.engine)} Nullable(String)" for name in columns)
    # The quoted identifiers are themselves inside a ClickHouse string literal.
    structure = structure.replace("\\", "\\\\").replace("'", "''")

    def query(function):
        return f"WITH input AS (SELECT * FROM {function}('{structure}')) {transform}\n"

    # input() is only legal in INSERT SELECT. null() exposes the same schema
    # for the metadata probe without reading the stream or creating a table.
    fields = transform_fields(db, query("null"))
    if fmt == "jsonl":
        wire_format = "JSONEachRow"
        settings = {"input_format_json_read_objects_as_strings": 1, "input_format_json_read_arrays_as_strings": 1,
                    "input_format_json_read_bools_as_strings": 1, "input_format_json_read_numbers_as_strings": 1}
    else:
        # sqlc TSV uses CSV quoting with a tab delimiter, not ClickHouse escapes.
        wire_format = "CSV"
        settings = {"format_csv_delimiter": "\t" if fmt == "tsv" else ",", "format_csv_allow_single_quotes": 0,
                    "input_format_csv_detect_header": 0, "input_format_csv_trim_whitespaces": 0,
                    "format_csv_null_representation": "", "input_format_csv_empty_as_default": 1}
        if fmt == "tsv":
            settings["input_format_csv_allow_whitespace_or_tab_as_delimiter"] = 1
    sql = f"INSERT INTO {table} ({fields}) {query('input')}FORMAT {wire_format}"
    with db.conn.query(sql, data=chunks, **settings) as (headers, _):
        if headers:
            raise ClientError("unexpected ClickHouse insert response")


def transform_insert(db, table, columns, rows, transform):
    stage = "sqlc_input_" + uuid4().hex
    dtype = "LONGTEXT" if db.engine == "mysql" else "TEXT"
    definitions = ", ".join(f"{identifier(name, db.engine)} {dtype}" for name in columns)
    query = f"WITH input AS (SELECT * FROM {stage}) {transform}\n"
    temporary = "TEMPORARY " if db.engine == "mysql" else ""
    drop = f"DROP {temporary}TABLE {stage}"

    # A PostgreSQL error aborts the transaction, so roll back the temporary
    # table along with the import (using a savepoint inside an existing tx).
    if db.engine == "postgres":
        transaction = db.conn.transaction()
    elif db.engine == "sqlite":
        transaction = sqlite_savepoint(db.conn)
    else:
        transaction = nullcontext()
    with transaction:
        list(db.results(f"CREATE TEMPORARY TABLE {stage} ({definitions})"))
        try:
            insert(db, stage, columns, rows)
            fields = transform_fields(db, query)
            list(db.results(f"INSERT INTO {table} ({fields}) {query}"))
        except BaseException:
            if temporary and not db.disconnected:
                with suppress(Exception):  # Preserve the original import failure.
                    list(db.results(drop))
            raise
        list(db.results(drop))


def import_file(db, table, path, fmt, transform=None):
    count = 0
    opener = gzip.open if path.suffix.lower() == ".gz" else open
    try:
        with opener(path, "rt", encoding="utf-8-sig", newline="") as file:
            streaming = db.engine == "clickhouse" and transform is not None
            pending = bytearray()

            def capture_lines():
                for line in file:
                    pending.extend(line.encode())
                    yield line

            reader = records(capture_lines() if streaming else file, fmt)
            columns = next(reader, [])
            if not columns or not all(columns) or len(set(columns)) != len(columns):
                raise ClientError("import requires nonempty, distinct column names")

            if streaming:
                # JSON's first object supplied the keys and is also a data row.
                if fmt != "jsonl":
                    pending.clear()

                def chunks():
                    nonlocal count
                    for _ in reader:  # Keep row validation/counting, not re-serialization.
                        count += 1
                        if len(pending) >= 65536:
                            yield bytes(pending)
                            pending.clear()
                    if pending:
                        yield bytes(pending)

                clickhouse_transform(db, table, columns, transform, fmt, chunks())
                return count

            def rows():
                nonlocal count
                for row in reader:
                    count += 1
                    if fmt == "jsonl" and transform:
                        row = tuple(v if v is None or isinstance(v, str) else json.dumps(v) for v in row)
                    elif fmt == "jsonl" and db.engine != "clickhouse":
                        row = tuple(json.dumps(v) if isinstance(v, (list, dict)) else v for v in row)
                    yield row

            if transform:
                transform_insert(db, table, columns, rows(), transform)
            else:
                insert(db, table, columns, rows())
    except (csv.Error, EOFError, zlib.error, OverflowError) as exc:
        raise ClientError(f"{path}: import failed after {count} rows: {exc}") from None
    return count
