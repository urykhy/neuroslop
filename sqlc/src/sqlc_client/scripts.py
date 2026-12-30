"""Locate statement boundaries for the supported SQL dialects.

This is a lexer, not a SQL validator. Syntax and transaction semantics belong to
the server. In particular, a semicolon in a literal, comment, or trigger body
must not cause part of a statement to be sent to the server.
"""

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from .errors import ClientError

DOLLAR = re.compile(r"\$(?:[^\W\d]\w*)?\$")
WORD = re.compile(r"[\w$]+")
SQL_SPACE = " \t\n\r\f\v"


@dataclass(frozen=True)
class Statement:
    text: str
    line: int
    terminated: bool = False


class ParseError(ClientError):
    def __init__(self, line: int, message: str):
        super().__init__(message)
        self.line = line


def ready_to_run(text: str, engine: str, *, backslash_escapes: Callable[[], bool] | None = None):
    """Whether the input ends with a complete SQL statement, ignoring comments."""
    last = None
    try:
        for last in statements(text, engine, backslash_escapes=backslash_escapes,
                               check_directives=False):
            pass
    except ParseError:
        return False
    return last is not None and last.terminated


def statements(text: str, engine: str, *, backslash_escapes: Callable[[], bool] | None = None,
               check_directives: bool = True, on_word: Callable[[int], None] | None = None):
    i = 0
    line = 1
    start = None
    start_line = 1

    def advance(end):
        nonlocal i, line
        line += text.count("\n", i, end)
        i = end

    def end_of_line():
        end = text.find("\n", i)
        return len(text) if end == -1 else end

    while i < len(text):
        char = text[i]
        pair = text[i:i + 2]
        if char in SQL_SPACE:
            advance(i + 1)
            continue
        if char == "\\" and start is None:
            end = end_of_line()
            command = text[i:end].rstrip()
            command_line = line
            if command.split(maxsplit=1)[0].lower() == r"\import":
                # Require explicit continuation: a following SELECT may be an
                # independent query, not part of this import.
                while command.endswith("\\"):
                    if end == len(text):
                        raise ParseError(line, "incomplete import continuation")
                    advance(end + 1)
                    end = end_of_line()
                    if not text[i:end].strip():
                        raise ParseError(line, "empty import continuation")
                    command = command[:-1] + "\n" + text[i:end].rstrip()
            yield Statement(command, command_line)
            advance(end)
            continue
        if (pair == "--" and (engine != "mysql" or not text[i + 2:i + 3].strip())) or (
            char == "#" and engine in ("mysql", "clickhouse")
        ):
            advance(end_of_line())
            continue
        if pair == "/*":
            # MySQL version comments can contain executable SQL. Keep them,
            # but semicolons inside the comment are not client delimiters.
            if engine == "mysql" and text.startswith(("/*!", "/*M!"), i) and start is None:
                start, start_line = i, line
            depth, end = 1, i + 2
            while depth and end < len(text):
                if text.startswith("*/", end):
                    depth, end = depth - 1, end + 2
                elif engine == "postgres" and text.startswith("/*", end):
                    depth, end = depth + 1, end + 2
                else:
                    end += 1
            if depth:
                raise ParseError(line, "unterminated block comment")
            advance(end)
            continue
        if char == ";":
            if start is not None and (
                engine != "sqlite" or sqlite3.complete_statement(text[start:i + 1])
            ):
                yield Statement(text[start:i + 1], start_line, terminated=True)
                start = None
            advance(i + 1)
            continue

        first = start is None
        if first:
            start, start_line = i, line
        dollar = DOLLAR.match(text, i) if engine in ("postgres", "clickhouse") and char == "$" else None
        if dollar:
            close = text.find(dollar[0], dollar.end())
            if close == -1:
                raise ParseError(line, "unterminated dollar-quoted string")
            advance(close + len(dollar[0]))
            continue

        # Consume identifiers as a unit: an embedded $tag$ is not a PG quote.
        word = WORD.match(text, i)
        if word:
            if on_word is not None:
                on_word(i)
            keyword = word[0].upper()
            if first and check_directives:
                if engine == "mysql" and keyword == "DELIMITER":
                    raise ParseError(line, "MySQL DELIMITER directives are not supported")
                if engine == "postgres" and keyword == "COPY":
                    raise ParseError(line, "PostgreSQL COPY is not supported; use --output for local export")
            if not (engine == "postgres" and keyword == "E" and text[word.end():word.end() + 1] == "'"):
                advance(word.end())
                continue
            advance(word.end())
            char = "'"
            escape = True
        elif char in "'\"`" or (char == "[" and engine == "sqlite"):
            # The caller can consult live server parameters after a preceding SET.
            escapes_enabled = backslash_escapes() if backslash_escapes else engine in ("mysql", "clickhouse")
            escape = escapes_enabled and (
                (engine == "mysql" and char in "'\"")
                or engine == "clickhouse"
                or (engine == "postgres" and char == "'")
            )
        else:
            advance(i + 1)
            continue

        close = "]" if char == "[" else char
        end = i + 1
        while end < len(text):
            if escape and text[end] == "\\":
                end += 2
            elif text[end] == close:
                if close != "]" and text[end + 1:end + 2] == close:
                    end += 2
                else:
                    break
            else:
                end += 1
        if end >= len(text):
            raise ParseError(line, "unterminated string or identifier")
        advance(end + 1)

    if start is not None:
        yield Statement(text[start:].rstrip(), start_line)
