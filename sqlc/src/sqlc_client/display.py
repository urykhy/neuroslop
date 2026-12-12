"""Bound the terminal representation before retaining rows for table layout."""

import re
import unicodedata
from datetime import date, time
from decimal import Decimal
from enum import Enum
from numbers import Number

from wcwidth import wcswidth, wcwidth

from .theme import PLAIN

ISO_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}(?::?\d{2})?)?\Z"
)


def safe_text(value: str) -> str:
    # Escape C0/C1, bidi overrides, and other invisible control/format codes.
    def escape(char):
        if unicodedata.category(char) not in {"Cc", "Cf", "Cs", "Zl", "Zp"}:
            return char
        if char in "\n\r\t":
            return {"\n": r"\n", "\r": r"\r", "\t": r"\t"}[char]
        point = ord(char)
        return f"\\x{point:02x}" if point < 256 else f"\\u{{{point:x}}}"

    return "".join(map(escape, value))


def clip(value, width: int) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bytes):
        # Do not hex-encode an entire BLOB just to show a few characters.
        original_size = 2 + len(value) * 2
        value = "0x" + value[:width].hex()
    else:
        value = str(value)
        original_size = len(value)
    text = safe_text(value[:width * 4])
    if original_size <= width * 4 and wcswidth(text) <= width:
        return text
    result = []
    remaining = width - 1
    for char in text:
        char_width = max(wcwidth(char), 0)
        if char_width > remaining:
            break
        result.append(char)
        remaining -= char_width
    return "".join(result) + "…"


def preview_cells(row, width, max_columns):
    cells = []
    for value in row[:max_columns]:
        if value is None:
            token = "data.null"
        elif isinstance(value, bool):
            token = "data.boolean"
        elif isinstance(value, (Number, Decimal)):
            token = "data.number"
        elif isinstance(value, (date, time)) or (isinstance(value, str) and ISO_TIMESTAMP.fullmatch(value)):
            token = "syntax.function"
        elif isinstance(value, Enum) or (isinstance(value, str) and not value):
            token = "data.string"
        else:
            token = "fg.primary"
        cells.append(('""' if isinstance(value, str) and not value else clip(value, width), token))
    return tuple(cells)


def table_lines(headers, rows, palette=PLAIN):
    if not headers:
        return
    widths = [wcswidth(header) for header in headers]
    for row in rows:
        for i, (text, _) in enumerate(row):
            widths[i] = max(widths[i], wcswidth(text))

    def rule(left, connection, right):
        return palette.paint("ui.border", left + connection.join("─" * (width + 2) for width in widths) + right)

    def row_line(cells):
        fields = []
        for width, (text, token) in zip(widths, cells, strict=True):
            pad = " " * (width - wcswidth(text))
            fields.append(palette.paint(token, pad + text if token == "data.number" else text + pad))
        border = palette.paint
        return border("ui.border", "│ ") + border("ui.border", " │ ").join(fields) + border("ui.border", " │")

    yield rule("┌", "┬", "┐")
    yield row_line((header, "ui.header") for header in headers)
    yield rule("├", "┼", "┤")
    yield from (row_line(row) for row in rows)
    yield rule("└", "┴", "┘")
