from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document

from sqlc_client.backends import Database, consume
from sqlc_client.completion import RelationCompleter
from sqlc_client.targets import resolve


def completions(db, sql):
    return list(RelationCompleter(db).get_completions(Document(sql), CompleteEvent(completion_requested=True)))


@pytest.mark.parametrize("sql", [
    "SELECT 'FROM x", 'SELECT "FROM x', "SELECT $$ FROM x", "SELECT 1 -- FROM x",
    "SELECT 1 /* FROM x", "SELECT performfrom x", "SELECT id, tex",
])
def test_no_catalog_query_outside_a_sql_relation_position(sql):
    db = Mock(engine="postgres")
    assert completions(db, sql) == []
    db.relation_names.assert_not_called()


def test_postgres_schema_and_mysql_identifier_quoting():
    pg = Mock(engine="postgres")
    pg.relation_names.return_value = ['Order"Details', "Other\x1b"]
    matches = completions(pg, 'SELECT * FROM "Sales Ops"."Ord')
    pg.relation_names.assert_called_once_with("Sales Ops", "Ord")
    assert [(item.text, item.start_position) for item in matches] == [('"Order""Details"', -4)]

    mysql = Mock(engine="mysql")
    mysql.relation_names.return_value = ["odd`name"]
    assert completions(mysql, "SHOW CREATE TABLE `some db`.od")[0].text == "`odd``name`"
    mysql.relation_names.assert_called_once_with("some db", "od")


@pytest.mark.parametrize(("engine", "expected"), [
    ("mysql", ["orders", "`select`", "OrderItems"]),
    ("postgres", ["orders", '"select"', '"OrderItems"']),
    ("sqlite", ["orders", '"select"', "OrderItems"]),
])
def test_completion_omits_unneeded_quotes(engine, expected):
    db = Mock(engine=engine)
    db.relation_names.return_value = ["orders", "select", "OrderItems"]
    assert [item.text for item in completions(db, "SELECT * FROM ")] == expected


def test_sqlite_completion_includes_session_tables_and_filters_literal_prefix():
    with closing(Database(resolve(":memory:", None, Path("unused")), "pg_dump")) as db:
        for sql in (
            'CREATE TEMP TABLE "order_notes" (i int)',
            'CREATE TABLE "orderXnotes" (i int)',
            'CREATE VIEW "order_view" AS SELECT 1',
            "ATTACH DATABASE ':memory:' AS other",
            'CREATE TABLE other."order archive" (i int)',
        ):
            consume(db.results(sql))
        assert [item.text for item in completions(db, "SELECT * FROM order_")] == [
            "order_notes", "order_view",
        ]
        assert [item.text for item in completions(db, "SELECT * FROM other.ord")] == ['"order archive"']
