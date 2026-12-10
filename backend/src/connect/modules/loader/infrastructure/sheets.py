"""A staged file read into rows: UTF-8 CSV (a byte order mark is allowed; Windows-1252
read when it is not UTF-8) or an Excel workbook (.xlsx, its first sheet with values).

Empty rows are left out; each row keeps its line in the file. Error words never carry a
value from the file.
"""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import date, datetime

from connect.modules.loader.domain.staging import DEFAULT_MAX_ROWS
from connect.platform.common.errors import ValidationError

MAX_UNPACKED = 200 * 1024 * 1024


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return (
            value.date().isoformat() if value.time() == datetime.min.time() else value.isoformat()
        )
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _rows(raw: list[list[str]], limit: int) -> tuple[list[str], list[tuple[int, list[str]]]]:
    start = next((i for i, row in enumerate(raw) if any(c.strip() for c in row)), None)
    if start is None:
        raise ValidationError("the file is empty")
    header = [c.strip() for c in raw[start]]
    rows: list[tuple[int, list[str]]] = []
    for index in range(start + 1, len(raw)):
        row = raw[index]
        if any(c.strip() for c in row):
            rows.append((index + 1, row))
            if len(rows) > limit:
                break
    return header, rows


def _csv(data: bytes, limit: int) -> tuple[list[str], list[tuple[int, list[str]]]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    try:
        raw = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error:
        raise ValidationError("the file is not a CSV file") from None
    return _rows(raw, limit)


def _xlsx(data: bytes, limit: int) -> tuple[list[str], list[tuple[int, list[str]]]]:
    import openpyxl

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED:
                raise ValidationError("the workbook is too large once opened")
    except zipfile.BadZipFile:
        raise ValidationError("the workbook could not be opened. Save it again and retry") from None
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ValidationError("the workbook could not be opened. Save it again and retry") from None
    try:
        for sheet in book.worksheets:
            raw: list[list[str]] = []
            for index, row in enumerate(sheet.iter_rows(values_only=True)):
                if index > limit + 1:
                    break
                raw.append([_cell(value) for value in row])
            if any(any(c for c in row) for row in raw):
                return _rows(raw, limit)
    finally:
        book.close()
    raise ValidationError("the workbook is empty")


def read_sheet(
    file_name: str, data: bytes, *, limit: int = DEFAULT_MAX_ROWS
) -> tuple[list[str], list[tuple[int, list[str]]]]:
    if file_name.lower().endswith(".xlsx"):
        return _xlsx(data, limit)
    return _csv(data, limit)
