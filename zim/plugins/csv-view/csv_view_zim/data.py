"""Bounded CSV loading and attachment storage, independent of GTK."""

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from io import StringIO
from math import isfinite
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from uuid import uuid4


MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10000
MAX_COLUMNS = 64
MAX_SERIES = 8
DELIMITERS = {'auto': None, 'comma': ',', 'semicolon': ';', 'tab': '\t'}
ENCODINGS = {'utf-8': 'utf-8-sig', 'windows-1252': 'cp1252'}
ATTACHMENT = re.compile(r'csv-[a-f0-9]{32}\.csv\Z')


@dataclass(frozen=True)
class Table:
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


def attachment(folder, name):
    if not ATTACHMENT.fullmatch(name):
        raise ValueError('Invalid CSV attachment name.')
    return Path(folder) / name


def read_bytes(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('The CSV attachment is missing or is not a regular file.')
    with path.open('rb') as stream:
        contents = stream.read(MAX_BYTES + 1)
    if len(contents) > MAX_BYTES:
        raise ValueError('CSV files must be 5 MiB or smaller.')
    return contents


def parse_csv(contents, delimiter='auto', header=True, encoding='utf-8'):
    text = contents.decode(ENCODINGS.get(encoding, 'utf-8-sig'))
    if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]', text):
        raise ValueError('The CSV contains unsupported control characters.')
    separator = DELIMITERS.get(delimiter)
    if separator is None:
        try:
            separator = csv.Sniffer().sniff(text[:16384], delimiters=',;\t').delimiter
        except csv.Error:
            separator = ','
    records = []
    width = 0
    for row in csv.reader(StringIO(text, newline=''), delimiter=separator, strict=True):
        if not row:
            continue
        if len(row) > MAX_COLUMNS:
            raise ValueError(f'CSV files may contain at most {MAX_COLUMNS} columns.')
        if len(records) >= MAX_ROWS + int(header):
            raise ValueError(f'CSV files may contain at most {MAX_ROWS:,} data rows.')
        width = max(width, len(row))
        records.append(row)
    if not records:
        raise ValueError('The CSV file is empty.')
    titles = records.pop(0) if header else []
    headers = tuple((titles[i].strip() if i < len(titles) else '') or f'Column {i + 1}' for i in range(width))
    return Table(headers, tuple(tuple(row + [''] * (width - len(row))) for row in records))


def import_csv(folder, contents, name=None):
    if name is None:
        name = f'csv-{uuid4().hex}.csv'
    target = attachment(folder, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix='.csv-view-', delete=False) as stream:
            pending = Path(stream.name)
            stream.write(contents)
        os.replace(pending, target)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)
    return name


def number(text, decimal_comma=False):
    try:
        value = float(text.replace(',', '.') if decimal_comma else text)
        return value if isfinite(value) and abs(value) <= 1e300 else None
    except ValueError:
        return None


def date_value(text):
    try:
        date = datetime.fromisoformat(text.strip())
        return date.replace(tzinfo=timezone.utc).timestamp() if date.tzinfo is None else date.timestamp()
    except (ValueError, OverflowError, OSError):
        return None
