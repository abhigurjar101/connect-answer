"""Tabular parsers: CSV/TSV/TXT, XLSX/XLSM (with merged-cell propagation), XLS, and ODS."""

from __future__ import annotations

import csv
import io
import zipfile
from typing import Any
from xml.etree import ElementTree as ET

from connect.modules.importing.domain.analyzer import ParsedTable, detect_header_and_clean
from connect.platform.common.errors import ValidationError

MAX_CELL = 2000
MAX_COLUMNS = 120
MAX_UNPACKED = 100_000_000


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()[:MAX_CELL]


def decode_bytes(data: bytes) -> tuple[str, str]:
    """Detect BOM/encoding cleanly across UTF-8, UTF-16, and Windows-1252/Latin-1."""
    # Without a BOM, arbitrary even-length Windows text decodes as plausible UTF-16.
    encodings = ["utf-8-sig"]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings.insert(0, "utf-16")
    elif b"\x00" in data[:128]:
        encodings.append(
            "utf-16-le" if data[1:128:2].count(0) > data[:128:2].count(0) else "utf-16-be"
        )
    for encoding in encodings:
        try:
            text = data.decode(encoding)
            if "\x00" not in text:
                return text, encoding
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace"), "cp1252"


def check_zip_bounds(data: bytes, *, max_unpacked: int = MAX_UNPACKED) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            total = sum(item.file_size for item in archive.infolist())
            if total > max_unpacked:
                raise ValidationError("this file is too large once opened")
    except zipfile.BadZipFile as exc:
        raise ValidationError("this file could not be opened. Save it again and retry") from exc


def parse_delimited(data: bytes, *, max_rows: int = 100_000) -> list[ParsedTable]:
    text, encoding = decode_bytes(data)
    sample = text[:20_000]
    try:
        dialect: Any = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [[_cell(cell) for cell in row] for row in csv.reader(io.StringIO(text), dialect)]
    return [
        detect_header_and_clean(
            rows,
            sheet_name="Sheet1",
            detected_encoding=encoding,
            max_rows=max_rows,
            max_columns=MAX_COLUMNS,
        )
    ]


def parse_xlsx(data: bytes, *, max_rows: int = 100_000, preview: bool = False) -> list[ParsedTable]:
    import openpyxl

    check_zip_bounds(data)
    try:
        # Load non-read-only when workbook is modest so merged cell ranges and cached
        # formula results (`data_only=True`) can both be inspected cleanly.
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=False, data_only=True)
    except Exception as exc:
        raise ValidationError("this spreadsheet could not be opened") from exc

    tables: list[ParsedTable] = []
    try:
        for sheet in book.worksheets:
            raw_rows: list[list[str]] = [
                [_cell(val) for val in row[:MAX_COLUMNS]]
                for row in sheet.iter_rows(
                    values_only=True,
                    max_col=min(sheet.max_column, MAX_COLUMNS),
                    max_row=min(sheet.max_row, max_rows + (1 if preview else 20)),
                )
            ]
            if not any(any(c for c in r) for r in raw_rows):
                continue

            # Propagate merged-cell top-left values deterministically (FR 14).
            for merged in sheet.merged_cells.ranges:
                if merged.min_row > len(raw_rows) or merged.min_col > MAX_COLUMNS:
                    continue
                top_left = raw_rows[merged.min_row - 1][merged.min_col - 1]
                if not top_left:
                    continue
                max_r = min(merged.max_row, len(raw_rows))
                max_c = min(merged.max_col, MAX_COLUMNS)
                for r in range(merged.min_row - 1, max_r):
                    while len(raw_rows[r]) < max_c:
                        raw_rows[r].append("")
                    for c in range(merged.min_col - 1, max_c):
                        if not raw_rows[r][c]:
                            raw_rows[r][c] = top_left

            if any(any(c for c in r) for r in raw_rows):
                tables.append(
                    detect_header_and_clean(
                        raw_rows,
                        sheet_name=sheet.title,
                        detected_encoding="xlsx",
                        max_rows=max_rows,
                        max_columns=MAX_COLUMNS,
                    )
                )
    finally:
        book.close()

    if not tables:
        raise ValidationError("this spreadsheet is empty")
    return tables


def parse_xls(data: bytes, *, max_rows: int = 100_000, preview: bool = False) -> list[ParsedTable]:
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data, on_demand=True)
    except Exception as exc:
        raise ValidationError("this spreadsheet could not be opened") from exc

    tables: list[ParsedTable] = []
    for sheet in book.sheets():
        if not preview and sheet.nrows > max_rows + 20:
            raise ValidationError(f"a file can hold at most {max_rows} rows. Split it")
        rows = [
            [_cell(value) for value in sheet.row_values(index)[:MAX_COLUMNS]]
            for index in range(min(sheet.nrows, max_rows + 1) if preview else sheet.nrows)
        ]
        if any(any(c for c in r) for r in rows):
            tables.append(
                detect_header_and_clean(
                    rows,
                    sheet_name=sheet.name,
                    detected_encoding="xls",
                    max_rows=max_rows,
                    max_columns=MAX_COLUMNS,
                )
            )
    if not tables:
        raise ValidationError("this spreadsheet is empty")
    return tables


def parse_ods(data: bytes, *, max_rows: int = 100_000, preview: bool = False) -> list[ParsedTable]:
    """Parse OpenDocument Spreadsheets (.ods) safely without external C dependencies."""
    check_zip_bounds(data)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if "content.xml" not in archive.namelist():
                raise ValidationError("this ODS spreadsheet is missing content.xml")
            xml_bytes = archive.read("content.xml")
    except zipfile.BadZipFile as exc:
        raise ValidationError("this ODS spreadsheet could not be opened") from exc

    if b"<!DOCTYPE" in xml_bytes[:4096] or b"<!ENTITY" in xml_bytes[:4096]:
        raise ValidationError("ODS XML entities are not allowed")

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValidationError("this ODS spreadsheet contains invalid XML") from exc

    ns_table = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    ns_text = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    tables: list[ParsedTable] = []

    for tbl_el in root.iter(f"{ns_table}table"):
        sheet_name = tbl_el.attrib.get(f"{ns_table}name", "Sheet1")
        rows: list[list[str]] = []
        for row_el in tbl_el.iter(f"{ns_table}table-row"):
            row_cells: list[str] = []
            for cell_el in row_el:
                if not cell_el.tag.endswith(("table-cell", "covered-table-cell")):
                    continue
                repeat = int(cell_el.attrib.get(f"{ns_table}number-columns-repeated", "1"))
                repeat = min(repeat, MAX_COLUMNS - len(row_cells))
                text_parts = ["".join(p.itertext()) for p in cell_el.iter(f"{ns_text}p")]
                cell_val = _cell(" ".join(text_parts))
                for _ in range(max(1, repeat)):
                    if len(row_cells) < MAX_COLUMNS:
                        row_cells.append(cell_val)
            if any(row_cells):
                rows.append(row_cells)
            if len(rows) >= max_rows + (1 if preview else 20):
                break
        if rows:
            tables.append(
                detect_header_and_clean(
                    rows,
                    sheet_name=sheet_name,
                    detected_encoding="ods",
                    max_rows=max_rows,
                    max_columns=MAX_COLUMNS,
                )
            )
    if not tables:
        raise ValidationError("this ODS spreadsheet is empty")
    return tables
