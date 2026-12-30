import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from sqlc_client.backends import Database
from sqlc_client.transfer import import_file

from .test_cli import run


def test_transform_import_by_alias_with_filter_and_defaults(tmp_path):
    (tmp_path / "raw data.csv").write_text("ts,label,extra\n1704067200, abc ,x\n0,skip,y\n")
    script = tmp_path / "events.sql"
    script.write_text(r'''
        CREATE TABLE events (name TEXT, status TEXT DEFAULT 'new', created TEXT);
        CREATE TEMP TABLE input (unrelated TEXT);
        \import events FROM 'raw data.csv' \
          SELECT datetime(ts, 'unixepoch') AS created, trim(label) AS name \
          FROM input WHERE label <> 'skip';
        \export events TO check.jsonl
    ''')
    result = run(":memory:", "--source", script)
    assert result.returncode == 0, result.stderr
    assert "Processed 2 input row(s)" in result.stderr
    assert json.loads((tmp_path / "check.jsonl").read_text()) == {
        "name": "abc", "created": "2024-01-01 00:00:00", "status": "new",
    }


def test_transform_json_as_text_preserves_null(tmp_path):
    path = tmp_path / "data.jsonl"
    path.write_text('{"val":true,"n":12,"missing":null}\n')
    output = tmp_path / "result.jsonl"
    result = run(":memory:", sql=rf'''
        CREATE TABLE t(flag, num, note);
        \import t FROM '{path}' SELECT val AS flag, CAST(n AS INTEGER) AS num, coalesce(missing, 'a;b') AS note FROM input
        \export t TO '{output}'
    ''')
    assert result.returncode == 0, result.stderr
    assert json.loads(output.read_text()) == {"flag": "true", "num": 12, "note": "a;b"}


@pytest.mark.parametrize("sql", ["DELETE FROM input", "SELECT * FROM input; DELETE FROM t"])
def test_transform_rejects_non_select_or_extra_statement(tmp_path, sql):
    result = run(":memory:", sql=rf"\import t FROM '{tmp_path / 'unused.csv'}' {sql}")
    assert result.returncode == 1 and "single SELECT" in result.stderr


def test_transform_constraint_failure_rolls_back_only_import(tmp_path):
    path = tmp_path / "rows.csv"
    path.write_text("id\n1\n2\n")
    target = SimpleNamespace(engine="sqlite", location=":memory:")
    with closing(Database(target, "pg_dump")) as db:
        db.conn.executescript("CREATE TABLE t(id INTEGER UNIQUE ON CONFLICT FAIL); BEGIN; INSERT INTO t VALUES (2);")
        with pytest.raises(sqlite3.IntegrityError):
            import_file(db, "t", path, "csv", "SELECT * FROM input")
        assert db.conn.in_transaction
        assert db.conn.execute("SELECT id FROM t").fetchall() == [(2,)]
        assert db.conn.execute("SELECT name FROM sqlite_temp_master").fetchall() == []


@pytest.mark.parametrize("suffix", ["csv", "tsv.gz", "jsonl", "ndjson.gz"])
def test_script_round_trip(tmp_path, suffix):
    script = tmp_path / "transfer.sql"
    script.write_text(rf'''
        CREATE TABLE "order details" (id INTEGER, note TEXT);
        INSERT INTO "order details" VALUES (1, NULL), (2, ''), (3, 'a,"β' || char(10) || 'b');
        \export main."order details" TO 'my file.{suffix}'
        CREATE TABLE restored (note TEXT, id INTEGER);
        \import restored FROM 'my file.{suffix}'
        \export (SELECT id, note FROM restored ORDER BY id) TO check.jsonl
    ''')
    result = run(":memory:", "--source", script, "--max-rows", 1)
    assert result.returncode == 0, result.stderr
    assert "Imported 3 row(s)" in result.stderr and not result.stdout
    assert [json.loads(line) for line in (tmp_path / "check.jsonl").read_text().splitlines()] == [
        {"id": 1, "note": None}, {"id": 2, "note": ""}, {"id": 3, "note": 'a,"β\nb'},
    ]


@pytest.mark.parametrize(("body", "error"), [
    ("id,id\n1,2", "distinct"), ("id\n1\n2,3", "line 3"), ('id\n1\n"oops', "unexpected end"),
])
def test_bad_import_rolls_back_sqlite(tmp_path, body, error):
    database = tmp_path / "data.db"
    path = tmp_path / "data.csv"
    path.write_text(body)
    result = run(database, "--create", sql=f"CREATE TABLE t(id);\n\\import t FROM '{path}'")
    assert result.returncode == 1 and error in result.stderr
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("SELECT * FROM t").fetchall() == []


def test_export_guards(tmp_path):
    dest = tmp_path / "data.csv"
    result = run(":memory:", sql=rf"\export (SELECT 1; SELECT 2) TO '{dest}'")
    assert result.returncode == 1 and not dest.exists()
    dest.write_text("original")
    result = run(":memory:", sql=rf"\export missing TO '{dest}'")
    assert "refusing to overwrite" in result.stderr and dest.read_text() == "original"


def test_jsonl_duplicate_key_is_not_silently_discarded(tmp_path):
    path = tmp_path / "data.jsonl"
    path.write_text('{"id":1,"id":2}\n')
    result = run(":memory:", sql=f"CREATE TABLE t(id);\n\\import t FROM '{path}'")
    assert result.returncode == 1 and "duplicate JSON key" in result.stderr


@pytest.mark.parametrize("engine", ["postgres", "mysql"])
def test_driver_import_quotes_columns_and_keeps_data_separate(tmp_path, engine):
    path = tmp_path / "data.csv"
    path.write_text('"a""b",c`d\nO\'Brien,\n')
    db = SimpleNamespace(engine=engine, conn=MagicMock())
    cursor = db.conn.cursor.return_value.__enter__.return_value
    assert import_file(db, "t", path, "csv") == 1
    if engine == "postgres":
        cursor.copy.assert_called_once_with('COPY t ("a""b", "c`d") FROM STDIN')
        cursor.copy.return_value.__enter__.return_value.write_row.assert_called_once_with(("O'Brien", None))
    else:
        cursor.executemany.assert_called_once_with('INSERT INTO t (`a"b`, `c``d`) VALUES (%s, %s)',
                                                   (("O'Brien", None),))
