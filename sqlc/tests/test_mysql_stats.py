from types import SimpleNamespace
from unittest.mock import MagicMock

import pymysql

from sqlc_client.backends import Result
from sqlc_client.cli import Runner
from sqlc_client.mysql_stats import MysqlStats, StatementStats
from sqlc_client.theme import PLAIN

from .test_cli import run


def collector(monkeypatch, replies):
    primary = MagicMock()
    primary.cursor.return_value.__enter__.return_value.fetchone.return_value = ("mysql-a", 32)
    observer = MagicMock(open=True)
    observer_cursor = observer.cursor.return_value.__enter__.return_value
    observer_cursor.fetchone.side_effect = replies
    monkeypatch.setattr(pymysql, "connect", MagicMock(return_value=observer))
    return MysqlStats(primary, {}), observer, observer_cursor


def test_mysql_stats_uses_fresh_event_without_touching_primary_diagnostics(monkeypatch):
    stats, _, observer_cursor = collector(monkeypatch, [("mysql-a",), (17,), (8, 4096), (19,), None])
    stats.prepare()
    stats.finish()
    assert stats.result == StatementStats(8, 4096)
    sql, params = observer_cursor.execute.call_args.args
    assert params == (32, 17)
    assert "LIMIT 1" in sql and "OFFSET" not in sql

    stats.prepare()
    stats.finish()
    assert stats.result is None  # Don't reuse the previous statement's event.
    assert "no new statement event" in stats.warning
    stats.primary.cursor.return_value.__enter__.return_value.execute.assert_called_once_with(
        "SELECT @@server_uuid, PS_CURRENT_THREAD_ID()"
    )


def test_mysql_stats_rejects_an_observer_on_a_different_server(monkeypatch):
    stats, observer, _ = collector(monkeypatch, [("mysql-b",)])
    stats.prepare()
    stats.finish()
    assert stats.result is None
    assert "different MySQL server" in stats.warning
    observer.close.assert_called_once()


def test_stats_option_is_mysql_only():
    result = run(":memory:", "--stats", sql="SELECT 1;")
    assert result.returncode == 1
    assert "only for MySQL" in result.stderr


def test_stats_and_elapsed_share_one_line_after_draining(capsys):
    stats = MagicMock(result=None, warning=None)

    def results(_sql):
        rows = iter([(1,), (2,), (3,)])
        yield Result(("value",), rows)
        assert list(rows) == [(3,)]  # One displayed, one read to detect truncation.
        assert capsys.readouterr().err == ""
        stats.result = StatementStats(3, 4096)

    runner = Runner(SimpleNamespace(statement_stats=stats, results=results),
                    SimpleNamespace(max_cell_width=80, max_columns=32, max_rows=1), PLAIN, PLAIN)
    runner.run("SELECT i FROM t", None)
    (summary,) = capsys.readouterr().err.splitlines()
    assert summary.startswith("Showing first 1 rows; more rows available. Elapsed:")
    assert summary.endswith("(preview).  │  Rows examined: 3  │  Peak instrumented memory: 4.0 KiB")
