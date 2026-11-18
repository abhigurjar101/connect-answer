"""Turning any file of contacts into leads, and filling gaps sensibly.

A file arrives as a table: a header row and data rows. Each column is matched to a lead
detail by its name, and the person can change the match before importing. When a detail
is missing, Sam fills only what it can tell for certain from the address, marks it as
guessed, and never invents a name for a shared inbox such as info@.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from connect.modules.outreach.domain.lead import (
    MAX_IMPORT_ROWS,
    InvalidRow,
    LeadDetails,
    clean_lead,
)
from connect.platform.common.errors import ValidationError

FIELDS: tuple[str, ...] = (
    "email",
    "first_name",
    "last_name",
    "full_name",
    "company",
    "title",
    "phone",
    "website",
    "city",
    "industry",
    "notes",
)

_NAMES: dict[str, tuple[str, ...]] = {
    "email": ("email", "e-mail", "email address", "e-mail address", "work email", "mail", "emails"),
    "first_name": ("first name", "firstname", "first", "given name", "forename", "fname"),
    "last_name": ("last name", "lastname", "last", "surname", "family name", "lname"),
    "full_name": ("name", "full name", "contact", "contact name", "person", "fn"),
    "company": (
        "company",
        "company name",
        "organization",
        "organisation",
        "business",
        "account",
        "account name",
        "practice",
        "employer",
        "org",
    ),
    "title": ("title", "job title", "position", "role", "job", "designation"),
    "phone": ("phone", "phone number", "telephone", "tel", "mobile", "cell", "work phone"),
    "website": ("website", "web site", "url", "web", "domain", "site", "homepage"),
    "city": ("city", "town", "location", "locality"),
    "industry": ("industry", "sector", "vertical", "specialty", "speciality", "category"),
    "notes": ("notes", "note", "comments", "comment", "description"),
}
_LOOKUP = {alias: name for name, aliases in _NAMES.items() for alias in aliases}

EMAIL_IN_TEXT = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")

# Addresses that belong to a team, not a person: never guess a first name for them.
SHARED_INBOXES = frozenset(
    {
        "info",
        "sales",
        "contact",
        "admin",
        "office",
        "hello",
        "support",
        "team",
        "billing",
        "accounts",
        "help",
        "enquiries",
        "inquiries",
        "reception",
        "frontdesk",
        "mail",
        "marketing",
        "hr",
        "jobs",
        "careers",
        "noreply",
        "no-reply",
    }
)
# Personal mail services: the domain says nothing about the company.
FREE_MAIL = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "hotmail.com",
        "outlook.com",
        "live.com",
        "msn.com",
        "aol.com",
        "icloud.com",
        "me.com",
        "mac.com",
        "proton.me",
        "protonmail.com",
        "gmx.com",
        "mail.com",
        "yandex.com",
        "zoho.com",
        "comcast.net",
        "verizon.net",
        "att.net",
    }
)


@dataclass(frozen=True, slots=True)
class Table:
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    # What the file was read as, for the person: "spreadsheet", "contacts", "text".
    kind: str
    # True when no header row was found and the columns were made up (Column 1, ...).
    made_up_headers: bool = False


@dataclass(frozen=True, slots=True)
class Prepared:
    rows: tuple[LeadDetails, ...]
    invalid: tuple[InvalidRow, ...]
    repeated: int
    # How many leads had a detail filled in by guessing, by detail.
    guessed: dict[str, int] = field(default_factory=lambda: {})
    # Leads still missing a first name or a company after guessing.
    incomplete: int = 0
    shared_inboxes: int = 0


def _key(header: str) -> str:
    return " ".join(re.sub(r"[_\-.:]+", " ", header).strip().lower().split())


def guess_mapping(headers: tuple[str, ...], rows: tuple[tuple[str, ...], ...]) -> list[str]:
    """For each column, the lead detail it holds, or "" to leave it out. A column with no
    known name but full of email addresses is taken as the email column."""
    mapping = [_LOOKUP.get(_key(header), "") for header in headers]
    seen: set[str] = set()
    for index, name in enumerate(mapping):
        if name in seen:
            mapping[index] = ""
        elif name:
            seen.add(name)
    if "email" not in seen:
        sample = rows[:50]
        for index in range(len(headers)):
            values = [row[index] for row in sample if index < len(row) and row[index].strip()]
            if values and sum(bool(EMAIL_IN_TEXT.fullmatch(v.strip())) for v in values) * 2 > len(
                values
            ):
                mapping[index] = "email"
                break
    return mapping


def clean_mapping(mapping: list[str], width: int) -> list[str]:
    if len(mapping) != width:
        raise ValidationError("choose what each column holds")
    chosen = [name.strip() for name in mapping]
    used = [name for name in chosen if name]
    if any(name not in FIELDS for name in used):
        raise ValidationError("choose what each column holds from the list")
    if len(used) != len(set(used)):
        raise ValidationError("each detail can come from one column only")
    if "email" not in used:
        raise ValidationError("choose the column that holds the email address")
    return chosen


def _title_case(text: str) -> str:
    return " ".join(part[:1].upper() + part[1:].lower() for part in text.split())


def name_from_address(address: str) -> tuple[str, str]:
    """A first and last name from an address like pat.lee@ or pat_lee@. Empty when the
    address does not clearly hold a name."""
    local = address.split("@", 1)[0].lower()
    if local in SHARED_INBOXES or any(char.isdigit() for char in local):
        return "", ""
    parts = [part for part in re.split(r"[._-]+", local) if part]
    if len(parts) == 2 and all(len(part) > 1 and part.isalpha() for part in parts):
        return _title_case(parts[0]), _title_case(parts[1])
    return "", ""


def company_from_address(address: str) -> tuple[str, str]:
    """A company name and website from a business address's domain. Empty for personal
    mail services."""
    domain = address.split("@", 1)[1].lower() if "@" in address else ""
    if not domain or domain in FREE_MAIL:
        return "", ""
    label = domain.split(".")[0]
    if len(label) < 2:
        return "", ""
    return _title_case(re.sub(r"[-_]+", " ", label)), f"https://{domain}"


def is_shared(address: str) -> bool:
    return address.split("@", 1)[0].lower() in SHARED_INBOXES


def prepare(table: Table, mapping: list[str], *, fill_gaps: bool) -> Prepared:
    """Clean every row, report the ones that cannot be used, and fill gaps if asked."""
    chosen = clean_mapping(mapping, len(table.headers))
    if len(table.rows) > MAX_IMPORT_ROWS:
        raise ValidationError(f"a file can hold at most {MAX_IMPORT_ROWS} leads. Split it")
    rows: list[LeadDetails] = []
    invalid: list[InvalidRow] = []
    seen: set[str] = set()
    repeated = 0
    guessed: dict[str, int] = {}
    incomplete = 0
    shared = 0
    first_line = 1 if table.made_up_headers else 2
    for number, line in enumerate(table.rows, start=first_line):
        cells = {
            name: line[index].strip() if index < len(line) else ""
            for index, name in enumerate(chosen)
            if name
        }
        email = cells.get("email", "")
        found = EMAIL_IN_TEXT.search(email)
        if not email:
            invalid.append(InvalidRow(line=number, reason="no email address"))
            continue
        if found is None:
            invalid.append(InvalidRow(line=number, reason="not an email address"))
            continue
        first, last = cells.get("first_name", ""), cells.get("last_name", "")
        if not first and not last and cells.get("full_name"):
            first, _, last = cells["full_name"].partition(" ")
        try:
            lead = clean_lead(
                email=found.group(0),
                first_name=first,
                last_name=last,
                company=cells.get("company", ""),
                title=cells.get("title", ""),
                phone=cells.get("phone", ""),
                website=cells.get("website", ""),
                city=cells.get("city", ""),
                industry=cells.get("industry", ""),
                notes=cells.get("notes", ""),
            )
        except ValidationError as error:
            invalid.append(InvalidRow(line=number, reason=error.message))
            continue
        if lead.email in seen:
            repeated += 1
            continue
        seen.add(lead.email)
        filled: list[str] = []
        if fill_gaps:
            if not lead.first_name:
                given, family = name_from_address(lead.email)
                if given:
                    lead = _with(lead, first_name=given, last_name=lead.last_name or family)
                    filled.append("first_name")
            if not lead.company:
                company, site = company_from_address(lead.email)
                if company:
                    lead = _with(lead, company=company, website=lead.website or site)
                    filled.append("company")
        for name in filled:
            guessed[name] = guessed.get(name, 0) + 1
        if filled:
            lead = _with(lead, guessed=tuple(filled))
        if is_shared(lead.email):
            shared += 1
        if not lead.first_name or not lead.company:
            incomplete += 1
        rows.append(lead)
    return Prepared(
        rows=tuple(rows),
        invalid=tuple(invalid),
        repeated=repeated,
        guessed=guessed,
        incomplete=incomplete,
        shared_inboxes=shared,
    )


def _with(lead: LeadDetails, **changes: object) -> LeadDetails:
    from dataclasses import replace

    return replace(lead, **changes)  # type: ignore[arg-type]


def table_from_text(text: str) -> Table:
    """Every email address found in free text, one per row, with the name written just
    before it when there is one (as in "Pat Lee <pat@acme.test>")."""
    rows: list[tuple[str, ...]] = []
    seen: set[str] = set()
    for match in EMAIL_IN_TEXT.finditer(text):
        address = match.group(0).lower()
        if address in seen:
            continue
        seen.add(address)
        # Only the words just before the address, on the same line and in the same cell.
        before = re.split(r"[\n,;|\t:]", text[max(0, match.start() - 60) : match.start()])[-1]
        named = re.search(r"((?:[A-Z][a-z]+ ){0,2}[A-Z][a-z]+)\s*[<(\[]?\s*$", before)
        words = named.group(1).split()[-2:] if named else []
        rows.append((address, " ".join(words)))
    if not rows:
        raise ValidationError("no email addresses were found in this file")
    return Table(headers=("Email", "Name"), rows=tuple(rows), kind="text")
