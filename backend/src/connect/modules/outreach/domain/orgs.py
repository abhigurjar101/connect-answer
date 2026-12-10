"""Organizations: the hospital, practice or company a person works at.

An organization is found by its email domain when the address is a business one, and by
its normalised name otherwise (a personal address such as gmail.com says nothing about
where someone works). Two people at one hospital share one organization; one person
listed at two hospitals is flagged as "may have moved".

Pure: no database, no web framework.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.modules.outreach.domain.intake import FREE_MAIL
from connect.platform.common.errors import ValidationError

# Words that do not tell organizations apart ("Acme Inc." is "Acme").
_SUFFIXES = frozenset(
    {
        "inc",
        "incorporated",
        "llc",
        "llp",
        "ltd",
        "limited",
        "corp",
        "corporation",
        "co",
        "company",
        "plc",
        "pc",
        "pa",
        "pllc",
        "the",
    }
)

# Notes that say the person changed jobs.
_MOVED = re.compile(
    r"\bmoved\b|\bleft\b|\bnow at\b|\bnow with\b|\bno longer (?:at|with)\b|\bjoined\b|"
    r"\bformerly\b|\bnew (?:role|job|employer)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class Org:
    id: UUID
    tenant_id: UUID
    name: str
    # The normalised name, e.g. "example general hospital".
    name_key: str
    # The business email domain, or "" when it is known by name only.
    domain: str
    do_not_contact: bool
    created_at: datetime
    updated_at: datetime
    # Filled in when listed: how many people Sam has there.
    people: int = 0


@dataclass(frozen=True, slots=True)
class OrgKey:
    """How one row's organization is found: its domain, else its normalised name. Both
    empty: the row has no organization."""

    domain: str
    name_key: str
    # The name to show and to save for a new organization.
    name: str

    @property
    def empty(self) -> bool:
        return not self.domain and not self.name_key

    @property
    def key(self) -> str:
        return f"domain:{self.domain}" if self.domain else f"name:{self.name_key}"


def name_key(name: str) -> str:
    """A company name reduced to what tells it apart: lower case, no punctuation, no
    "Inc." or "LLC"."""
    words = re.sub(r"[^a-z0-9 ]+", " ", name.lower().replace("&", " and ")).split()
    return " ".join(word for word in words if word not in _SUFFIXES)


def domain_of(email: str) -> str:
    """The business domain of an address, or "" for a personal mail service."""
    domain = email.rpartition("@")[2].strip().lower()
    if not domain or domain in FREE_MAIL:
        return ""
    return domain


def org_key(email: str, company: str) -> OrgKey:
    domain = domain_of(email)
    cleaned = " ".join(company.split())[:160]
    key = name_key(cleaned)
    if domain:
        return OrgKey(domain=domain, name_key=key, name=cleaned or domain)
    return OrgKey(domain="", name_key=key, name=cleaned)


def person_key(first_name: str, last_name: str) -> str:
    """A person's name reduced for matching across rows and files: "Dr. Pat O'Lee" and
    "pat olee" are the same. Empty when there is no full name (a first name alone is too
    common to match on)."""
    first = re.sub(r"[^a-z]+", "", first_name.lower())
    last = re.sub(r"[^a-z]+", "", last_name.lower())
    if not first or not last:
        return ""
    return f"{first} {last}"


def notes_say_moved(notes: str) -> bool:
    return bool(_MOVED.search(" ".join(notes.split())))


def moved_reason(*, notes: str = "", elsewhere: tuple[str, ...] = ()) -> str:
    """Why the person may have moved, in words, or "" when nothing says so."""
    places = [place for place in dict.fromkeys(elsewhere) if place]
    if len(places) >= 2:
        return f"Listed at {places[0]} and at {places[1]}."
    if notes_say_moved(notes):
        return "The notes say this person moved or left."
    return ""


def clean_domain(value: str) -> str:
    """A domain typed by a person: "@Example.org" or "https://www.example.org/x" is
    "example.org"."""
    text = value.strip().lower()
    text = re.sub(r"^[a-z]+://", "", text).split("/", 1)[0]
    text = text.rpartition("@")[2]
    if text.startswith("www."):
        text = text[4:]
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", text):
        raise ValidationError("enter a domain such as example.org")
    return text
