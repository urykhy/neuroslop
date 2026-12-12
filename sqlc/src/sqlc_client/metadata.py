"""Translate only explicit client commands; native PostgreSQL SHOW stays SQL."""

import re

from .errors import ClientError
from .scripts import DOLLAR, WORD

IDENT = r'(?:"(?:[^"\x00]|"")+"|[^\W\d][\w$]*)'
RELATION = rf'{IDENT}(?:\s*\.\s*{IDENT})?'


def match(text):
    text = text.strip().removesuffix(";").rstrip()
    simple = " ".join(text.upper().split())
    commands = {
        "SHOW TABLES": "tables", r"\DT": "tables",
        "SHOW VIEWS": "views", r"\DV": "views",
        "SHOW SCHEMAS": "schemas", r"\DN": "schemas",
        "SHOW DATABASES": "databases", r"\L": "databases",
    }
    if simple in commands:
        return commands[simple], None
    found = re.fullmatch(rf"(SHOW\s+CREATE\s+TABLE|DESCRIBE|\\d)\s+({RELATION})", text, re.IGNORECASE)
    if found:
        return ("ddl" if found[1].upper().startswith("SHOW") else "describe"), found[2]
    if re.match(r"(?:SHOW\s+CREATE\s+TABLE|DESCRIBE)(?:\s|$)", text, re.IGNORECASE):
        raise ClientError("expected a table name, optionally schema-qualified or double-quoted")
    return None


RELATIONS = """
    SELECT n.nspname AS schema, c.relname AS name,
           CASE c.relkind WHEN 'r' THEN 'table' WHEN 'p' THEN 'partitioned table'
             WHEN 'f' THEN 'foreign table' WHEN 'v' THEN 'view'
             WHEN 'm' THEN 'materialized view' END AS type
    FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ({kinds}) AND pg_catalog.pg_table_is_visible(c.oid)
      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
    ORDER BY n.nspname, c.relname
"""

LIST = {
    "tables": RELATIONS.format(kinds="'r', 'p', 'f'"),
    "views": RELATIONS.format(kinds="'v', 'm'"),
    "schemas": """
        SELECT nspname AS schema, pg_catalog.pg_get_userbyid(nspowner) AS owner
        FROM pg_catalog.pg_namespace WHERE NOT pg_catalog.starts_with(nspname, 'pg_')
        ORDER BY nspname
    """,
    "databases": """
        SELECT datname AS database, pg_catalog.pg_get_userbyid(datdba) AS owner,
               pg_catalog.pg_encoding_to_char(encoding) AS encoding
        FROM pg_catalog.pg_database WHERE datallowconn ORDER BY datname
    """,
}

RESOLVE = """
    SELECT c.oid, n.nspname, c.relname, c.relkind, c.relpersistence
    FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE c.oid = pg_catalog.to_regclass(%s)
"""

DESCRIBE = """
    SELECT a.attname AS column, pg_catalog.format_type(a.atttypid, a.atttypmod) AS type,
           NOT a.attnotnull AS nullable,
           pg_catalog.pg_get_expr(d.adbin, d.adrelid) AS default,
           NULLIF(a.attidentity, '') AS identity, NULLIF(a.attgenerated, '') AS generated
    FROM pg_catalog.pg_attribute a LEFT JOIN pg_catalog.pg_attrdef d
      ON a.attrelid = d.adrelid AND a.attnum = d.adnum
    WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum
"""


def dump_pattern(schema: str, table: str) -> str:
    # pg_dump patterns interpret glob/regex metacharacters outside double quotes.
    return ".".join('"' + part.replace('"', '""') + '"' for part in (schema, table))


DUMP_TOKEN = re.compile(rf"--|/\*|[Ee]'|'|\"|{DOLLAR.pattern}|{WORD.pattern}")
BLOCK_TOKEN = re.compile(r"/\*|\*/")
ESCAPE_TOKEN = re.compile(r"['\\]")


def compact_dump(lines):
    """Stream a schema-only pg_dump without SQL comments or blank separator lines."""
    quote = None
    escaped_string = False
    depth = 0
    for raw in lines:
        line = raw.removesuffix("\n")
        # A blank line inside a literal is data, not a separator.
        preserve_empty = quote is not None
        if not preserve_empty and not depth and line.startswith("\\"):
            yield line  # Keep the dump's psql directives, including \restrict.
            continue
        parts = []
        i = 0
        while i < len(line):
            if depth:
                marker = BLOCK_TOKEN.search(line, i)
                if marker is None:
                    break
                depth += 1 if marker[0] == "/*" else -1
                i = marker.end()
            elif quote is not None:
                if escaped_string:
                    marker = ESCAPE_TOKEN.search(line, i)
                    end = marker.start() if marker else -1
                else:
                    end = line.find(quote, i)
                if end == -1:
                    parts.append(line[i:])
                    break
                stop = end + len(quote)
                if escaped_string and line[end] == "\\":
                    stop += 1
                elif quote in ("'", '"') and line[stop:stop + 1] == quote:
                    stop += 1  # Doubled quote inside a value or identifier.
                else:
                    quote = None
                    escaped_string = False
                parts.append(line[i:stop])
                i = stop
            else:
                token = DUMP_TOKEN.search(line, i)
                if token is None:
                    parts.append(line[i:])
                    break
                parts.append(line[i:token.start()])
                mark = token[0]
                if mark == "--":
                    break
                if mark == "/*":
                    parts.append(" ")  # Removing an inline comment must not join its neighboring tokens.
                    depth = 1
                else:
                    parts.append(mark)
                    if mark in ("'", '"', "E'", "e'") or DOLLAR.fullmatch(mark):
                        quote = mark[-1] if mark in ("E'", "e'") else mark
                        escaped_string = mark in ("E'", "e'")
                i = token.end()
        text = "".join(parts)
        if text.strip() or preserve_empty:
            yield text if quote is not None else text.rstrip()
