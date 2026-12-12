from io import StringIO
from pathlib import Path

import pytest
from wcwidth import wcswidth

from sqlc_client import metadata
from sqlc_client.display import clip, preview_cells, table_lines
from sqlc_client.errors import ClientError
from sqlc_client.scripts import ParseError, ready_to_run, statements
from sqlc_client.targets import profile_names, read_profiles, resolve


def test_mysql_groups_are_listed_by_suffix_and_overlay_client(tmp_path):
    cnf = tmp_path / ".my.cnf"
    cnf.write_text("[client]\nuser=root\nport=3307\nsocket=/tmp/mysql.sock\n"
                   "[client_nextcloud]\nuser=web\npassword='50% ; secret'\ndefault_character_set=utf8mb4\n"
                   "[mysqld]\nport=1234\n[client_analytics]\nuser=analyst\n")
    assert profile_names(read_profiles(cnf)) == ["analytics", "nextcloud"]
    target = resolve("nextcloud", None, cnf, overrides={"host": "db.internal", "database": "nc"})
    assert target.engine == "mysql"
    assert target.options == {"user": "web", "password": "50% ; secret", "port": 3307,
                              "host": "db.internal", "database": "nc", "charset": "utf8mb4"}
    assert "secret" not in repr(target)
    assert resolve(None, "mysql", cnf).options["unix_socket"] == "/tmp/mysql.sock"


def test_uri_uses_no_ambient_mysql_profile_secrets(tmp_path):
    cnf = tmp_path / "my.cnf"
    cnf.write_text("[client]\npassword=do-not-send\nsocket=/tmp/local.sock\n")
    target = resolve("mysql://jane:p%40ss@remote:3307/a%20b?ssl-mode=VERIFY_IDENTITY", None, cnf)
    assert target.options == {"host": "remote", "port": 3307, "user": "jane", "password": "p@ss",
                              "database": "a b", "ssl_verify_cert": True, "ssl_verify_identity": True}


def test_path_disambiguates_sqlite_and_rejects_non_database(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cnf = Path("my.cnf")
    cnf.write_text("[client_nextcloud]\nuser=web\n")
    Path("nextcloud").write_bytes(b"SQLite format 3\0")
    with pytest.raises(ClientError, match="ambiguous target"):
        resolve("nextcloud", None, cnf)
    assert resolve("nextcloud", "mysql", cnf).engine == "mysql"
    assert resolve("./nextcloud", None, cnf).engine == "sqlite"
    Path("notes.db").write_bytes(b"not SQLite")
    with pytest.raises(ClientError, match="not a SQLite database"):
        resolve("./notes.db", None, cnf, create=True)


def test_invalid_config_does_not_echo_content(tmp_path):
    cnf = tmp_path / ".my.cnf"
    cnf.write_text("secret-password=123456\n")
    with pytest.raises(ClientError, match="cannot read MySQL") as exc:
        read_profiles(cnf)
    assert "secret-password" not in str(exc.value)


def test_postgres_uri_and_explicit_engine(tmp_path):
    cfg = tmp_path / "missing"
    assert resolve("POSTGRESQL:///db", None, cfg).location == "postgresql:///db"
    assert resolve("foobar", "postgres", cfg).options == {"dbname": "foobar"}
    with pytest.raises(ClientError, match="conflicting"):
        resolve("postgresql:///db", "sqlite", cfg)


def test_postgres_statement_boundaries_and_comments():
    script = r"""-- comment ;
/* outer /* nested ; */ comment */
DO $tag$ BEGIN RAISE NOTICE 'hello;'; END $tag$;
SELECT E'quote\'; still quoted', id$tag$, 'a'';b' FROM t;
SHOW search_path;
\dt
"""
    actual = list(statements(script, "postgres"))
    assert [stmt.line for stmt in actual] == [3, 4, 5, 6]
    assert actual[0].text.endswith("END $tag$;")
    assert "still quoted" in actual[1].text
    assert actual[-1].text == r"\dt"


@pytest.mark.parametrize(("engine", "sql", "ready"), [
    ("sqlite", "SELECT 1; -- done", True),
    ("sqlite", "SELECT 1 -- ;", False),
    ("sqlite", "SELECT ';'", False),
    ("sqlite", "SELECT 'unfinished;", False),
    ("sqlite", "SELECT 1; /* unfinished", False),
    ("sqlite", "SELECT 1; SELECT 2", False),
    ("sqlite", "CREATE TRIGGER t AFTER INSERT ON x BEGIN SELECT 1;", False),
    ("sqlite", "CREATE TRIGGER t AFTER INSERT ON x BEGIN SELECT 1; END;", True),
    ("postgres", "DO $$ BEGIN SELECT 1; END $$", False),
    ("postgres", "DO $$ BEGIN SELECT 1; END $$; /* done */", True),
    ("mysql", "SELECT 1; # done", True),
    ("mysql", "-- nothing to execute;", False),
])
def test_enter_requires_a_real_sql_delimiter(engine, sql, ready):
    assert ready_to_run(sql, engine) is ready


def test_mysql_escaping_can_change_between_statements():
    escape = True
    script = r"""/*!40101 SET @x=';'; */;
SELECT 'a\';b'; # comments ;
SET sql_mode='NO_BACKSLASH_ESCAPES';
SELECT 'a\'; SELECT 'b';
"""
    parts = statements(script, "mysql", backslash_escapes=lambda: escape)
    assert next(parts).text.startswith("/*!40101")
    assert next(parts).text == r"SELECT 'a\';b';"
    assert next(parts).text.startswith("SET sql_mode=")
    escape = False
    assert [part.text for part in parts] == [r"SELECT 'a\';", "SELECT 'b';"]


@pytest.mark.parametrize(("engine", "sql", "match"), [
    ("mysql", "DELIMITER //\n", "DELIMITER"),
    ("postgres", "COPY x FROM STDIN;", "COPY"),
    ("postgres", "SELECT $tag$;", "unterminated dollar"),
    ("sqlite", "SELECT /* missing", "unterminated block"),
    ("sqlite", "SELECT 'missing", "unterminated string"),
])
def test_bad_script_reports_starting_line(engine, sql, match):
    with pytest.raises(ParseError, match=match) as exc:
        list(statements("\n" + sql, engine))
    assert exc.value.line == 2


def test_only_known_postgres_metadata_patterns_are_rewritten():
    assert metadata.match("SHOW search_path;") is None
    assert metadata.match("show   tables;") == ("tables", None)
    assert metadata.match(r"\dv") == ("views", None)
    assert metadata.match('SHOW CREATE TABLE "odd.*"."A""b";') == ("ddl", '"odd.*"."A""b"')
    assert metadata.dump_pattern("odd.*", 'A"b') == '"odd.*"."A""b"'
    with pytest.raises(ClientError, match="expected a table"):
        metadata.match("SHOW CREATE TABLE not-a-name;")


def test_dump_compaction_preserves_quoted_lines_and_executable_comments():
    dump = StringIO(r"""-- PostgreSQL database dump

\restrict guard
-- Name: t; Type: TABLE
CREATE/* inline /* nested */ comment */TABLE t (id int); -- inline

COMMENT ON TABLE t IS 'first line

-- this is part of the value
last line';
SELECT E'escaped\' quote
-- still a string';
SELECT $value$
-- dollar-quoted text

$value$;
""" + "\n\\unrestrict guard\n-- dump complete\n")
    assert list(metadata.compact_dump(dump)) == [
        r"\restrict guard",
        "CREATE TABLE t (id int);",
        "COMMENT ON TABLE t IS 'first line", "", "-- this is part of the value", "last line';",
        r"SELECT E'escaped\' quote", "-- still a string';",
        "SELECT $value$", "-- dollar-quoted text", "", "$value$;",
        r"\unrestrict guard",
    ]


def test_compact_table_uses_terminal_width_not_codepoint_count():
    rows = [preview_cells(("例", 1), 8, 2), preview_cells((None, 42), 8, 2)]
    lines = list(table_lines(("value", "n"), rows))
    assert len({wcswidth(line) for line in lines}) == 1
    assert "│ 例    │  1 │" in lines
    assert clip("例" * 100, 8) == "例例例…"
    assert clip(b"\xff" * 100, 8) == "0xfffff…"
