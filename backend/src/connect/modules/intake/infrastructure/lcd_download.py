"""Reading CMS's Medicare Coverage Database "Current LCDs" download.

The download is a zip of CSV files (in recent years a zip holding another zip of the CSV
files). This reads every CSV in it, at any depth, into tables by file name, then
`lcds_from_tables` maps the tables to LCDs. Only that one function knows the columns.

Proven on 1 December 2026 against CMS's file of 23 November 2026 (a zip holding
`current_lcd_csv.zip` beside an Access database): 950 LCD rows read as 851 LCDs, among them
L33718 PAP v52 (effective 2024-01-01, 22 codes), L33797 oxygen v50, L33820 hospital beds
v21 and L33822 glucose monitors v70, each with its four DME contractors. The file's
`display_id` is empty, so the id comes from `lcd_id` and is cleaned to L33718 on the way in.
"""

from __future__ import annotations

import csv
import html
import io
import re
import zipfile
from collections.abc import Mapping, Sequence

from connect.modules.intake.domain.lcd import Lcd

MAX_DEPTH = 3
"""Zips inside zips read, at most."""
MAX_FILE = 600 * 1024 * 1024
"""Bytes of one file inside the zip read, at most."""

Table = list[dict[str, str]]

_TAG = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"</?(p|br|li|ul|ol|h\d|div|tr|table)\b[^>]*>", re.IGNORECASE)


def _text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def tables_of(data: bytes, depth: int = 0) -> dict[str, Table]:
    """Every CSV file in the zip (and in zips inside it), by its file name in lower case
    without the folder or `.csv`. Rows are dicts by column name in lower case."""
    found: dict[str, Table] = {}
    csv.field_size_limit(MAX_FILE)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            if info.is_dir() or info.file_size > MAX_FILE:
                continue
            name = info.filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
            if name.endswith(".zip") and depth < MAX_DEPTH:
                found.update(tables_of(archive.read(info), depth + 1))
            elif name.endswith(".csv"):
                reader = csv.DictReader(io.StringIO(_text(archive.read(info))))
                found[name.removesuffix(".csv")] = [
                    {(key or "").strip().lower(): (value or "") for key, value in row.items()}
                    for row in reader
                ]
    return found


def plain(value: str) -> str:
    """HTML from the database as plain text: tags out, entities read, one blank line
    between blocks."""
    text = _BLOCK.sub("\n", value)
    text = html.unescape(_TAG.sub("", text))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _first(row: Mapping[str, str], *names: str) -> str:
    for name in names:
        value = row.get(name, "").strip()
        if value:
            return value
    return ""


def _number(value: str) -> int | None:
    digits = value.strip()
    return int(digits) if digits.isdigit() else None


def _date(value: str) -> str:
    """An ISO date from the file's date text (2024-01-01 or 01/01/2024 with or without a
    time). Empty when it does not read."""
    text = value.strip()
    found = re.match(r"(\d{4})-(\d{2})-(\d{2})", text)
    if found:
        return found.group(0)
    found = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", text)
    if found:
        month, day, year = found.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    return ""


def lcds_from_tables(tables: Mapping[str, Table], source: str = "") -> list[Lcd]:
    """The column mapping: the only place that knows the download's layout. Proven
    against CMS's file of 23 November 2026.

    Expected tables and columns (lower case):

    - `lcd`: `lcd_id` (digits, such as 33718), `lcd_version`, `title`, `display_id` or
      `determination_number` (L33718), `rev_eff_date` or `orig_det_eff_date`, `status`,
      and the narrative in `indication` and `doc_reqs` (HTML).
    - `lcd_x_hcpc_code`: `lcd_id`, `lcd_version`, `hcpc_code_id`.
    - `lcd_x_contractor`: `lcd_id`, `lcd_version`, `contractor_id`.
    - `contractor`: `contractor_id`, `contractor_bus_name`, and `contractor_number` or
      `contractor_type_id`.

    A row whose `status` is given and is not A (active) or blank is left out. Joins are on
    the LCD id and version."""
    lcd_rows = tables.get("lcd", [])
    codes: dict[tuple[str, str], list[str]] = {}
    for row in tables.get("lcd_x_hcpc_code", []):
        key = (row.get("lcd_id", "").strip(), row.get("lcd_version", "").strip())
        code = _first(row, "hcpc_code_id", "hcpc_code", "hcpcs_code")
        if code:
            codes.setdefault(key, []).append(code)
    names: dict[str, str] = {}
    for row in tables.get("contractor", []):
        number = _first(row, "contractor_number")
        name = _first(row, "contractor_bus_name", "contractor_name")
        cid = row.get("contractor_id", "").strip()
        if cid and name:
            names[cid] = f"{name} ({number})" if number else name
    contractors: dict[tuple[str, str], list[str]] = {}
    for row in tables.get("lcd_x_contractor", []):
        key = (row.get("lcd_id", "").strip(), row.get("lcd_version", "").strip())
        cid = row.get("contractor_id", "").strip()
        if cid:
            contractors.setdefault(key, []).append(names.get(cid, cid))
    found: list[Lcd] = []
    for row in lcd_rows:
        status = row.get("status", "").strip().upper()
        if status and status not in ("A", "ACTIVE"):
            continue
        raw_id = row.get("lcd_id", "").strip()
        version = row.get("lcd_version", "").strip()
        shown = _first(row, "display_id", "determination_number") or raw_id
        if not shown:
            continue
        parts = [
            plain(row.get(column, ""))
            for column in ("indication", "doc_reqs")
            if row.get(column, "").strip()
        ]
        found.append(
            Lcd(
                lcd_id=shown,
                title=_first(row, "title"),
                version=_number(version),
                effective=_date(_first(row, "rev_eff_date", "orig_det_eff_date")),
                contractors=tuple(contractors.get((raw_id, version), [])),
                hcpcs=tuple(codes.get((raw_id, version), [])),
                text="\n\n".join(parts),
                source=source,
            )
        )
    return found


def lcds_of(data: bytes, source: str = "") -> list[Lcd]:
    """The LCDs in a download. An LCD id that does not read is left to the caller to drop."""
    return lcds_from_tables(tables_of(data), source)


def first_names(lcds: Sequence[Lcd], count: int = 5) -> str:
    """A few LCD ids, for a log line."""
    return ", ".join(lcd.lcd_id for lcd in lcds[:count])
