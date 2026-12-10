"""Reading CMS's quarterly HCPCS Level II file ("alpha-numeric HCPCS file").

CMS publishes a zip such as `october-2026-alpha-numeric-hcpcs-file.zip`. It holds the
codes as a fixed-width text file (`HCPC2026_OCT_ANWEB_09232026.txt`, 320 characters a
record) and the same data as a spreadsheet, beside other files (a transaction report,
corrections, the record layout, NOC codes, notes). The text file is read when the zip has
one; else the spreadsheet (.xlsx, .xls) or a CSV with the same column names.

Every column the load uses is named in `COLUMNS`, the only place that knows the layout:
its 1-based positions in the text file (from CMS's `HCPC2026_recordlayout.txt`, checked on
the October 2026 file) and its heading in the spreadsheet.

A code has one or more records. Record id 3 is a code's first line; record id 4 lines
carry on its long description. Ids 7 and 8 are modifiers (two characters in positions 4
and 5), which are left out. A code whose termination date is before the file's effective
date is left out.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from connect.modules.reference.domain.hcpcs import CODE, MAX_LONG, MAX_SHORT, HcpcsCode

MAX_FILE = 200 * 1024 * 1024
"""Bytes of one file inside the zip read, at most."""
MAX_DEPTH = 2
"""Zips inside zips read, at most."""

FIRST_LINE = "3"
CONTINUED = "4"


@dataclass(frozen=True, slots=True)
class Column:
    start: int
    """1-based first position in the text file."""
    end: int
    """1-based last position, inclusive."""
    headings: tuple[str, ...]
    """The spreadsheet's headings for it, in upper case."""


COLUMNS: dict[str, Column] = {
    "code": Column(1, 5, ("HCPC", "HCPCS")),
    "sequence": Column(6, 10, ("SEQNUM",)),
    "record_id": Column(11, 11, ("RECID",)),
    "long": Column(12, 91, ("LONG DESCRIPTION",)),
    "short": Column(92, 119, ("SHORT DESCRIPTION",)),
    "pricing": Column(120, 121, ("PRICE1", "PRICE CD1", "PRICING INDICATOR")),
    "coverage": Column(230, 230, ("COV", "COVERAGE")),
    "added": Column(269, 276, ("ADD DT", "ADD DATE")),
    "action_effective": Column(277, 284, ("ACT EFF DT", "ACTION EFFECTIVE DATE")),
    "terminated": Column(285, 292, ("TERM DT", "TERMINATION DATE")),
    "action": Column(293, 293, ("ACTION CD", "ACTION CODE")),
}


Record = dict[str, str]
"""One record by the keys of `COLUMNS`."""


def record_of_line(line: str) -> Record:
    """One record of the fixed-width text file."""
    text = line.rstrip("\r\n")
    return {key: text[col.start - 1 : col.end] for key, col in COLUMNS.items()}


def record_of_row(row: Mapping[str | None, object]) -> Record:
    """One spreadsheet or CSV row, by its headings."""
    upper = {str(name).strip().upper(): value for name, value in row.items() if name is not None}
    found: Record = {}
    for key, col in COLUMNS.items():
        value = next((upper[h] for h in col.headings if h in upper), None)
        found[key] = _cell(value)
    return found


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y%m%d")
    if isinstance(value, date):
        return value.strftime("%Y%m%d")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _day(text: str) -> date | None:
    digits = text.strip()
    if not re.fullmatch(r"\d{8}", digits):
        return None
    try:
        return date(int(digits[:4]), int(digits[4:6]), int(digits[6:]))
    except ValueError:
        return None


def codes_of(records: Iterable[Record], effective: date) -> list[HcpcsCode]:
    """The codes in force on `effective`, each with its long description joined from its
    first line and the lines that carry it on, in sequence order."""
    firsts: dict[str, Record] = {}
    longs: dict[str, list[tuple[str, str]]] = {}
    for record in records:
        code = record["code"].strip().upper()
        kind = record["record_id"].strip()
        if not CODE.match(code) or kind not in (FIRST_LINE, CONTINUED):
            continue
        if kind == FIRST_LINE and code not in firsts:
            firsts[code] = record
        longs.setdefault(code, []).append(
            (record["sequence"].strip().zfill(5), record["long"].strip())
        )
    found: list[HcpcsCode] = []
    for code, first in firsts.items():
        parts = [text for _seq, text in sorted(longs.get(code, [])) if text]
        item = HcpcsCode(
            code=code,
            short_description=" ".join(first["short"].split())[:MAX_SHORT],
            long_description=" ".join(" ".join(parts).split())[:MAX_LONG],
            pricing_indicator=first["pricing"].strip()[:2],
            added_on=_day(first["added"]),
            effective_on=_day(first["action_effective"]),
            terminated_on=_day(first["terminated"]),
        )
        if item.in_force(effective):
            found.append(item)
    return sorted(found, key=lambda item: item.code)


# ---- the zip ------------------------------------------------------------------------

_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("JAN", "JANUARY"),
            ("FEB", "FEBRUARY"),
            ("MAR", "MARCH"),
            ("APR", "APRIL"),
            ("MAY",),
            ("JUN", "JUNE"),
            ("JUL", "JULY"),
            ("AUG", "AUGUST"),
            ("SEP", "SEPTEMBER"),
            ("OCT", "OCTOBER"),
            ("NOV", "NOVEMBER"),
            ("DEC", "DECEMBER"),
        ),
        start=1,
    )
    for name in names
}


def effective_of(*names: str) -> date | None:
    """The first day of the quarter a file is for, from its name: `HCPC2026_OCT_ANWEB...`
    or `october-2026-alpha-numeric-hcpcs-file.zip`. None when no name says it."""
    for name in names:
        upper = name.upper()
        found = re.search(r"HCPC(\d{4})_([A-Z]{3})", upper)
        if found and found.group(2) in _MONTHS:
            return date(int(found.group(1)), _MONTHS[found.group(2)], 1)
        found = re.search(r"([A-Z]+)[-_ ](\d{4})[-_ ]ALPHA", upper)
        if found and found.group(1) in _MONTHS:
            return date(int(found.group(2)), _MONTHS[found.group(1)], 1)
    return None


def _text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _is_codes(name: str) -> bool:
    """The file of codes: "ANWEB" in its name, not the transaction report."""
    upper = name.upper()
    return "ANWEB" in upper and "TRANSACTION" not in upper


def _members(data: bytes, depth: int = 0) -> Iterator[tuple[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            if info.is_dir() or info.file_size > MAX_FILE:
                continue
            name = info.filename.replace("\\", "/").rsplit("/", 1)[-1]
            if name.lower().endswith(".zip"):
                if depth < MAX_DEPTH:
                    yield from _members(archive.read(info), depth + 1)
            else:
                yield name, archive.read(info)


def _rows_of_sheet(name: str, data: bytes) -> list[Record]:
    if name.lower().endswith(".xls"):
        import xlrd  # pyright: ignore[reportMissingTypeStubs]

        book = xlrd.open_workbook(file_contents=data)  # pyright: ignore[reportUnknownMemberType]
        sheet = book.sheet_by_index(0)  # pyright: ignore[reportUnknownMemberType]
        rows: list[Sequence[object]] = [
            sheet.row_values(i)  # pyright: ignore[reportUnknownMemberType]
            for i in range(sheet.nrows)  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        ]
    else:
        import openpyxl

        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        rows = [tuple(row) for row in book.worksheets[0].iter_rows(values_only=True)]
        book.close()
    if not rows:
        return []
    head = [_cell(cell) for cell in rows[0]]
    return [record_of_row(dict(zip(head, row, strict=False))) for row in rows[1:]]


def _rows_of_csv(data: bytes) -> list[Record]:
    reader = csv.DictReader(io.StringIO(_text(data)))
    return [record_of_row(dict(row)) for row in reader]


def records_of(name: str, data: bytes) -> list[Record]:
    """The records of one file of codes, by its kind."""
    lower = name.lower()
    if lower.endswith(".txt"):
        return [record_of_line(line) for line in _text(data).splitlines() if line.strip()]
    if lower.endswith((".xlsx", ".xls")):
        return _rows_of_sheet(name, data)
    if lower.endswith(".csv"):
        return _rows_of_csv(data)
    return []


_PREFERENCE = (".txt", ".xlsx", ".xls", ".csv")


def hcpcs_of(
    data: bytes, source: str = "", today: date | None = None
) -> tuple[date, list[HcpcsCode]]:
    """The codes in a CMS zip (or a bare text, spreadsheet or CSV file named by `source`),
    with the file's effective date. The text file is preferred over the spreadsheet. The
    effective date comes from the file's name, else the zip's, else `today`."""
    if zipfile.is_zipfile(io.BytesIO(data)):
        files = [(name, body) for name, body in _members(data) if _is_codes(name)]
    else:
        files = [(source.replace("\\", "/").rsplit("/", 1)[-1], data)]
    chosen: tuple[str, bytes] | None = None
    for ending in _PREFERENCE:
        chosen = next(((n, b) for n, b in files if n.lower().endswith(ending)), None)
        if chosen is not None:
            break
    if chosen is None:
        raise ValueError("the download holds no HCPCS file of codes (ANWEB .txt or .xlsx)")
    name, body = chosen
    effective = effective_of(name, source) or today or date.today()
    return effective, codes_of(records_of(name, body), effective)


def first_codes(codes: Sequence[HcpcsCode], count: int = 3) -> list[str]:
    """A few codes, for the load's log line. Business reference data only."""
    return [item.code for item in codes[:count]]


QUARTERLY_PAGE = "https://www.cms.gov/medicare/coding/hcpcsreleasecodesets/hcpcs-quarterly-update"
"""CMS's page that lists each quarter's alpha-numeric HCPCS file. Each quarter's file has
its own address; the page lists them all, newer quarters before they take effect."""
_QUARTER_FILE = re.compile(
    r"/files/zip/(january|april|july|october)-(\d{4})-alpha-numeric-hcpcs-files?\.zip",
    re.IGNORECASE,
)
_QUARTER_MONTH = {"january": 1, "april": 4, "july": 7, "october": 10}


def file_in_force(page: str, today: date, base: str = "https://www.cms.gov") -> str | None:
    """The address of the newest quarter's file that is already in effect on `today`, from
    the links on CMS's quarterly update page. A quarter that starts later (CMS lists it
    weeks ahead) is not used yet. None when the page lists no such file."""
    best: tuple[date, str] | None = None
    for found in _QUARTER_FILE.finditer(page):
        month, year = found.group(1).lower(), int(found.group(2))
        starts = date(year, _QUARTER_MONTH[month], 1)
        if starts <= today and (best is None or starts > best[0]):
            best = (starts, base.rstrip("/") + found.group(0))
    return best[1] if best else None
