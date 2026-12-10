"""What the dataset parsers share: reading tables out of a zip (at any depth), CSV and
pipe-delimited text, HTML to plain text, and dates in the forms public files use.

Pure Python: nothing here fetches anything.
"""

from __future__ import annotations

import csv
import html
import io
import re
import zipfile
from collections.abc import Mapping
from datetime import date

MAX_DEPTH = 3
MAX_MEMBER = 600 * 1024 * 1024

Table = list[dict[str, str]]

_TAG = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"</?(p|br|li|ul|ol|h\d|div|tr|table)\b[^>]*>", re.IGNORECASE)


def decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def rows_of(text: str, delimiter: str = ",") -> Table:
    """Rows as dicts by column name in lower case, with spaces made underscores."""
    csv.field_size_limit(MAX_MEMBER)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    return [
        {
            (key or "").strip().lower().replace(" ", "_"): (value or "").strip()
            for key, value in row.items()
            if isinstance(key, str)
        }
        for row in reader
    ]


def is_zip(data: bytes) -> bool:
    return data[:4] == b"PK\x03\x04"


def tables_of(
    data: bytes, depth: int = 0, *, suffixes: tuple[str, ...] = (".csv",)
) -> dict[str, Table]:
    """Every table file in the zip (and zips inside it), by its file name in lower case
    without folder or suffix. A `.txt` file is read as pipe-delimited."""
    found: dict[str, Table] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            if info.is_dir() or info.file_size > MAX_MEMBER:
                continue
            name = info.filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
            if name.endswith(".zip") and depth < MAX_DEPTH:
                found.update(tables_of(archive.read(info), depth + 1, suffixes=suffixes))
                continue
            for suffix in suffixes:
                if name.endswith(suffix):
                    delimiter = "|" if suffix == ".txt" else ","
                    found[name.removesuffix(suffix)] = rows_of(
                        decode(archive.read(info)), delimiter
                    )
    return found


def one_table(data: bytes, file_name: str) -> Table:
    """A CSV (or pipe-delimited text) file, or the first such table in a zip."""
    if is_zip(data):
        tables = tables_of(data, suffixes=(".csv", ".txt"))
        if not tables:
            raise ValueError("the zip holds no CSV file")
        return next(iter(tables.values()))
    text = decode(data)
    first = text.split("\n", 1)[0]
    delimiter = (
        "|" if file_name.lower().endswith(".txt") or first.count("|") > first.count(",") else ","
    )
    return rows_of(text, delimiter)


def plain(value: str) -> str:
    """HTML as plain text: tags out, entities read, one blank line between blocks."""
    text = _BLOCK.sub("\n", value)
    text = html.unescape(_TAG.sub("", text))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def first(row: Mapping[str, str], *names: str) -> str:
    for name in names:
        value = row.get(name, "").strip()
        if value:
            return value
    return ""


def day(value: str) -> date | None:
    """A date from 2024-01-01, 01/01/2024 (with or without a time) or 20240101."""
    text = value.strip()
    try:
        found = re.match(r"(\d{4})-(\d{2})-(\d{2})", text)
        if found:
            return date(int(found.group(1)), int(found.group(2)), int(found.group(3)))
        found = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", text)
        if found:
            month, dd, year = found.groups()
            return date(int(year), int(month), int(dd))
        found = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", text)
        if found and text != "00000000":
            return date(int(found.group(1)), int(found.group(2)), int(found.group(3)))
    except ValueError:
        return None
    return None


def newest(values: list[date | None]) -> date | None:
    kept = [v for v in values if v is not None]
    return max(kept) if kept else None
