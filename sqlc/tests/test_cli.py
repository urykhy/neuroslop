import csv
import json
import os
import pty
import select
import signal
import sqlite3
import subprocess
import sys
import termios
from contextlib import contextmanager
from time import monotonic
from unittest.mock import Mock

import pymysql
import pytest

from sqlc_client.cli import main
from sqlc_client.history import history_path


def command(*args):
    return [sys.executable, "-m", "sqlc_client.cli", *map(str, args)]


def run(*args, sql="", timeout=10, env=None):
    return subprocess.run(command(*args), check=False, input=sql, text=True, capture_output=True,
                          timeout=timeout, env=env)


def test_preview_default_limit_and_next_query():
    result = run(":memory:", sql="""
        WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<1002)
        SELECT 'row-' || n AS value FROM seq;
        SELECT NULL AS empty, 42 AS number;
    """)
    assert result.returncode == 0, result.stderr
    assert "row-1000" in result.stdout and "row-1001" not in result.stdout
    assert "NULL  │     42" in result.stdout
    assert "Showing first 1,000 rows" in result.stderr
    assert "preview; discarding unread rows" in result.stderr
    assert "Elapsed:" not in result.stdout
    assert "\x1b" not in result.stdout


def test_exact_limit_is_not_truncated_and_empty_result_has_header():
    result = run(":memory:", "--max-rows", 1, sql="SELECT 1; SELECT 1 AS empty WHERE 0;")
    assert result.returncode == 0, result.stderr
    assert "more rows" not in result.stderr
    assert "0 row(s)" in result.stderr
    assert "empty" in result.stdout


@pytest.mark.parametrize("sql", ["SHOW CREATE TABLE `t`;", "SELECT 't' AS `Table`;"])
def test_mysql_ddl_display_uses_sql_only_for_show(sql, tmp_path, monkeypatch, capsys):
    comment = "a" * 300 + "-tail"
    ddl = f"CREATE TABLE `t` (\n  `col` int COMMENT '{comment}\x1b'\n) ENGINE=InnoDB"
    cursor = Mock(description=(("Table",), ("Create Table",)))
    cursor.fetchone.side_effect = [("t", ddl), None, None]
    cursor.nextset.return_value = None
    conn = Mock(open=True, server_status=0)
    conn.cursor.return_value = cursor
    monkeypatch.setattr(pymysql, "connect", Mock(return_value=conn))
    script = tmp_path / "query.sql"
    script.write_text(sql)

    assert main(["mysql://localhost/db", "--source", str(script), "--max-cell-width", "8"]) == 0
    stdout, stderr = capsys.readouterr()
    cursor.execute.assert_called_once_with(sql)
    assert "1 row(s)" in stderr
    if sql.startswith("SHOW"):
        assert stdout == ddl.replace("\x1b", r"\x1b") + "\n"
    else:
        assert stdout.startswith("┌") and "-tail" not in stdout


def test_color_and_terminal_control_codes():
    result = run(":memory:", "--color", "always", "--color-depth", "ansi", sql="SELECT char(27) || char(10) AS x;")
    assert "\x1b[1;96mx" in result.stdout
    assert r"\x1b\n" in result.stdout
    result = run(":memory:", sql="SELECT 1;", env=dict(os.environ, NO_COLOR="1"))
    assert "\x1b" not in result.stdout


def test_source_exits_on_first_error_and_keeps_already_committed_work(tmp_path):
    database = tmp_path / "app with # chars"
    script = tmp_path / "setup.sql"
    script.write_text("-- heading\nCREATE TABLE t(i);\nINSERT INTO t VALUES (1);\n"
                      "INSERT INTO missing VALUES (2);\nINSERT INTO t VALUES (3);\n")
    result = run(database, "--create", "--source", script)
    assert result.returncode == 1
    assert f"{script}:4: no such table: missing" in result.stderr
    result = run(database, sql="SELECT i AS saved FROM t;")
    assert result.returncode == 0, result.stderr
    assert "│     1 │" in result.stdout and "│     3 │" not in result.stdout


def test_source_resolves_nested_paths_relative_to_parent(tmp_path):
    script = tmp_path / "parent.sql"
    (tmp_path / "child with spaces.sql").write_text("SELECT 'sourced' AS value;")
    script.write_text('\\source "child with spaces.sql"\nSELECT 2;\n')
    result = run(":memory:", "--source", script)
    assert result.returncode == 0, result.stderr
    assert "sourced" in result.stdout
    (tmp_path / "child with spaces.sql").write_text('\\source "parent.sql"\n')
    result = run(":memory:", "--source", script)
    assert result.returncode == 1 and "recursive" in result.stderr


def test_no_implicit_creation_and_explicit_empty_database_is_reopenable(tmp_path):
    path = tmp_path / "new.db"
    assert run(path).returncode == 1
    assert not path.exists()
    result = run(path, "--create")
    assert result.returncode == 0, result.stderr
    assert run(path, sql="SELECT 1;").returncode == 0


def test_sqlite_trigger_and_returning_preview(tmp_path):
    path = tmp_path / "data.db"
    result = run(path, "--create", "--max-rows", 1, sql="""
        CREATE TABLE t(i);
        CREATE TABLE audit(message);
        CREATE TRIGGER t_audit AFTER INSERT ON t BEGIN
            INSERT INTO audit VALUES ('insert;');
            INSERT INTO audit VALUES ('ok');
        END;
        INSERT INTO t VALUES (1),(2),(3) RETURNING i;
        SELECT count(*) AS inserted FROM t;
    """)
    assert result.returncode == 0, result.stderr
    assert "│        3 │" in result.stdout
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM audit").fetchone()[0] == 6


@pytest.mark.parametrize("extension", ["csv", "tsv", "jsonl"])
def test_exports_are_full_and_uncolored(tmp_path, extension):
    dest = tmp_path / f"result.{extension}"
    result = run(":memory:", "--output", dest, "--max-rows", 1, "--color", "always",
                 sql="SELECT 'x,\ty' AS a, NULL AS b UNION ALL SELECT 'hi', 2;")
    assert result.returncode == 0, result.stderr
    assert not result.stdout
    assert "Exported 2 row(s)" in result.stderr
    assert "\x1b" not in dest.read_text()
    if extension == "jsonl":
        assert list(map(json.loads, dest.read_text().splitlines())) == [
            {"a": "x,\ty", "b": None}, {"a": "hi", "b": 2},
        ]
    else:
        with dest.open(newline="") as file:
            assert list(csv.reader(file, delimiter="\t" if extension == "tsv" else ",")) == [
                ["a", "b"], ["x,\ty", ""], ["hi", "2"],
            ]


@pytest.mark.parametrize(("sql", "error"), [
    ("SELECT 1; SELECT 2;", "exactly one result set"),
    ("CREATE TABLE x(i);", "produced none"),
    ("SELECT 1; SELECT * FROM missing;", "no such table"),
    ("SELECT 1 AS x, 2 AS x;", "requires distinct column names"),
])
def test_failed_export_never_publishes_partial_file(tmp_path, sql, error):
    dest = tmp_path / "result.jsonl"
    result = run(":memory:", "--output", dest, sql=sql)
    assert result.returncode == 1 and error in result.stderr
    assert not list(tmp_path.iterdir())


def test_reject_existing_export_path_before_runs(tmp_path):
    dest = tmp_path / "result.csv"
    dest.write_text("keep me")
    database = tmp_path / "new.sqlite"
    result = run(database, "--create", "--output", dest, sql="SELECT 1;")
    assert result.returncode == 1 and "refusing to overwrite" in result.stderr
    assert dest.read_text() == "keep me"
    assert not database.exists()


def test_cancel_sqlite_script(tmp_path):
    script = tmp_path / "cancel.sql"
    script.write_text("SELECT 1;\n"
                      "WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM r) "
                      "SELECT sum(x) FROM r;\nSELECT 'unreachable';\n")
    with subprocess.Popen(command(":memory:", "--source", script), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as process:
        try:
            assert "1 row(s)" in process.stderr.readline()
            process.send_signal(signal.SIGINT)
            stdout, stderr = process.communicate(timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
    assert process.returncode == 130
    assert "unreachable" not in stdout
    assert "query cancelled" in stderr


@contextmanager
def terminal(*args, state):
    master, slave = pty.openpty()
    termios.tcsetwinsize(slave, (24, 240))
    output = bytearray()

    def wait_for(needle):
        deadline = monotonic() + 8
        while needle not in output and monotonic() < deadline:
            if not select.select([master], [], [], max(0, deadline - monotonic()))[0]:
                break
            try:
                output.extend(os.read(master, 8192))
            except OSError:
                break
        assert needle in output, output.decode(errors="replace")
        del output[:output.index(needle) + len(needle)]

    try:
        env = dict(os.environ, TERM="xterm", PROMPT_TOOLKIT_NO_CPR="1", NO_COLOR="1",
                   XDG_STATE_HOME=str(state))
        with subprocess.Popen(command(*args), stdin=slave, stdout=slave, stderr=slave,
                              env=env) as process:
            try:
                yield process, master, wait_for
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        os.close(slave)
        os.close(master)


def test_enter_before_semicolon_runs_terminated_sql(tmp_path):
    with terminal(":memory:", state=tmp_path / "state") as (_, master, wait_for):
        wait_for(b"sqlite::memory:>")
        # Enter after SELECT inserts a newline; Left moves before the final semicolon.
        os.write(master, b"SELECT\r456 AS x;\x1b[D\r")
        wait_for("│ 456 │".encode())


def test_enter_inside_unterminated_sql_inserts_newline(tmp_path):
    with terminal(":memory:", state=tmp_path / "state") as (_, master, wait_for):
        wait_for(b"sqlite::memory:>")
        # Split before the last operand, then use Ctrl+E to finish the query.
        os.write(master, b"SELECT 456 + 1\x1b[D\r\x05 AS x;\r")
        wait_for("│ 457 │".encode())


def test_terminal_multiline_and_interactive_source_failure(tmp_path):
    script = tmp_path / "broken.sql"
    script.write_text("SELECT * FROM missing;\nSELECT 'unreachable';\n")
    with terminal(":memory:", state=tmp_path / "state") as (process, master, wait_for):
        wait_for(b"sqlite::memory:>")
        os.write(master, b"SELECT\r456 AS x; -- done\r")
        wait_for("│ 456 │".encode())
        wait_for(b"s.\r\n\r\n")  # Blank line after elapsed time, before the next prompt.
        # Wait until prompt_toolkit has re-entered raw terminal mode.
        wait_for(b"sqlite::memory:>")
        os.write(master, b"SELECT 789 AS x\x1b\r")
        wait_for("│ 789 │".encode())
        wait_for(b"sqlite::memory:>")
        os.write(master, f'\\source "{script}"\x1b\r'.encode())
        wait_for(b"broken.sql:1: no such table: missing")
        assert process.wait(timeout=5) == 1
    assert not (tmp_path / "state").exists()


def test_sqlite_history_persists_and_recalls_only_the_active_database(tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    for db_file, value in ((tmp_path / "first.db", b"111"), (tmp_path / "second.db", b"222")):
        prompt = f"sqlite:{db_file}>".encode()
        with terminal(db_file, "--create", state=state) as (process, master, wait_for):
            wait_for(prompt)
            os.write(master, b"SELECT\r" + value + b" AS x;\r")
            wait_for(f"│ {value.decode()} │".encode())
            wait_for(prompt)
            os.write(master, b"\x04")
            assert process.wait(timeout=5) == 0
        file = history_path(("sqlite", str(db_file)))
        assert list(map(json.loads, file.read_text().splitlines())) == [f"SELECT\n{value.decode()} AS x;"]
        assert file.stat().st_mode & 0o777 == 0o600

    with terminal(tmp_path / "first.db", state=state) as (process, master, wait_for):
        wait_for(f"sqlite:{tmp_path / 'first.db'}>".encode())
        os.write(master, b"\x1b[A\r")  # Up, then Enter
        wait_for("│ 111 │".encode())
        wait_for(f"sqlite:{tmp_path / 'first.db'}>".encode())
        os.write(master, b"\x04")
        assert process.wait(timeout=5) == 0


def test_no_history_does_not_create_state_and_batch_input_is_not_recorded(tmp_path):
    state = tmp_path / "state"
    database = tmp_path / "safe.db"
    with terminal(database, "--create", "--no-history", state=state) as (process, master, wait_for):
        prompt = f"sqlite:{database}>".encode()
        wait_for(prompt)
        os.write(master, b"SELECT 456;\r")
        wait_for(b"1 row(s)")
        wait_for(prompt)
        os.write(master, b"\x04")
        assert process.wait(timeout=5) == 0
    assert run(database, sql="SELECT 1;", env=dict(os.environ, XDG_STATE_HOME=str(state))).returncode == 0
    assert not state.exists()


def test_tab_completes_table_in_terminal(tmp_path):
    with terminal(":memory:", state=tmp_path / "state") as (process, master, wait_for):
        wait_for(b"sqlite::memory:>")
        os.write(master, b"CREATE TABLE orders (id int); INSERT INTO orders VALUES (654);\r")
        wait_for(b"1 row(s) affected")
        wait_for(b"sqlite::memory:>")
        os.write(master, b"SELECT * FROM ord\t")
        wait_for(b"ers")
        os.write(master, b";\r")
        wait_for("│ 654 │".encode())
        wait_for(b"sqlite::memory:>")
        os.write(master, b"\x04")
        assert process.wait(timeout=5) == 0
