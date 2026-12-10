"""Reading a contacts file of almost any kind into a table.

Spreadsheets (.xlsx, .xlsm, .xls), delimited text (.csv, .tsv, .txt), contact cards (.vcf),
JSON, Word (.docx), PDF, and web pages. A file with a table is read as a table; one
without (a PDF letter, a pasted email) is searched for email addresses.

Files come from customers, so limits are strict: 5 MB, 5,000 rows, 60 columns, 50 PDF
pages, and nothing in a file is ever run.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from html.parser import HTMLParser
from typing import Any, cast

from connect.modules.outreach.domain.intake import EMAIL_IN_TEXT, Table, table_from_text
from connect.platform.common.errors import ValidationError

MAX_BYTES = 5_000_000
MAX_ROWS = 5_000
MAX_COLUMNS = 60
MAX_PAGES = 50
MAX_CELL = 500
# A spreadsheet is a zip; refuse one that would unpack to something huge.
MAX_UNPACKED = 100_000_000

SPREADSHEET = (".xlsx", ".xlsm")
TEXT_TABLES = (".csv", ".tsv", ".tab")


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()[:MAX_CELL]


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(encoding)
            if "\x00" not in text:
                return text
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace")


def _rectangle(rows: list[list[str]], *, kind: str) -> Table:
    """A table from raw rows: blank rows dropped, the first row with an email-like
    column name, or else with no email in it, taken as the header."""
    rows = [row[:MAX_COLUMNS] for row in rows if any(cell.strip() for cell in row)]
    if not rows:
        raise ValidationError("this file is empty")
    if len(rows) > MAX_ROWS + 1:
        raise ValidationError(f"a file can hold at most {MAX_ROWS} rows. Split it")
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    first = rows[0]
    looks_like_data = any(EMAIL_IN_TEXT.fullmatch(cell.strip()) for cell in first)
    if looks_like_data:
        headers = tuple(f"Column {number}" for number in range(1, width + 1))
        return Table(
            headers=headers,
            rows=tuple(tuple(row) for row in rows),
            kind=kind,
            made_up_headers=True,
        )
    headers = tuple(cell or f"Column {number}" for number, cell in enumerate(first, start=1))
    return Table(headers=headers, rows=tuple(tuple(row) for row in rows[1:]), kind=kind)


def _delimited(text: str) -> Table:
    sample = text[:20_000]
    try:
        dialect: Any = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [[_cell(cell) for cell in row] for row in csv.reader(io.StringIO(text), dialect)]
    return _rectangle(rows, kind="spreadsheet")


def _check_zip(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED:
                raise ValidationError("this file is too large once opened")
    except zipfile.BadZipFile as exc:
        raise ValidationError("this file could not be opened. Save it again and retry") from exc


def _xlsx(data: bytes) -> Table:
    import openpyxl

    _check_zip(data)
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ValidationError("this spreadsheet could not be opened") from exc
    try:
        for sheet in book.worksheets:
            rows: list[list[str]] = []
            for index, row in enumerate(sheet.iter_rows(values_only=True)):
                if index > MAX_ROWS + 1:
                    raise ValidationError(f"a file can hold at most {MAX_ROWS} rows. Split it")
                rows.append([_cell(value) for value in row[:MAX_COLUMNS]])
            if any(any(cell for cell in row) for row in rows):
                return _rectangle(rows, kind="spreadsheet")
    finally:
        book.close()
    raise ValidationError("this spreadsheet is empty")


def _xls(data: bytes) -> Table:
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data, on_demand=True)
    except Exception as exc:
        raise ValidationError("this spreadsheet could not be opened") from exc
    for sheet in book.sheets():
        if sheet.nrows > MAX_ROWS + 1:
            raise ValidationError(f"a file can hold at most {MAX_ROWS} rows. Split it")
        rows = [
            [_cell(value) for value in sheet.row_values(index)[:MAX_COLUMNS]]
            for index in range(sheet.nrows)
        ]
        if any(any(cell for cell in row) for row in rows):
            return _rectangle(rows, kind="spreadsheet")
    raise ValidationError("this spreadsheet is empty")


def _vcards(text: str) -> Table:
    rows: list[list[str]] = []
    for card in re.split(r"(?im)^BEGIN:VCARD\s*$", text):
        if "END:VCARD" not in card.upper():
            continue
        # Folded lines continue with a space.
        lines = re.sub(r"\r?\n[ \t]", "", card).splitlines()
        values: dict[str, str] = {}
        for line in lines:
            name, _, value = line.partition(":")
            key = name.split(";")[0].upper()
            if key in ("FN", "ORG", "TITLE", "TEL", "EMAIL", "N", "URL") and key not in values:
                values[key] = value.strip()
        if "EMAIL" not in values:
            continue
        family, given = [*values.get("N", "").split(";"), "", ""][:2]
        rows.append(
            [
                values["EMAIL"],
                given,
                family,
                values.get("FN", ""),
                values.get("ORG", "").split(";")[0],
                values.get("TITLE", ""),
                values.get("TEL", ""),
                values.get("URL", ""),
            ]
        )
    if not rows:
        raise ValidationError("no contacts with an email address were found in this file")
    headers = ["Email", "First name", "Last name", "Name", "Company", "Title", "Phone", "Website"]
    return _rectangle([headers, *rows], kind="contacts")


def _json(text: str) -> Table:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValidationError("this file is not valid JSON") from exc
    if isinstance(data, dict):
        lists = [value for value in cast(dict[str, Any], data).values() if isinstance(value, list)]
        data = lists[0] if lists else [data]
    if not isinstance(data, list):
        raise ValidationError("this JSON file does not hold a list of contacts")
    records = [cast(dict[str, Any], item) for item in data if isinstance(item, dict)]
    if not records:
        return table_from_text(text)
    headers: list[str] = []
    for record in records[:200]:
        for key in record:
            if key not in headers and len(headers) < MAX_COLUMNS:
                headers.append(str(key))
    rows = [[_cell(record.get(key)) for key in headers] for record in records]
    return _rectangle([headers, *rows], kind="spreadsheet")


def _docx(data: bytes) -> Table:
    import docx

    _check_zip(data)
    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ValidationError("this Word file could not be opened") from exc
    for table in document.tables:
        rows = [[_cell(cell.text) for cell in row.cells] for row in table.rows]
        if any(EMAIL_IN_TEXT.search(" ".join(row)) for row in rows):
            return _rectangle(rows, kind="spreadsheet")
    return table_from_text("\n".join(paragraph.text for paragraph in document.paragraphs))


def _pdf(data: bytes) -> Table:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValidationError("this PDF is locked with a password")
        text = "\n".join(page.extract_text() or "" for page in reader.pages[:MAX_PAGES])
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError("this PDF could not be read") from exc
    return table_from_text(text)


class _Visible(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if name == "href" and value and value.lower().startswith("mailto:"):
                self.parts.append(" " + value[7:].split("?")[0] + " ")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _html(text: str) -> Table:
    parser = _Visible()
    parser.feed(text)
    return table_from_text(" ".join(parser.parts))


def read_table(filename: str, data: bytes) -> Table:
    """The table in a contacts file. Raises `ValidationError` with a sentence for the
    customer when the file cannot be used."""
    if not data:
        raise ValidationError("this file is empty")
    if len(data) > MAX_BYTES:
        raise ValidationError("this file is larger than 5 MB. Split it into smaller files")
    name = filename.strip().lower()
    if name.endswith(SPREADSHEET) or (data[:4] == b"PK\x03\x04" and name.endswith(".xlsx")):
        return _xlsx(data)
    if name.endswith(".xls"):
        return _xls(data)
    if name.endswith(".docx"):
        return _docx(data)
    if name.endswith(".pdf") or data[:5] == b"%PDF-":
        return _pdf(data)
    if name.endswith((".doc", ".ppt", ".pptx", ".zip", ".exe", ".png", ".jpg", ".jpeg", ".gif")):
        raise ValidationError(
            "this kind of file has no contacts Sam can read. Save it as a spreadsheet "
            "(.xlsx or .csv) and try again"
        )
    text = _decode(data)
    if name.endswith(".vcf") or text.lstrip().upper().startswith("BEGIN:VCARD"):
        return _vcards(text)
    if name.endswith(".json") or text.lstrip()[:1] in ("[", "{"):
        return _json(text)
    if name.endswith((".html", ".htm")) or text.lstrip()[:1] == "<":
        return _html(text)
    if name.endswith(TEXT_TABLES) or any(mark in text[:2000] for mark in (",", "\t", ";", "|")):
        table = _delimited(text)
        if any(EMAIL_IN_TEXT.search(" ".join(row)) for row in table.rows[:200]) or any(
            "mail" in header.lower() for header in table.headers
        ):
            return table
    return table_from_text(text)


def _docx_text(data: bytes) -> str:
    """A Word document's text, paragraph by paragraph. Line breaks inside a paragraph are
    kept (a signature's lines stay apart); paragraphs are separated by a blank line, and
    the items of one list by a single line break. Nothing else is changed."""
    import docx

    _check_zip(data)
    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ValidationError("this Word file could not be opened") from exc
    parts: list[str] = []
    previous_list = False
    for paragraph in document.paragraphs:
        text = paragraph.text
        if not text.strip():
            previous_list = False
            continue
        style = (paragraph.style.name if paragraph.style is not None else "") or ""
        is_list = "list" in style.lower()
        if parts:
            parts.append("\n" if is_list and previous_list else "\n\n")
        parts.append(text)
        previous_list = is_list
    if not parts:
        for table in document.tables:
            for row in table.rows:
                parts.append("\t".join(cell.text for cell in row.cells) + "\n")
    return "".join(parts)


def read_text(filename: str, data: bytes) -> str:
    """The text of a document (Word, PDF, web page or plain text), with its line breaks,
    for reading emails and instructions out of it. Raises `ValidationError` with a
    sentence for the customer when it cannot be read."""
    if not data:
        raise ValidationError("this file is empty")
    if len(data) > MAX_BYTES:
        raise ValidationError("this file is larger than 5 MB. Split it into smaller files")
    name = filename.strip().lower()
    if name.endswith(".docx"):
        return _docx_text(data)
    if name.endswith(".pdf") or data[:5] == b"%PDF-":
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise ValidationError("this PDF is locked with a password")
            return "\n".join(page.extract_text() or "" for page in reader.pages[:MAX_PAGES])
        except ValidationError:
            raise
        except Exception as exc:
            raise ValidationError("this PDF could not be read") from exc
    if name.endswith((".doc", ".ppt", ".pptx", ".zip", ".exe", ".png", ".jpg", ".jpeg", ".gif")):
        raise ValidationError(
            "Sam cannot read this kind of file. Save it as Word (.docx), PDF or text and try again"
        )
    text = _decode(data).replace("\r\n", "\n").replace("\r", "\n")
    if name.endswith((".html", ".htm")):
        parser = _Visible()
        parser.feed(text)
        return "".join(parser.parts)
    return text
