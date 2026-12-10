"""The HCPCS Level II load and the rental months rule. Every file here is a tiny synthetic
zip built by the test, in each format CMS publishes: the fixed-width text file, the
spreadsheet and a CSV. Descriptions are invented."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable
from datetime import date
from uuid import UUID

import openpyxl
import pytest

from connect.modules.reference.application.hcpcs import HcpcsReference
from connect.modules.reference.domain.hcpcs import (
    CAPPED_RENTAL_MONTHS,
    OXYGEN_RENTAL_MONTHS,
    HcpcsCode,
    plain_name,
    rental_rule,
)
from connect.modules.reference.infrastructure.hcpcs_download import (
    COLUMNS,
    effective_of,
    hcpcs_of,
)
from connect.modules.reference.tests.fakes import MemoryHcpcsStore

TENANT = UUID("11111111-1111-4111-8111-111111111111")

# (code, sequence, record id, long part, short, pricing, added, action effective, ended)
RECORDS: list[tuple[str, str, str, str, str, str, str, str, str]] = [
    ("   XA", "00100", "7", "Sample modifier", "Sample modifier", "", "20200101", "", ""),
    (
        "E0601",
        "00100",
        "3",
        "Sample airway device",
        "Sample airway device",
        "36",
        "19880101",
        "20140101",
        "",
    ),
    (
        "E0470",
        "00100",
        "3",
        "Sample assist device, first line,",
        "Sample assist device",
        "36",
        "19880101",
        "20140101",
        "",
    ),
    ("E0470", "00300", "4", "third line.", "", "", "", "", ""),
    ("E0470", "00200", "4", "second line,", "", "", "", "", ""),
    (
        "E1390",
        "00100",
        "3",
        "Sample oxygen unit",
        "Sample oxygen unit",
        "33",
        "20000101",
        "20040101",
        "",
    ),
    ("A7030", "00100", "3", "Sample mask, each", "Sample mask", "32", "20030101", "20030101", ""),
    # Ended before the file's quarter: left out.
    (
        "A4466",
        "00100",
        "3",
        "Sample ended item",
        "Sample ended item",
        "00",
        "20000101",
        "20170101",
        "20161231",
    ),
    # Ends after the quarter starts: still in force on the effective date.
    (
        "A4400",
        "00100",
        "3",
        "Sample ending item",
        "Sample ending item",
        "34",
        "20000101",
        "20261201",
        "20261231",
    ),
]
HEADINGS = (
    "HCPC",
    "SEQNUM",
    "RECID",
    "LONG DESCRIPTION",
    "SHORT DESCRIPTION",
    "PRICE1",
    "ADD DT",
    "ACT EFF DT",
    "TERM DT",
)
EFFECTIVE = date(2026, 10, 1)
TXT_NAME = "HCPC2026_OCT_ANWEB_09232026.txt"


def _line(record: tuple[str, ...]) -> str:
    """One record laid out at the positions `COLUMNS` names, 320 characters."""
    code, seq, recid, long, short, pricing, added, acted, ended = record
    chars = [" "] * 320
    for key, value in (
        ("code", code),
        ("sequence", seq),
        ("record_id", recid),
        ("long", long),
        ("short", short),
        ("pricing", pricing),
        ("added", added),
        ("action_effective", acted),
        ("terminated", ended),
        ("action", "N"),
    ):
        col = COLUMNS[key]
        width = col.end - col.start + 1
        chars[col.start - 1 : col.end] = list(value[:width].ljust(width))
    return "".join(chars).rstrip()


def _zip(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()


def _txt_zip() -> bytes:
    text = "\r\n".join(_line(r) for r in RECORDS) + "\r\n"
    return _zip(
        {
            TXT_NAME: text.encode("ascii"),
            "HCPC2026_recordlayout.txt": b"layout",
            "proc_notes_OCT2026.txt": b"notes",
        }
    )


def _xlsx_zip() -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(HEADINGS)
    for record in RECORDS:
        sheet.append(record)
    data = io.BytesIO()
    book.save(data)
    # A transaction report beside it must not be read as the codes.
    return _zip(
        {
            "HCPC2026_OCT_ANWEB_09232026.xlsx": data.getvalue(),
            "HCPC2026_OCT_ANWEB_Transaction Report_09262026.xlsx": b"not a sheet",
        }
    )


def _csv_zip() -> bytes:
    lines = [",".join(HEADINGS)] + [",".join(f'"{v}"' for v in record) for record in RECORDS]
    return _zip({"HCPC2026_OCT_ANWEB.csv": "\n".join(lines).encode("utf-8")})


@pytest.mark.parametrize("build", [_txt_zip, _xlsx_zip, _csv_zip])
def test_each_format_gives_the_same_codes(build: Callable[[], bytes]) -> None:
    effective, codes = hcpcs_of(build(), "october-2026-alpha-numeric-hcpcs-file.zip")
    by = {c.code: c for c in codes}
    assert effective == EFFECTIVE
    # The modifier and the code ended before the quarter are left out.
    assert sorted(by) == ["A4400", "A7030", "E0470", "E0601", "E1390"]
    # Continuation records join the long description in sequence order.
    assert by["E0470"].long_description == (
        "Sample assist device, first line, second line, third line."
    )
    assert by["E0470"].short_description == "Sample assist device"
    assert by["E0601"].pricing_indicator == "36"
    assert by["E1390"].pricing_indicator == "33"
    assert by["A4400"].terminated_on == date(2026, 12, 31)
    assert by["E0601"].added_on == date(1988, 1, 1)


def test_the_text_file_is_preferred_over_the_spreadsheet() -> None:
    both = _zip(
        {
            TXT_NAME: _line(RECORDS[1]).encode("ascii"),
            "HCPC2026_OCT_ANWEB_09232026.xlsx": b"broken sheet",
        }
    )
    _effective, codes = hcpcs_of(both)
    assert [c.code for c in codes] == ["E0601"]


def test_a_zip_without_a_file_of_codes_is_refused() -> None:
    with pytest.raises(ValueError, match="no HCPCS file"):
        hcpcs_of(_zip({"readme.txt": b"nothing"}))


def test_effective_date_from_the_names() -> None:
    assert effective_of("HCPC2027_JAN_ANWEB_v2.txt") == date(2027, 1, 1)
    assert effective_of("x", "january-2027-alpha-numeric-hcpcs-file.zip") == date(2027, 1, 1)
    assert effective_of("codes.txt") is None
    # No name says it: the day given.
    _eff, codes = hcpcs_of(_line(RECORDS[1]).encode(), "codes.txt", today=date(2026, 5, 5))
    assert _eff == date(2026, 5, 5) and [c.code for c in codes] == ["E0601"]


def test_rental_months_by_payment_category() -> None:
    # From the file's pricing indicator.
    assert rental_rule("E0601", "36").months == CAPPED_RENTAL_MONTHS == 13
    assert rental_rule("E1390", "33").months == OXYGEN_RENTAL_MONTHS == 36
    assert rental_rule("E1390", "33").source == "hcpcs_file"
    assert rental_rule("E0465", "31").kind == "no_cap"
    assert rental_rule("E0465", "31").months is None
    for indicator in ("32", "34", "35", "37", "38", "39", "40", "45"):
        assert rental_rule("A7030", indicator).kind == "purchase"
        assert rental_rule("A7030", indicator).months is None
    # Another indicator in the file: a person decides.
    assert rental_rule("E1399", "46").kind == "unknown"
    # Without the file: the fallback table.
    assert rental_rule("K0738") == rental_rule("K0738", "")
    assert rental_rule("K0738").months == 36 and rental_rule("K0738").source == "fallback"
    for code in (
        "E1390",
        "E1391",
        "E1392",
        "E0431",
        "E0433",
        "E0434",
        "E0439",
        "E0441",
        "E0442",
        "E0443",
        "E0444",
    ):
        assert rental_rule(code).months == 36, code
    assert rental_rule("E0601").months == 13
    assert rental_rule("A4604").kind == "purchase"
    assert rental_rule("E9999").source == "none"
    # The client's fee schedule wins over both.
    assert rental_rule("E0601", "36", fee_months=10).months == 10
    assert rental_rule("E0601", "36", fee_months=10).source == "fee_schedule"
    assert rental_rule("E1390", "33", fee_months=24).kind == "oxygen"


def test_plain_name() -> None:
    assert plain_name(HcpcsCode("E0601", "cont  airway pressure device")) == (
        "Cont airway pressure device"
    )
    assert plain_name(None) == ""


async def test_the_reference_loads_once_per_file_and_reads_by_code() -> None:
    store = MemoryHcpcsStore()
    reference = HcpcsReference(store)
    effective, codes = hcpcs_of(_txt_zip(), "october-2026-alpha-numeric-hcpcs-file.zip")
    first = await reference.load(TENANT, codes, effective=effective, source="oct.zip")
    assert (first.kept, first.skipped) == (5, False)
    again = await reference.load(TENANT, codes, effective=effective, source="oct.zip")
    assert again.skipped
    found = await reference.codes(TENANT, ["e0601", "E1390", "Z9999", "bad"])
    assert sorted(found) == ["E0601", "E1390"]
    with pytest.raises(ValueError):
        await reference.load(TENANT, [], effective=effective, source="empty.zip")
