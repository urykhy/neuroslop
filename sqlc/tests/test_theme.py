from datetime import datetime
from enum import StrEnum

import pytest
from prompt_toolkit.document import Document
from pygments.lexers.sql import MySqlLexer, PostgresLexer, SqlLexer

from sqlc_client.display import preview_cells, table_lines
from sqlc_client.errors import ClientError
from sqlc_client.sql_lexer import SemanticSqlLexer
from sqlc_client.theme import Palette, Theme

from .test_cli import run


@pytest.mark.parametrize("lexer", [SqlLexer, PostgresLexer, MySqlLexer])
def test_editor_uses_semantic_sql_tokens(lexer):
    sql = "SELECT COUNT(*), COALESCE(a, 0), NOW(), custom_fn(1), true, NULL, 'admin' -- comment"
    parts = {text: style for style, text in SemanticSqlLexer(lexer).lex_document(Document(sql))(0)}
    expected = {
        "SELECT": "syntax.keyword", "COUNT": "syntax.function", "COALESCE": "syntax.function",
        "NOW": "syntax.function", "custom_fn": "syntax.function", "0": "data.number",
        "true": "data.boolean", "NULL": "data.null", "-- comment": "ui.muted",
    }
    for text, token in expected.items():
        assert parts[text] == "class:" + token
    assert parts.get("admin", parts.get("'admin'")) == "class:data.string"


def test_typed_cells_and_ansi_fallbacks():
    class Role(StrEnum):
        ADMIN = "admin"

    values = (True, None, 42, "text", Role.ADMIN, "", datetime(2026, 1, 2, 1, 2, 3))
    cells = preview_cells(values, 80, 7)
    assert [token for _, token in cells] == [
        "data.boolean", "data.null", "data.number", "fg.primary", "data.string", "data.string", "syntax.function",
    ]
    assert cells[5][0] == '""'
    palette = Palette(depth="ansi")
    assert palette.editor_style().get_attrs_for_style_str("class:fg.primary").color == "ansigray"
    lines = list(table_lines(("bool", "null", "number", "text", "role", "empty", "timestamp"), [cells], palette))
    assert lines[0].startswith("\x1b[90m┌")
    assert "\x1b[1;96mnumber" in lines[1]
    assert "\x1b[35mTrue" in lines[3]
    assert "\x1b[3;90mNULL" in lines[3]
    assert "\x1b[95m    42" in lines[3]  # Right aligned to the width of "number".
    assert "\x1b[37mtext" in lines[3]
    assert "\x1b[32madmin" in lines[3]
    assert "\x1b[34m2026-01-02 01:02:03" in lines[3]


def test_theme_overrides_apply_to_editor_and_terminal(tmp_path):
    path = tmp_path / "theme.toml"
    path.write_text('background = true\n[tokens."ui.header"]\nhex="#010203"\nansi=11\nbold=false\n')
    theme = Theme.load(path)
    rgb = Palette(theme, "truecolor")
    assert rgb.paint("ui.header", "x") == "\x1b[38;2;1;2;3;48;2;0;0;0mx\x1b[0m"
    assert rgb.editor_style().get_attrs_for_style_str("class:ui.header").color == "010203"
    assert Palette(theme, "ansi").paint("ui.header", "x") == "\x1b[93;49mx\x1b[0m"


def test_default_config_path(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = tmp_path / "sqlc" / "theme.toml"
    path.parent.mkdir()
    path.write_text('[tokens."ui.border"]\nansi=4\n')
    assert Palette(Theme.load(None), "ansi").paint("ui.border", "─") == "\x1b[34m─\x1b[0m"


@pytest.mark.parametrize("data", [
    {"tokens": {"ui.missing": {"ansi": 0}}}, {"tokens": {"ui.header": {"ansi": True}}},
    {"tokens": {"ui.header": {"hex": "\x1b[1m"}}}, {"background": "yes"},
])
def test_invalid_theme_options_are_rejected(data):
    with pytest.raises(ClientError):
        Theme.from_config(data)


def test_cli_color_depth_and_status_tokens(tmp_path):
    theme = tmp_path / "custom.toml"
    theme.write_text('[tokens."status.error"]\nhex = "#010203"\n')
    args = (":memory:", "--theme", theme, "--color-depth", "truecolor")
    result = run(*args, "--color", "always", sql="SELECT 1; SELECT * FROM missing;")
    assert result.returncode == 1
    assert "\x1b[1;38;2;61;219;217m" in result.stdout  # ui.header
    assert "\x1b[38;2;135;169;135m✔" in result.stderr  # status.success
    assert "\x1b[3;38;2;102;102;102m Elapsed:" in result.stderr  # ui.muted
    assert "\x1b[1;38;2;1;2;3merror:" in result.stderr  # overridden status.error
    assert ";48;" not in result.stdout  # Inherit the terminal background by default.

    plain = run(*args, "--color", "never", sql="SELECT 1; SELECT * FROM missing;")
    assert "\x1b" not in plain.stdout + plain.stderr
