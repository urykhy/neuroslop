"""Write in the destination directory and publish atomically without overwriting."""

import csv
import gzip
import json
import os
import tempfile
from contextlib import contextmanager, nullcontext
from datetime import date, time
from pathlib import Path

from .errors import ClientError


def encode(value):
    if isinstance(value, bytes):
        return "0x" + value.hex()
    if isinstance(value, (date, time)):
        return value.isoformat()
    return str(value)


class Export:
    def __init__(self, file, format, *, quote_nonnull=False):
        self.file = file
        self.format = format
        self.used = False
        self.count = 0
        self.quote_nonnull = quote_nonnull

    def write(self, columns, rows):
        if self.used:
            raise ClientError("--output requires exactly one result set")
        self.used = True
        if self.format == "jsonl":
            if len(set(columns)) != len(columns):
                raise ClientError("JSON Lines export requires distinct column names; use SQL aliases")
            for row in rows:
                try:
                    line = json.dumps(dict(zip(columns, row, strict=True)), default=encode,
                                      ensure_ascii=False, allow_nan=False)
                except (TypeError, ValueError) as exc:
                    raise ClientError(f"cannot encode JSON Lines row {self.count + 1}: {exc}") from None
                print(line, file=self.file)
                self.count += 1
        else:
            delimiter = "\t" if self.format == "tsv" else ","
            writer = csv.writer(self.file, delimiter=delimiter)
            writer.writerow(columns)
            if self.quote_nonnull:
                writer = csv.writer(self.file, delimiter=delimiter, quoting=csv.QUOTE_NOTNULL)
            for row in rows:
                if self.quote_nonnull and len(row) == 1 and row[0] is None:
                    self.file.write("\r\n")
                else:
                    writer.writerow(encode(value) if isinstance(value, bytes) else value for value in row)
                self.count += 1


@contextmanager
def export_to(path: Path, format: str | None, *, transfer=False):
    path = path.expanduser()
    if path.exists() or path.is_symlink():
        raise ClientError(f"refusing to overwrite {path}")
    format = format or {".tsv": "tsv", ".jsonl": "jsonl", ".ndjson": "jsonl"}.get(
        path.suffix.lower(), "csv"
    )
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent,
                                     prefix=".sqlc-", delete_on_close=False) as file:
        compress = transfer and path.suffix.lower() == ".gz"
        with (gzip.open(file.buffer, "wt", encoding="utf-8", newline="") if compress else nullcontext(file)) as output:
            export = Export(output, format, quote_nonnull=transfer)
            yield export
            if not export.used:
                raise ClientError("export requires exactly one result set; the script produced none")
        file.close()
        try:
            os.link(file.name, path)
        except FileExistsError:
            raise ClientError(f"refusing to overwrite {path}") from None
