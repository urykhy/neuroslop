"""Optional live tests; point each DSN at an isolated test database."""

import csv
import gzip
import json
import os
import signal
from contextlib import closing
from pathlib import Path
from threading import Timer
from uuid import uuid4

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from sqlc_client.backends import Database, consume
from sqlc_client.history import history_path
from sqlc_client.targets import mysql_uri, resolve

from .test_cli import run, terminal

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(("variable", "types"), [
    ("SQLC_TEST_PG_DSN", "id INT, note TEXT"),
    ("SQLC_TEST_MYSQL_URI", "id INT, note TEXT"),
    ("SQLC_TEST_CLICKHOUSE_URI", "id UInt64, note Nullable(String)"),
])
def test_local_csv_transfer_in_current_session(tmp_path, variable, types):
    if not (dsn := os.environ.get(variable)):
        pytest.skip(f"set {variable} to a disposable database URI")
    source = tmp_path / "input.csv"
    output = tmp_path / "output.jsonl"
    source.write_text('note,id\n"one,two",1\n,2\n')
    result = run(dsn, sql=rf'''
        CREATE TEMPORARY TABLE local_transfer ({types});
        \import local_transfer FROM '{source}'
        \import local_transfer FROM '{source}' SELECT upper(input.note) AS note, 3 AS id FROM input WHERE input.id = '1'
        \export (SELECT id, note FROM local_transfer ORDER BY id) TO '{output}'
    ''')
    assert result.returncode == 0, result.stderr
    assert [json.loads(line) for line in output.read_text().splitlines()] == [
        {"id": 1, "note": "one,two"}, {"id": 2, "note": None}, {"id": 3, "note": "ONE,TWO"},
    ]


@pytest.mark.parametrize(("suffix", "body"), [
    ("csv", 'raw,n\n"a,b",1\n,2\n"",3\n'),
    ("tsv", 'raw\tn\n"a,b"\t1\n\t2\n""\t3\n'),
    ("jsonl", '{"raw":"a,b","n":1}\n{"n":2,"raw":null}\n{"raw":"","n":3}'),
])
def test_clickhouse_streamed_transform(tmp_path, suffix, body):
    if not (dsn := os.environ.get("SQLC_TEST_CLICKHOUSE_URI")):
        pytest.skip("set SQLC_TEST_CLICKHOUSE_URI to a disposable database URI")
    source = tmp_path / f"input.{suffix}.gz"
    source.write_bytes(gzip.compress(body.encode()))
    output = tmp_path / "output.jsonl"
    result = run(dsn, sql=rf'''
        CREATE TEMPORARY TABLE local_transfer (id UInt64, label Nullable(String));
        \import local_transfer FROM '{source}' SELECT upper(raw) AS label, toUInt64(n) AS id FROM input
        \export (SELECT * FROM local_transfer ORDER BY id) TO '{output}'
    ''')
    assert result.returncode == 0, result.stderr
    assert [json.loads(line) for line in output.read_text().splitlines()] == [
        {"id": 1, "label": "A,B"}, {"id": 2, "label": None}, {"id": 3, "label": ""},
    ]


@pytest.fixture
def pg_dsn():
    value = os.environ.get("SQLC_TEST_PG_DSN")
    if not value:
        pytest.skip("set SQLC_TEST_PG_DSN to a PostgreSQL 17+ URI")
    return value


@pytest.fixture
def mysql_dsn():
    value = os.environ.get("SQLC_TEST_MYSQL_URI")
    if not value:
        pytest.skip("set SQLC_TEST_MYSQL_URI to a MySQL or MariaDB URI")
    return value


@pytest.fixture
def pg_stats_dsn(pg_dsn):
    with psycopg.connect(pg_dsn, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements'").fetchone():
            pytest.skip("the PostgreSQL test database has no pg_stat_statements extension")
        preload = conn.execute("SHOW shared_preload_libraries").fetchone()[0]
        if "pg_stat_statements" not in preload:
            pytest.skip("pg_stat_statements is not preloaded on the PostgreSQL test server")
    return pg_dsn


def test_postgres_named_service_connects_via_libpq(pg_dsn, tmp_path, monkeypatch):
    config = tmp_path / "services.conf"
    config.write_text("[sqlc_live]\n" + "".join(f"{key}={value}\n" for key, value in conninfo_to_dict(pg_dsn).items()))
    config.chmod(0o600)
    monkeypatch.setenv("PGSERVICEFILE", str(config))
    for args in (("sqlc_live",), ("--service", "sqlc_live")):
        result = run(*args, sql="SELECT current_database() AS connected;")
        assert result.returncode == 0, result.stderr
        assert "connected" in result.stdout


def test_postgres_stats_show_on_elapsed_line_with_full_server_rows(pg_stats_dsn):
    result = run(pg_stats_dsn, "--stats", "--max-rows", 1,
                 sql="SELECT i AS visible FROM generate_series(1, 4) AS g(i);")
    assert result.returncode == 0, result.stderr
    assert "visible" in result.stdout and "Server rows" not in result.stdout
    summary, = result.stderr.splitlines()
    assert "Elapsed:" in summary and "Server rows: 4" in summary
    assert "Server execution" not in summary
    assert "Shared blocks:" in summary and "Temp blocks:" in summary and "WAL:" in summary


def test_postgres_explain_keeps_full_text_plan_lines(pg_dsn):
    result = run(pg_dsn, "--max-cell-width", 8, sql="""
        CREATE TEMP TABLE test_explain (id int);
        EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM test_explain;
    """)
    assert result.returncode == 0, result.stderr
    assert "Seq Scan on test_explain" in result.stdout
    assert "(actual time=" in result.stdout and "loops=1)" in result.stdout
    assert "Execution Time:" in result.stdout
    assert "┌" not in result.stdout and "…" not in result.stdout

    for sql in ('SELECT repeat(\'x\', 100) AS "QUERY PLAN";', "EXPLAIN (FORMAT JSON) SELECT 1;"):
        table = run(pg_dsn, "--max-cell-width", 8, sql=sql)
        assert table.returncode == 0, table.stderr
        assert "┌" in table.stdout and "…" in table.stdout


def test_postgres_stats_rejects_an_overlapping_execution(pg_stats_dsn):
    target = resolve(pg_stats_dsn, None, Path("unused"))
    query = "SELECT 'overlapping execution' AS marker"
    with closing(Database(target, "pg_dump", stats=True)) as db:
        db.statement_stats.prepare(query)
        assert db.statement_stats.ready, db.statement_stats.warning
        with psycopg.connect(pg_stats_dsn, autocommit=True) as concurrent:
            concurrent.execute(query).close()
        consume(db.results(query))
        assert db.statement_stats.result is None
        assert "could not be attributed to a single execution" in db.statement_stats.warning


def test_postgres_streaming_dml_and_metadata(pg_dsn):
    result = run(pg_dsn, "--max-rows", 1, sql=r"""
        BEGIN;
        CREATE TEMP TABLE test_preview (i integer PRIMARY KEY);
        INSERT INTO test_preview VALUES (1), (2), (3) RETURNING i;
        SELECT count(*) AS inserted FROM test_preview;
        SELECT 1 AS empty WHERE false;
        SHOW TABLES;
        \d test_preview
        SHOW search_path;
        SHOW VIEWS;
        SHOW SCHEMAS;
        SHOW DATABASES;
        COMMIT;
    """)
    assert result.returncode == 0, result.stderr
    assert "Showing first 1 row" in result.stderr
    for text in ("│        3 │", "empty", "test_preview", "integer", "search_path", "owner", "encoding"):
        assert text in result.stdout


def test_postgres_detects_late_failure_and_does_not_run_later_statements(pg_dsn):
    result = run(pg_dsn, "--max-rows", 1, sql="""
        SELECT 'ready';
        SELECT 1/(12-i) FROM generate_series(1,20) AS g(i);
        SELECT 'unreachable';
    """)
    assert result.returncode == 1
    assert "Showing first 1 row" in result.stderr
    assert "<stdin>:3: division by zero" in result.stderr
    assert "unreachable" not in result.stdout


def test_postgres_completion_uses_search_path_and_explicit_schema(pg_dsn):
    target = resolve(pg_dsn, None, Path("unused"))
    schema = f"sqlc_completion_{uuid4().hex}"
    with closing(Database(target, "pg_dump")) as db:
        consume(db.results("BEGIN"))
        consume(db.results(f"CREATE SCHEMA {schema}"))
        consume(db.results(f'CREATE TABLE {schema}."Inventory" (i int)'))
        assert "Inventory" not in db.relation_names(None, "inventor")
        assert db.relation_names(schema, "inventor") == ["Inventory"]
        consume(db.results(f"SET LOCAL search_path TO {schema}"))
        assert db.relation_names(None, "inventor") == ["Inventory"]
        consume(db.results("ROLLBACK"))


def test_postgres_cancel_leaves_failed_transaction_recoverable(pg_dsn):
    target = resolve(pg_dsn, None, Path("unused"))
    with closing(Database(target, "pg_dump")) as db:
        consume(db.results("BEGIN"))
        timer = Timer(0.5, os.kill, (os.getpid(), signal.SIGINT))
        timer.start()
        try:
            with pytest.raises(KeyboardInterrupt):
                consume(db.results("SELECT pg_sleep(8)"))
        finally:
            timer.cancel()
            timer.join()
        assert db.transaction() == "failed tx"
        consume(db.results("ROLLBACK"))
        with closing(db.results("SELECT 42")) as results:
            assert list(next(results).rows) == [(42,)]
            consume(results)


def test_postgres_show_create_is_exact_and_checks_dump_version(pg_dsn, tmp_path):
    pg_dump = os.environ.get("SQLC_TEST_PG_DUMP")
    if not pg_dump:
        pytest.skip("set SQLC_TEST_PG_DUMP to a compatible pg_dump")
    schema = f"sqlc_{uuid4().hex}.*"
    name = f'"{schema}"."A""b*"'
    old_dump = tmp_path / "old-pg-dump"
    old_dump.write_text("#!/bin/sh\necho 'pg_dump (PostgreSQL) 16.0'\n")
    old_dump.chmod(0o700)
    with psycopg.connect(pg_dsn, autocommit=True) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')
        try:
            conn.execute(f"CREATE TABLE {name} (id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY)")
            conn.execute(f"COMMENT ON TABLE {name} IS 'first\n\n-- part of the value\nlast'")
            conn.execute(f'CREATE TABLE "{schema}"."A""bwrong" (wrong_column int)')
            sql = f"SHOW CREATE TABLE {name};"
            result = run(pg_dsn, "--pg-dump", pg_dump, sql=sql)
            assert result.returncode == 0, result.stderr
            assert 'CREATE TABLE' in result.stdout and '"A""b*"' in result.stdout
            assert "PRIMARY KEY" in result.stdout and "wrong_column" not in result.stdout
            assert "-- PostgreSQL database dump" not in result.stdout and "-- Name:" not in result.stdout
            assert "COMMENT ON TABLE" in result.stdout
            assert "first\n\n-- part of the value\nlast" in result.stdout
            assert result.stdout.count("\n\n") == 1  # Only the blank line inside the value remains.
            result = run(pg_dsn, "--pg-dump", old_dump, sql=sql)
            assert result.returncode == 1 and "or newer; use --pg-dump PATH" in result.stderr
            result = run(pg_dsn, "--pg-dump", tmp_path / "missing", sql=sql)
            assert result.returncode == 1 and "pg_dump not found" in result.stderr
        finally:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE')


def test_mysql_streams_multiple_results_and_runs_the_next_query(mysql_dsn):
    procedure = f"sqlc_{uuid4().hex}"
    with (
        closing(Database(resolve(mysql_dsn, None, Path("unused")), "pg_dump")) as db,
        db.conn.cursor() as cursor,
    ):
        cursor.execute(f"CREATE PROCEDURE {procedure}() "
                       "BEGIN SELECT 1 AS first UNION ALL SELECT 2; SELECT 3 AS second; END")
        try:
            result = run(mysql_dsn, "--max-rows", 1, sql=f"CALL {procedure}(); SELECT 88 AS next;")
            assert result.returncode == 0, result.stderr
            assert "Showing first 1 row" in result.stderr
            assert all(header in result.stdout for header in ("first", "second", "next"))
        finally:
            cursor.execute(f"DROP PROCEDURE {procedure}")


def test_mysql_detects_profile_and_respects_sql_mode(mysql_dsn, tmp_path):
    options = mysql_uri(mysql_dsn)
    options["socket"] = options.pop("unix_socket", "")
    options.pop("ssl_mode", None)
    path = tmp_path / ".my.cnf"
    path.write_text("[client_nextcloud]\n" + "\n".join(f"{key}={value}" for key, value in options.items()))
    result = run("nextcloud", "--my-cnf", path, sql=r"""
        SET sql_mode='NO_BACKSLASH_ESCAPES';
        SELECT 'a\' AS value;
        SELECT 'next' AS ready;
    """)
    assert result.returncode == 0, result.stderr
    assert "value" in result.stdout and "ready" in result.stdout


def test_mysql_show_create_prints_full_sql_and_keeps_native_export(mysql_dsn, tmp_path):
    script = tmp_path / "show.sql"
    script.write_text(f"""
        CREATE TEMPORARY TABLE `odd name` (`i` int COMMENT '{'x' * 300}-end-of-comment');
        show create\n table `odd name`;
    """)
    options = (mysql_dsn, "--source", script, "--max-cell-width", 8, "--max-columns", 1)
    result = run(*options)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("CREATE TEMPORARY TABLE `odd name` (\n")
    assert "-end-of-comment'\n) ENGINE=" in result.stdout
    assert "Showing first" not in result.stderr

    dest = tmp_path / "result.csv"
    exported = run(*options, "--output", dest)
    assert exported.returncode == 0, exported.stderr
    with dest.open(newline="") as file:
        assert list(csv.reader(file)) == [
            ["Table", "Create Table"], ["odd name", result.stdout.rstrip("\n")],
        ]


def test_mysql_completion_uses_selected_database_and_matches_literal_prefix(mysql_dsn):
    target = resolve(mysql_dsn, None, Path("unused"))
    name = f"sqlc_completion_{uuid4().hex}"
    with closing(Database(target, "pg_dump")) as db:
        db.track_database()
        consume(db.results(f"CREATE TABLE `{name}` (i int)"))
        try:
            assert db.relation_names(None, name) == [name]
            assert db.relation_names(db.name, name) == [name]
            assert db.relation_names(None, name.replace("_", "%")) == []
        finally:
            consume(db.results(f"DROP TABLE `{name}`"))


def test_mysql_stats_reports_after_preview_and_preserves_row_count(mysql_dsn):
    target = resolve(mysql_dsn, None, Path("unused"))
    with closing(Database(target, "pg_dump")) as db:
        if "mariadb" in db.conn.get_server_info().lower():
            pytest.skip("MAX_TOTAL_MEMORY requires MySQL statement memory instrumentation")
    result = run(mysql_dsn, "--stats", "--max-rows", 1, sql="""
        CREATE TEMPORARY TABLE sqlc_observed (i INT);
        INSERT INTO sqlc_observed VALUES (1), (2), (3);
        SELECT ROW_COUNT() AS affected;
        SELECT i FROM sqlc_observed WHERE i >= 1;
    """)
    assert result.returncode == 0, result.stderr
    assert "│        3 │" in result.stdout  # Collector SQL must not change ROW_COUNT().
    summaries = [line for line in result.stderr.splitlines() if "Rows examined:" in line]
    assert len(summaries) == 4
    assert all("Elapsed:" in line for line in summaries)
    assert "Showing first 1 row" in summaries[-1]
    assert "Rows examined: 3  │  Peak instrumented memory:" in summaries[-1]
    assert "Rows examined" not in result.stdout
def test_mysql_use_changes_history_scope_inside_one_buffer(mysql_dsn, tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    target = resolve(mysql_dsn, None, Path("unused"))
    new_db = f"sqlc_{uuid4().hex}"
    with closing(Database(target, "pg_dump")) as db:
        db.track_database()
        first = history_path(db.history_scope())
        consume(db.results(f"CREATE DATABASE `{new_db}`"))
        try:
            with terminal(mysql_dsn, state=state) as (process, master, wait_for):
                wait_for(f"mysql:{db.name}>".encode())
                os.write(master, f"SELECT 111; USE `{new_db}`; SELECT 222;\r".encode())
                wait_for("│ 222 │".encode())
                wait_for(f"mysql:{new_db}>".encode())
                os.write(master, b"\x04")
                assert process.wait(timeout=5) == 0
            consume(db.results(f"USE `{new_db}`"))
            second = history_path(db.history_scope())
            assert list(map(json.loads, first.read_text().splitlines())) == [
                "SELECT 111;", f"USE `{new_db}`;",
            ]
            assert list(map(json.loads, second.read_text().splitlines())) == ["SELECT 222;"]
        finally:
            consume(db.results(f"DROP DATABASE `{new_db}`"))


def test_mysql_cancel_closes_interrupted_connection_without_retry(mysql_dsn):
    target = resolve(mysql_dsn, None, Path("unused"))
    with closing(Database(target, "pg_dump")) as db:
        timer = Timer(0.5, os.kill, (os.getpid(), signal.SIGINT))
        timer.start()
        try:
            with pytest.raises(KeyboardInterrupt):
                consume(db.results("SELECT SLEEP(8)"))
        finally:
            timer.cancel()
            timer.join()
        assert db.disconnected
        assert not db.conn.open
