"""Translate dialect-specific Pygments tokens into sqlc theme tokens."""

from prompt_toolkit.lexers import PygmentsLexer

KEYWORD_FUNCTIONS = {
    "AVG", "CAST", "COALESCE", "CONCAT", "COUNT", "EXTRACT", "GREATEST", "IF", "LEAST",
    "LOWER", "MAX", "MIN", "NOW", "NULLIF", "POSITION", "ROUND", "SUBSTRING", "SUM", "TRIM", "UPPER",
}


def semantic_token(kind, text, next_piece):
    kind = kind.removeprefix("class:pygments.")
    if kind.startswith("comment"):
        return "ui.muted"
    if kind.startswith(("name.quoted", "literal.string.name", "literal.string.symbol")):
        return "fg.primary"  # Delimited identifiers are not string literals.
    if kind.startswith("literal.string"):
        return "data.string"
    if kind.startswith("literal.number") and text != ".":
        return "data.number"
    if kind == "error":
        return "status.error"
    if kind.startswith(("name", "keyword")):
        word = text.upper()
        if word in {"TRUE", "FALSE"}:
            return "data.boolean"
        if word == "NULL":
            return "data.null"
        if (kind.startswith("name.function") or
                (next_piece.startswith("(") and (kind.startswith("name") or word in KEYWORD_FUNCTIONS))):
            return "syntax.function"
    return "syntax.keyword" if kind.startswith("keyword") else "fg.primary"


class SemanticSqlLexer(PygmentsLexer):
    def lex_document(self, document):
        get_line = super().lex_document(document)

        def line(lineno):
            next_piece = ""
            fragments = []
            for kind, text in reversed(get_line(lineno)):
                fragments.append((f"class:{semantic_token(kind, text, next_piece)}", text))
                if text.strip():
                    next_piece = text.lstrip()
            return fragments[::-1]

        return line
