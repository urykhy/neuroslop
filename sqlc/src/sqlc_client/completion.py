"""Tab completion for table and view names at SQL relation positions."""

import re

from prompt_toolkit.completion import Completer, Completion
from pygments.lexers.sql import MySqlLexer, PostgresLexer, SqlLexer
from pygments.token import Name

from .backends import DB_ERRORS
from .display import safe_text
from .errors import ClientError
from .scripts import ParseError, statements

WORD = r"[^\W\d][\w$]*"
SIMPLE_NAME = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*\Z")
CLAUSE = r"FROM|JOIN|UPDATE|INTO|TABLE|DESCRIBE|DESC|TRUNCATE"
LEXERS = {"mysql": MySqlLexer, "postgres": PostgresLexer, "sqlite": SqlLexer, "clickhouse": SqlLexer}


def relation_pattern(quote):
    # Accept a complete schema identifier, followed by an optional, still-open name.
    body = rf"(?:[^{quote}\x00]|{quote}{quote})*"
    return re.compile(
        rf"(?P<clause>{CLAUSE})\s+"
        rf"(?:(?P<schema>{WORD}|{quote}{body}{quote})\s*\.\s*)?"
        rf"(?P<name>{WORD}|{quote}{body})?\Z", re.IGNORECASE,
    )


PATTERNS = {'"': relation_pattern('"'), '`': relation_pattern('`')}


class RelationCompleter(Completer):
    def __init__(self, db):
        self.db = db
        self.quote = "`" if db.engine in ("mysql", "clickhouse") else '"'
        self.lexer = LEXERS[db.engine]()

    def get_completions(self, document, complete_event):
        if not complete_event.completion_requested:
            return
        if re.match(r'[\w$."`]', document.text_after_cursor):
            return  # Do not replace only the first half of a name.
        text = document.text_before_cursor
        match = PATTERNS[self.quote].search(text)
        if match is None or not self._is_sql_word(text, match):
            return

        quote = self.quote
        schema = match["schema"]
        if schema and schema.startswith(quote):
            schema = schema[1:-1].replace(quote * 2, quote)
        elif schema and self.db.engine == "postgres":
            schema = schema.lower()
        raw = match["name"] or ""
        prefix = raw[1:].replace(quote * 2, quote) if raw.startswith(quote) else raw
        try:
            names = self.db.relation_names(schema, prefix)
        except (ClientError, *DB_ERRORS):
            return  # Completion is optional; failed catalog lookups should not break the editor.
        for name in names:
            if name == safe_text(name):
                if not raw.startswith(quote) and self._can_use_bare_name(name):
                    sql = name
                else:
                    sql = quote + name.replace(quote, quote * 2) + quote
                yield Completion(sql, start_position=-len(raw), display=name)

    def _can_use_bare_name(self, name):
        if not SIMPLE_NAME.fullmatch(name) or (self.db.engine == "postgres" and name != name.lower()):
            return False
        # Be conservative about dialect keywords rather than inserting SQL
        # that fails to parse. The lexer sees the bare name, not a quoted one.
        return list(self.lexer.get_tokens_unprocessed(name)) == [(0, Name, name)]

    def _is_sql_word(self, text, match):
        words = set()
        try:
            # Run the same dialect-aware lexer used by the executor. A regex alone
            # would also match FROM in a string, a quoted identifier, or a comment.
            for _ in statements(text[:match.end("clause")], self.db.engine,
                                backslash_escapes=self.db.backslash_escapes,
                                check_directives=False, on_word=words.add):
                pass
        except ParseError:
            return False
        return match.start("clause") in words
