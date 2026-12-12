"""Write in the destination directory and publish atomically without overwriting."""

import csv
import json
import os
import tempfile
from contextlib import contextmanager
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
    def __init__(self, file, format):
        self.file = file
        self.format = format
        self.used = False
        self.count = 0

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
            writer = csv.writer(self.file, delimiter="\t" if self.format == "tsv" else ",")
            writer.writerow(columns)
            for row in rows:
                writer.writerow(encode(value) if isinstance(value, bytes) else value for value in row)
                self.count += 1


@contextmanager
def export_to(path: Path, format: str | None):
    path = path.expanduser()
    if path.exists() or path.is_symlink():
        raise ClientError(f"refusing to overwrite {path}")
    format = format or {".tsv": "tsv", ".jsonl": "jsonl", ".ndjson": "jsonl"}.get(
        path.suffix.lower(), "csv"
    )
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent,
                                     prefix=".sqlc-", delete_on_close=False) as file:
        export = Export(file, format)
        yield export
        if not export.used:
            raise ClientError("--output requires exactly one result set; the script produced none")
        file.close()
        try:
            os.link(file.name, path)
        except FileExistsError:
            raise ClientError(f"refusing to overwrite {path}") from None
