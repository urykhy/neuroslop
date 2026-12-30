"""Run the same transfer contracts on SQLite and each configured live engine."""

import json
import os
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import pytest

from sqlc_client import transfer
from sqlc_client.backends import DB_ERRORS, Database
from sqlc_client.errors import ClientError
from sqlc_client.targets import resolve

from .test_cli import run

LIVE = {
    "postgres": "SQLC_TEST_PG_DSN",
    "mysql": "SQLC_TEST_MYSQL_URI",
    "clickhouse": "SQLC_TEST_CLICKHOUSE_URI",
}


@pytest.fixture(params=["sqlite", *(pytest.param(engine, marks=pytest.mark.integration) for engine in LIVE)])
def engine(request):
    return request.param


@pytest.fixture
def dsn(engine):
    if engine == "sqlite":
        return ":memory:"
    variable = LIVE[engine]
    if not (value := os.environ.get(variable)):
        pytest.skip(f"set {variable} to a disposable database URI")
    return value


@pytest.fixture
def db(engine, dsn):
    target = resolve(dsn, None, Path("unused"))
    assert target.engine == engine
    with closing(Database(target, "pg_dump")) as connection:
        yield connection


@pytest.mark.parametrize("suffix", ["csv", "tsv.gz", "jsonl", "ndjson.gz"])
def test_round_trip_and_transform(tmp_path, engine, dsn, suffix):
    """Export once; both direct and converted imports must preserve field boundaries."""
    number, timestamp = {
        "sqlite": ("CAST(raw_id AS INTEGER)", "datetime(raw_time)"),
        "postgres": ("raw_id::bigint", "raw_time::timestamp"),
        "mysql": ("CAST(raw_id AS SIGNED)", "STR_TO_DATE(raw_time, '%Y-%m-%d %H:%i:%s')"),
        "clickhouse": ("toUInt64(raw_id)", "parseDateTimeBestEffort(raw_time)"),
    }[engine]
    if engine == "clickhouse":
        text, integer, moment, flag = "Nullable(String)", "UInt64", "DateTime", "String"
    else:
        text, integer, moment, flag = "TEXT", "BIGINT", "TIMESTAMP", "VARCHAR(10)"
    columns = f"raw_id {text}, raw_time {text}, note {text}, ignored {text}"
    when = "2024-02-29 12:34:56"
    special = 'β,"quoted"\tpart\nnext line'
    script = tmp_path / "roundtrip.sql"
    script.write_text(rf'''
        CREATE TEMPORARY TABLE raw_events ({columns});
        INSERT INTO raw_events VALUES
            ('1', '{when}', NULL, 'extra'), ('2', '{when}', '', 'extra'),
            ('3', '{when}', '{special}', 'extra'), ('4', '{when}', 'skip', 'extra');
        \export (SELECT note, ignored, raw_time, raw_id FROM raw_events) TO 'source file.{suffix}'
        CREATE TEMPORARY TABLE restored ({columns});
        \import restored FROM 'source file.{suffix}'
        \export (SELECT raw_id, note FROM restored ORDER BY raw_id) TO direct.jsonl
        CREATE TEMPORARY TABLE events (id {integer}, state {flag} DEFAULT 'new', label {text}, created_at {moment});
        \import events FROM 'source file.{suffix}' \
          SELECT note AS label, {timestamp} AS created_at, {number} AS id \
          FROM input WHERE raw_id <> '4';
        \export (SELECT * FROM events ORDER BY id) TO converted.jsonl
    ''')
    result = run(dsn, "--source", script)
    assert result.returncode == 0, result.stderr
    assert "Processed 4 input row(s)" in result.stderr
    direct = [json.loads(line) for line in (tmp_path / "direct.jsonl").read_text().splitlines()]
    assert direct == [{"raw_id": str(i), "note": note} for i, note in enumerate([None, "", special, "skip"], 1)]
    converted = [json.loads(line) for line in (tmp_path / "converted.jsonl").read_text().splitlines()]
    for row in converted:
        # Native Python datetimes serialize as ISO 8601; SQLite and ClickHouse return strings.
        row["created_at"] = row["created_at"].replace("T", " ")
    assert converted == [
        {"id": i, "state": "new", "label": note, "created_at": when}
        for i, note in enumerate([None, "", special], 1)
    ]


def fetch(db, sql):
    return [tuple(row) for result in db.results(sql) for row in result.rows]


def test_transform_across_batches(tmp_path, db):
    path = tmp_path / "large.csv"
    # Cross both the 500-row batch boundary and multiple 64 KiB HTTP chunks.
    path.write_text("bucket,padding\n" + "".join(f"{i % 3},{'x' * 100}\n" for i in range(2002)))
    types = "bucket String, n UInt64" if db.engine == "clickhouse" else "bucket TEXT, n BIGINT"
    list(db.results(f"CREATE TEMPORARY TABLE totals ({types})"))
    transform = "SELECT bucket, count(*) AS n FROM input GROUP BY bucket"
    assert transfer.import_file(db, "totals", path, "csv", transform) == 2002
    assert fetch(db, "SELECT bucket, n FROM totals ORDER BY bucket") == [("0", 668), ("1", 667), ("2", 667)]


@pytest.mark.parametrize("failure", ["malformed", "unknown_column"])
def test_failed_transform_can_retry_in_same_session(tmp_path, db, monkeypatch, failure):
    # Reuse the generated name: a leaked temporary table would break the retry.
    token = uuid4()
    monkeypatch.setattr(transfer, "uuid4", lambda: token)
    path = tmp_path / "data.csv"
    dtype = "String" if db.engine == "clickhouse" else "TEXT"
    list(db.results(f"CREATE TEMPORARY TABLE dest (label {dtype})"))
    if db.engine != "clickhouse":
        list(db.results("BEGIN"))
    list(db.results("INSERT INTO dest VALUES ('before')"))
    query = "SELECT upper(raw) AS label FROM input"
    if failure == "malformed":
        path.write_text("raw\nfirst\nsecond,extra\n")
        with pytest.raises(ClientError, match="line 3"):
            transfer.import_file(db, "dest", path, "csv", query)
    else:
        path.write_text("raw\nfirst\n")
        with pytest.raises((*DB_ERRORS, ClientError), match="missing_field"):
            transfer.import_file(db, "dest", path, "csv", "SELECT missing_field AS label FROM input")
    # An aborted HTTP upload can briefly hold the server session. Only poll
    # the read here; never issue a second write on an ambiguous outcome.
    deadline = monotonic() + 3
    while True:
        try:
            existing = fetch(db, "SELECT label FROM dest")
            break
        except ClientError as exc:
            if db.engine != "clickhouse" or "SESSION_IS_LOCKED" not in str(exc) or monotonic() >= deadline:
                raise
            sleep(0.05)
    assert existing == [("before",)]
    path.write_text("raw\nretry\n")
    assert transfer.import_file(db, "dest", path, "csv", query) == 1
    assert fetch(db, "SELECT label FROM dest ORDER BY lower(label)") == [("before",), ("RETRY",)]
    if db.engine != "clickhouse":
        list(db.results("ROLLBACK"))
        assert fetch(db, "SELECT label FROM dest") == []
