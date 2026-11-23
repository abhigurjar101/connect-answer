"""Leads from files of every common kind, matching columns, and filling gaps."""

import io
import json

import pytest

from connect.modules.outreach.domain.intake import (
    Table,
    company_from_address,
    guess_mapping,
    name_from_address,
    prepare,
)
from connect.modules.outreach.domain.lead import clean_lead
from connect.modules.outreach.infrastructure.files import read_table
from connect.modules.outreach.tests.fakes import TENANT, World
from connect.platform.common.errors import ValidationError


def _xlsx(rows: list[list[object]]) -> bytes:
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    for row in rows:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _docx(rows: list[list[str]], text: str = "") -> bytes:
    import docx

    document = docx.Document()
    if text:
        document.add_paragraph(text)
    if rows:
        table = document.add_table(rows=len(rows), cols=len(rows[0]))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                table.cell(r, c).text = value
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


# Reading files


def test_a_spreadsheet_with_a_title_row_and_odd_headers_is_read() -> None:
    data = _xlsx(
        [
            ["E-mail Address", "Given Name", "Organisation", "Job Title", "Mobile", 12345],
            ["pat@acme.test", "Pat", "Acme", "Owner", "555-0100", None],
            [None, None, None, None, None, None],
            ["lee@beta.test", "Lee", "Beta", "", 5550101.0, None],
        ]
    )
    table = read_table("leads.xlsx", data)
    assert table.kind == "spreadsheet"
    assert len(table.rows) == 2
    mapping = guess_mapping(table.headers, table.rows)
    assert mapping[:5] == ["email", "first_name", "company", "title", "phone"]
    assert table.rows[1][4] == "5550101"


def test_a_semicolon_file_with_no_header_row_is_read() -> None:
    data = b"pat@acme.test;Pat;Acme\nlee@beta.test;Lee;Beta\n"
    table = read_table("export.txt", data)
    assert table.made_up_headers
    assert guess_mapping(table.headers, table.rows)[0] == "email"


def test_contact_cards_are_read() -> None:
    data = (
        b"BEGIN:VCARD\r\nVERSION:3.0\r\nN:Lee;Pat;;;\r\nFN:Pat Lee\r\nORG:Acme;Sales\r\n"
        b"EMAIL;TYPE=work:pat@acme.test\r\nTITLE:Owner\r\nEND:VCARD\r\n"
        b"BEGIN:VCARD\r\nFN:No Address\r\nEND:VCARD\r\n"
    )
    table = read_table("contacts.vcf", data)
    assert table.kind == "contacts"
    assert table.rows == (("pat@acme.test", "Pat", "Lee", "Pat Lee", "Acme", "Owner", "", ""),)


def test_json_is_read_as_a_list_of_contacts() -> None:
    data = json.dumps({"contacts": [{"email": "pat@acme.test", "company": "Acme"}]}).encode()
    table = read_table("people.json", data)
    assert table.headers == ("email", "company")


def test_a_word_file_with_a_table_is_read_as_a_table() -> None:
    table = read_table(
        "list.docx", _docx([["Email", "First name"], ["pat@acme.test", "Pat"]], "Our list")
    )
    assert table.rows == (("pat@acme.test", "Pat"),)


def test_a_word_letter_or_pasted_text_is_searched_for_addresses() -> None:
    table = read_table("notes.docx", _docx([], "Call Pat Lee <pat@acme.test> or sales@beta.test."))
    assert table.kind == "text"
    assert [row[0] for row in table.rows] == ["pat@acme.test", "sales@beta.test"]
    assert table.rows[0][1] == "Pat Lee"


def test_a_web_page_with_mailto_links_is_read() -> None:
    table = read_table(
        "team.html", b'<p>Write to <a href="mailto:pat@acme.test?subject=x">Pat</a></p>'
    )
    assert table.rows[0][0] == "pat@acme.test"


@pytest.mark.parametrize(
    ("name", "data", "words"),
    [
        ("empty.csv", b"", "empty"),
        ("photo.png", b"\x89PNG....", "no contacts"),
        ("big.csv", b"x" * 5_000_001, "5 MB"),
        ("broken.xlsx", b"PK\x03\x04not really", "could not be opened"),
        ("nothing.txt", b"no addresses in here at all", "no email addresses"),
    ],
)
def test_files_that_cannot_be_used_are_explained(name: str, data: bytes, words: str) -> None:
    with pytest.raises(ValidationError, match=words):
        read_table(name, data)


# Missing details


def test_a_name_is_taken_from_a_clear_address_only() -> None:
    assert name_from_address("pat.lee@acme.test") == ("Pat", "Lee")
    assert name_from_address("pat_lee@acme.test") == ("Pat", "Lee")
    assert name_from_address("plee@acme.test") == ("", "")
    assert name_from_address("info@acme.test") == ("", "")
    assert name_from_address("pat.lee2@acme.test") == ("", "")


def test_a_company_is_taken_from_a_business_domain_only() -> None:
    assert company_from_address("pat@acme-dental.com") == ("Acme Dental", "https://acme-dental.com")
    assert company_from_address("pat@gmail.com") == ("", "")


def _table() -> Table:
    return Table(
        headers=("Email", "Name", "Company"),
        rows=(
            ("pat.lee@acme-dental.com", "", ""),
            ("info@beta.test", "", "Beta"),
            ("sam@gmail.com", "Sam Rivera", ""),
            ("", "No Address", "X"),
            ("not-an-address", "", ""),
            ("PAT.LEE@acme-dental.com", "", ""),
        ),
        kind="spreadsheet",
    )


def test_prepare_fills_clear_gaps_and_reports_the_rest() -> None:
    prepared = prepare(_table(), ["email", "full_name", "company"], fill_gaps=True)
    emails = [row.email for row in prepared.rows]
    assert emails == ["pat.lee@acme-dental.com", "info@beta.test", "sam@gmail.com"]
    first = prepared.rows[0]
    assert (first.first_name, first.last_name, first.company) == ("Pat", "Lee", "Acme Dental")
    assert first.guessed == ("first_name", "company")
    assert prepared.rows[1].first_name == ""
    assert prepared.rows[2].first_name == "Sam" and prepared.rows[2].company == ""
    assert prepared.guessed == {"first_name": 1, "company": 1}
    assert prepared.incomplete == 2
    assert prepared.shared_inboxes == 1
    assert prepared.repeated == 1
    assert [(row.line, row.reason) for row in prepared.invalid] == [
        (5, "no email address"),
        (6, "not an email address"),
    ]


def test_without_filling_gaps_nothing_is_guessed() -> None:
    prepared = prepare(_table(), ["email", "full_name", "company"], fill_gaps=False)
    assert prepared.rows[0].first_name == ""
    assert prepared.guessed == {}


@pytest.mark.parametrize(
    ("mapping", "words"),
    [
        (["", "full_name", "company"], "email"),
        (["email", "email", ""], "one column"),
        (["email", "favourite", ""], "from the list"),
        (["email"], "each column"),
    ],
)
def test_a_bad_column_match_is_refused(mapping: list[str], words: str) -> None:
    with pytest.raises(ValidationError, match=words):
        prepare(_table(), mapping, fill_gaps=True)


# Through the desk


async def test_a_file_import_adds_leads_into_a_new_group_and_skips_known_ones() -> None:
    world = World()
    await world.hired()
    await world.desk.add_lead(
        TENANT, clean_lead(email="lee@beta.test", first_name="Lee", last_name="", company="Beta")
    )
    data = _xlsx(
        [["Email", "Name"], ["pat.lee@acme.test", ""], ["lee@beta.test", "Lee"], ["bad", ""]]
    )
    preview = await world.desk.preview_file(TENANT, filename="leads.xlsx", data=data)
    assert preview.mapping == ["email", "full_name"]
    assert preview.rows == 3
    result = await world.desk.import_file(
        TENANT,
        filename="leads.xlsx",
        data=data,
        mapping=None,
        fill_gaps=True,
        new_group="Spring list",
    )
    assert (result.added, result.duplicates, result.invalid_total) == (1, 1, 1)
    assert result.group is not None and result.group.size == 2
    page = await world.desk.leads(TENANT, query="", status=None, limit=10, offset=0, needs=True)
    assert [lead.email for lead in page.items] == ["pat.lee@acme.test"]


async def test_editing_a_lead_clears_the_guess_for_what_was_changed() -> None:
    world = World()
    await world.hired()
    await world.desk.import_file(
        TENANT,
        filename="a.csv",
        data=b"Email\npat.lee@acme-dental.com\n",
        mapping=None,
        fill_gaps=True,
    )
    lead = next(iter(world.leads.rows.values()))
    assert lead.guessed == ("first_name", "company")
    changed = await world.desk.update_lead(
        TENANT,
        lead.id,
        clean_lead(email=lead.email, first_name="Patricia", last_name="Lee", company="Acme Dental"),
        template_id=None,
    )
    assert changed.guessed == ("company",)
    with pytest.raises(ValidationError, match="address cannot change"):
        await world.desk.update_lead(
            TENANT,
            lead.id,
            clean_lead(email="other@acme.test", first_name="", last_name="", company=""),
            template_id=None,
        )


async def test_putting_known_leads_in_a_group_matches_the_exact_address_only() -> None:
    world = World()
    await world.hired()
    for email in ("pat@acme.test", "xpat@acme.test"):
        await world.desk.add_lead(
            TENANT, clean_lead(email=email, first_name="", last_name="", company="")
        )
    result = await world.desk.import_file(
        TENANT,
        filename="a.csv",
        data=b"Email\npat@acme.test\n",
        mapping=None,
        fill_gaps=False,
        new_group="Only Pat",
    )
    assert (result.added, result.duplicates) == (0, 1)
    members = world.groups.members[result.group.id]  # type: ignore[union-attr]
    emails = {world.leads.rows[member].email for member in members}
    assert emails == {"pat@acme.test"}
