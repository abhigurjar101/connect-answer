"""Leads: the people Sam may write to, and reading them from a spreadsheet file."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

# Only `active` leads may be contacted. The other three are permanent stops: adding the
# same address again never brings the lead back.
LeadStatus = Literal["active", "do_not_contact", "unsubscribed", "bounced", "replied"]
LeadSource = Literal["manual", "import", "file"]
LEAD_STATUSES: frozenset[str] = frozenset(
    {"active", "do_not_contact", "unsubscribed", "bounced", "replied"}
)

MAX_IMPORT_ROWS = 2000
MAX_IMPORT_CHARS = 1_000_000
MAX_INVALID_SHOWN = 20

_EMAIL = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")

_HEADERS: dict[str, str] = {
    "email": "email",
    "e-mail": "email",
    "email address": "email",
    "work email": "email",
    "first name": "first_name",
    "firstname": "first_name",
    "first": "first_name",
    "given name": "first_name",
    "last name": "last_name",
    "lastname": "last_name",
    "last": "last_name",
    "surname": "last_name",
    "name": "full_name",
    "full name": "full_name",
    "company": "company",
    "company name": "company",
    "organization": "company",
    "business": "company",
    "account": "company",
}


@dataclass(frozen=True, slots=True)
class Lead:
    id: UUID
    tenant_id: UUID
    email: str
    first_name: str
    last_name: str
    company: str
    status: LeadStatus
    source: LeadSource
    created_at: datetime
    title: str = ""
    phone: str = ""
    website: str = ""
    city: str = ""
    industry: str = ""
    notes: str = ""
    # Details Sam filled in by guessing, such as a first name taken from the address.
    guessed: tuple[str, ...] = ()
    # An email chosen for this lead. None uses its group's email or the default one.
    template_id: UUID | None = None
    # How sure the source was of the address: verified, pattern, guess, unknown, or ""
    # when it did not say (campaigns, t_0063).
    certainty: str = ""
    # The person this one is a backup contact for, if any. Never emailed by itself.
    backup_of: UUID | None = None
    # Organization link & move tracking.
    org_id: UUID | None = None
    # Why this person may have moved to another organization, or "" (t_0064).
    moved: str = ""
    # Universal Import Engine custom fields & extended identity keys (t_0119).
    custom_fields: dict[str, str] = field(default_factory=dict)
    phone_e164: str = ""
    composite_identity_hash: str = ""


@dataclass(frozen=True, slots=True)
class LeadDetails:
    email: str
    first_name: str
    last_name: str
    company: str
    title: str = ""
    phone: str = ""
    website: str = ""
    city: str = ""
    industry: str = ""
    notes: str = ""
    guessed: tuple[str, ...] = ()
    custom_fields: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class InvalidRow:
    line: int
    reason: str


@dataclass(frozen=True, slots=True)
class ParsedImport:
    rows: tuple[LeadDetails, ...]
    invalid: tuple[InvalidRow, ...]
    # Addresses that appear more than once in the file. The first one is kept.
    repeated: int


def clean_email(value: str) -> str:
    cleaned = value.strip().lower()
    if len(cleaned) > 254 or not _EMAIL.match(cleaned):
        raise ValidationError("enter a valid email address")
    return cleaned


def _name(value: str, *, label: str, limit: int) -> str:
    cleaned = " ".join(value.split())
    if len(cleaned) > limit:
        raise ValidationError(f"{label} is too long (at most {limit} characters)")
    return cleaned


def clean_custom_fields(raw: dict[str, str] | None) -> dict[str, str]:
    if not raw:
        return {}
    cleaned: dict[str, str] = {}
    for key, value in raw.items():
        norm = re.sub(r"[^a-z0-9_]+", "_", str(key).strip().lower()).strip("_")[:64]
        if not norm:
            continue
        cleaned[norm] = " ".join(str(value).split())[:2000]
    return cleaned


def clean_lead(
    *,
    email: str,
    first_name: str,
    last_name: str,
    company: str,
    title: str = "",
    phone: str = "",
    website: str = "",
    city: str = "",
    industry: str = "",
    notes: str = "",
    custom_fields: dict[str, str] | None = None,
    allow_blank_email: bool = False,
) -> LeadDetails:
    cleaned_email = "" if (allow_blank_email and not email.strip()) else clean_email(email)
    return LeadDetails(
        email=cleaned_email,
        first_name=_name(first_name, label="the first name", limit=80),
        last_name=_name(last_name, label="the last name", limit=80),
        company=_name(company, label="the company", limit=160),
        title=_name(title, label="the job title", limit=120),
        phone=_name(phone, label="the phone", limit=40),
        website=_name(website, label="the website", limit=200),
        city=_name(city, label="the city", limit=80),
        industry=_name(industry, label="the industry", limit=80),
        notes=" ".join(notes.split())[:500],
        custom_fields=clean_custom_fields(custom_fields),
    )


def parse_csv(text: str) -> ParsedImport:
    """Read leads from CSV text. The first row names the columns; one must be an email
    column. A row that cannot be used is reported with its line number, not dropped
    silently."""
    if len(text) > MAX_IMPORT_CHARS:
        raise ValidationError("this file is too large. Split it into smaller files")
    lines = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    lines = [line for line in lines if any(cell.strip() for cell in line)]
    if not lines:
        raise ValidationError("this file is empty")
    columns = [_HEADERS.get(" ".join(cell.strip().lower().split()), "") for cell in lines[0]]
    if "email" not in columns:
        raise ValidationError("the first row must name the columns, and one must be Email")
    body = lines[1:]
    if len(body) > MAX_IMPORT_ROWS:
        raise ValidationError(f"a file can hold at most {MAX_IMPORT_ROWS} leads")

    rows: list[LeadDetails] = []
    invalid: list[InvalidRow] = []
    seen: set[str] = set()
    repeated = 0
    for number, line in enumerate(body, start=2):
        cells: dict[str, str] = {}
        for column, cell in zip(columns, line, strict=False):
            if column and column not in cells:
                cells[column] = cell
        first, last = cells.get("first_name", ""), cells.get("last_name", "")
        if not first and not last and cells.get("full_name", "").strip():
            first, _, last = cells["full_name"].strip().partition(" ")
        try:
            lead = clean_lead(
                email=cells.get("email", ""),
                first_name=first,
                last_name=last,
                company=cells.get("company", ""),
            )
        except ValidationError as error:
            invalid.append(InvalidRow(line=number, reason=error.message))
            continue
        if lead.email in seen:
            repeated += 1
            continue
        seen.add(lead.email)
        rows.append(lead)
    return ParsedImport(rows=tuple(rows), invalid=tuple(invalid), repeated=repeated)
