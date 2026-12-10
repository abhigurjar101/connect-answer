"""Each client's directory of outside people (doctors and other referring professionals)
and outside places (facilities, practices): who they are, how to reach them, and how an
entry is found again from what a document says.

Directory entries are business contacts, not patient data. They are kept in plain columns
so they can be searched. Moved from Intake in wave 1, step 3; the rules are unchanged.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from itertools import pairwise
from typing import Literal
from uuid import UUID

from connect.modules.directory.domain.details import (
    PersonDetails,
    PlaceDetails,
    clean_person_details,
    clean_place_details,
)
from connect.modules.reference.domain.lists import ListDef, allows
from connect.platform.common.errors import ConflictError, ValidationError

EntrySource = Literal["person", "intake", "legacy"]
"""Who added the entry: a person, or the Intake employee from a fax."""

NPI_PREFIX = "80840"
"""The issuer prefix the NPI check digit is worked out over (ISO 7812)."""

# Words written with a doctor's name that are not part of it.
_TITLES = frozenset({"dr", "doctor"})
CREDENTIALS = frozenset(
    {
        "md",
        "do",
        "np",
        "pa",
        "pac",
        "aprn",
        "fnp",
        "dnp",
        "dpm",
        "dds",
        "dmd",
        "od",
        "rn",
        "phd",
        "crnp",
        "mbbs",
    }
)

_URL = re.compile(r"^https?://[^\s/]+\.[^\s]+$", re.I)
_NOT_WORD = re.compile(r"[^a-z0-9 ]")
_SPACES = re.compile(r"\s+")


def words(text: str) -> str:
    """Lower case, punctuation removed, single spaces."""
    return _SPACES.sub(" ", _NOT_WORD.sub(" ", text.casefold())).strip()


def phone_digits(value: str) -> str:
    """A US phone or fax number as 10 digits, a leading 1 dropped. Empty if it is not one."""
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 else ""


def npi_valid(npi: str) -> bool:
    """Whether an NPI is 10 digits with the right check digit: the Luhn check over
    "80840" and the first nine digits."""
    if len(npi) != 10 or not npi.isdigit():
        return False
    total = 0
    for position, digit in enumerate(reversed(NPI_PREFIX + npi[:9])):
        value = int(digit)
        if position % 2 == 0:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return (10 - total % 10) % 10 == int(npi[9])


def clean_npi(value: str, what: str = "the NPI") -> str:
    """An NPI as 10 digits, or empty. Anything else is refused."""
    digits = "".join(character for character in value if character.isdigit())
    if not value.strip():
        return ""
    if len(digits) != 10:
        raise ValidationError(f"{what} has 10 digits")
    if not npi_valid(digits):
        raise ValidationError(f"{what} {digits} is not a valid NPI: its check digit is wrong")
    return digits


def clean_phone(value: str, what: str) -> str:
    """A phone or fax number as 10 digits, or empty."""
    if not value.strip():
        return ""
    found = phone_digits(value)
    if not found:
        raise ValidationError(f"{what} needs a 10-digit number")
    return found


def _text(value: str, limit: int) -> str:
    return " ".join(value.split())[:limit]


def _email(value: str) -> str:
    text = value.strip()
    if text and ("@" not in text or " " in text or len(text) > 125):
        raise ValidationError("enter a valid email address")
    return text


def _state(lists: Sequence[ListDef], value: str) -> str:
    code = value.strip().upper()
    if not allows(lists, "us_state", code):
        raise ValidationError("choose the state from the list")
    return code


def _zip(value: str) -> str:
    text = value.strip()
    digits = "".join(character for character in text if character.isdigit())
    if text and len(digits) not in (5, 9):
        raise ValidationError("a ZIP code has 5 or 9 digits")
    return f"{digits[:5]}-{digits[5:]}" if len(digits) == 9 else digits


def _choice(lists: Sequence[ListDef], key: str, value: str, what: str) -> str:
    code = value.strip()
    if not allows(lists, key, code):
        raise ValidationError(f"choose {what} from the list")
    return code


def clean_website(value: str) -> str:
    text = value.strip()
    if text and (len(text) > 300 or not _URL.match(text)):
        raise ValidationError("a website starts with https:// or http://")
    return text


DAYS: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
"""Day 0 is Monday, as Python counts them."""
MAX_SPANS_A_DAY = 3
_CLOCK = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_MEDICAID = re.compile(r"^[A-Z0-9][A-Z0-9 -]{0,29}$")


@dataclass(frozen=True, slots=True)
class WorkingSpan:
    """One stretch of a day the office is open, in its own local time ("08:00" to
    "12:00"). A day with a lunch break has two."""

    day: int
    opens: str
    closes: str

    @property
    def label(self) -> str:
        return f"{DAYS[self.day]} {self.opens} to {self.closes}"


def clean_hours(spans: Sequence[WorkingSpan]) -> tuple[WorkingSpan, ...]:
    """Working hours: each span on a day of the week, opening before it closes, at most
    three a day, none overlapping. Sorted by day and time. None at all is "not known"."""
    cleaned: list[WorkingSpan] = []
    for span in spans:
        if not 0 <= span.day <= 6:
            raise ValidationError("a working day is Monday to Sunday")
        opens, closes = span.opens.strip(), span.closes.strip()
        if not _CLOCK.match(opens) or not _CLOCK.match(closes):
            raise ValidationError("write working hours as HH:MM, such as 08:30")
        if opens >= closes:
            raise ValidationError(f"on {DAYS[span.day]} the office must open before it closes")
        cleaned.append(WorkingSpan(span.day, opens, closes))
    cleaned.sort(key=lambda span: (span.day, span.opens))
    for day in range(7):
        same = [span for span in cleaned if span.day == day]
        if len(same) > MAX_SPANS_A_DAY:
            raise ValidationError(f"{DAYS[day]} has more than {MAX_SPANS_A_DAY} opening times")
        for before, after in pairwise(same):
            if after.opens < before.closes:
                raise ValidationError(f"the opening times on {DAYS[day]} overlap")
    return tuple(cleaned)


def clean_medicaid_id(value: str) -> str:
    """A Medicaid provider id: letters, digits, spaces and dashes, at most 30."""
    text = " ".join(value.split()).upper()
    if text and not _MEDICAID.match(text):
        raise ValidationError("a Medicaid id has letters, digits and dashes only, at most 30")
    return text


def clean_medicaid_state(lists: Sequence[ListDef], value: str) -> str:
    return _state(lists, value)


@dataclass(frozen=True, slots=True)
class Person:
    """An outside person: a doctor, or any other professional who refers or orders."""

    id: UUID
    tenant_id: UUID
    first_name: str
    last_name: str
    created_at: datetime
    updated_at: datetime
    credential: str = ""
    """MD, DO, NP, PA and so on."""
    npi: str = ""
    specialty: str = ""
    phone: str = ""
    fax: str = ""
    email: str = ""
    line1: str = ""
    line2: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    practice_name: str = ""
    notes: str = ""
    active: bool = True
    """An inactive person is not offered when choosing one, but stays on old records."""
    source: EntrySource = "person"
    created_by: UUID | None = None
    """None when an AI employee added the entry from a document."""
    updated_by: UUID | None = None
    legacy_id: str | None = None
    """The entry's id in the system it came from, written by the data loader (wave 7)."""
    contact_preference: str = ""
    """How they want documents sent, from the `doctor_contact_preference` list."""
    medicaid_id: str = ""
    medicaid_state: str = ""
    """The state whose Medicaid gave the id."""
    working_hours: tuple[WorkingSpan, ...] = ()
    rep_user_id: UUID | None = None
    """The organization's marketing rep for this doctor: one of its people."""
    pecos_enrolled: bool | None = None
    """Whether CMS's Order and Referring data listed the NPI for equipment when last asked.
    None: never asked."""
    pecos_checked_at: datetime | None = None
    details: PersonDetails = field(default_factory=PersonDetails)
    """Prefix, middle name, mobile, second rep and the old screen's other plain values."""

    @property
    def name(self) -> str:
        return " ".join(part for part in (self.first_name, self.last_name) if part)

    @property
    def label(self) -> str:
        """The name as shown to a person, with the credential and the NPI."""
        shown = f"{self.name}, {self.credential}" if self.credential else self.name
        return f"{shown} (NPI {self.npi})" if self.npi else shown


@dataclass(frozen=True, slots=True)
class Place:
    """An outside place: a facility, a practice, or any other organization."""

    id: UUID
    tenant_id: UUID
    name: str
    created_at: datetime
    updated_at: datetime
    kind: str = ""
    """The type of place, from the `facility_type` list."""
    npi: str = ""
    phone: str = ""
    fax: str = ""
    line1: str = ""
    line2: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    notes: str = ""
    active: bool = True
    source: EntrySource = "person"
    created_by: UUID | None = None
    updated_by: UUID | None = None
    legacy_id: str | None = None
    contact_preference: str = ""
    email: str = ""
    medicaid_id: str = ""
    medicaid_state: str = ""
    working_hours: tuple[WorkingSpan, ...] = ()
    rep_user_id: UUID | None = None
    """The organization's marketing rep for this place."""
    emergency_services: bool = False
    """The place offers emergency services (the old registration's location search)."""
    price_cents: int | None = None
    """The self-pay price the organization quotes at this place, in cents; None: no
    quote."""
    details: PlaceDetails = field(default_factory=PlaceDetails)
    """Location id, custom fields, second rep, the CRM tab's values and so on."""

    @property
    def label(self) -> str:
        return f"{self.name} (NPI {self.npi})" if self.npi else self.name


def clean_person(person: Person, lists: Sequence[ListDef]) -> Person:
    """A person as someone saved it, checked. A person needs a first and a last name."""
    cleaned = replace(
        person,
        first_name=_text(person.first_name, 60),
        last_name=_text(person.last_name, 60),
        credential=_choice(lists, "doctor_credential", person.credential, "the credential"),
        npi=clean_npi(person.npi, "the doctor's NPI"),
        specialty=_choice(lists, "speciality", person.specialty, "the speciality"),
        phone=clean_phone(person.phone, "the doctor's phone"),
        fax=clean_phone(person.fax, "the doctor's fax"),
        email=_email(person.email),
        line1=_text(person.line1, 120),
        line2=_text(person.line2, 120),
        city=_text(person.city, 60),
        state=_state(lists, person.state),
        zip=_zip(person.zip),
        practice_name=_text(person.practice_name, 200),
        notes=person.notes.strip()[:2000],
        contact_preference=_choice(
            lists, "doctor_contact_preference", person.contact_preference, "how they want documents"
        ),
        medicaid_id=clean_medicaid_id(person.medicaid_id),
        medicaid_state=_state(lists, person.medicaid_state),
        working_hours=clean_hours(person.working_hours),
        details=clean_person_details(person.details, lists),
    )
    if not cleaned.first_name or not cleaned.last_name:
        raise ValidationError("a doctor needs a first and a last name")
    _reachable(cleaned.contact_preference, cleaned.fax, cleaned.email)
    return cleaned


PREFERS_FAX = frozenset({"F", "B"})
PREFERS_EMAIL = frozenset({"E", "B"})
"""The starting codes of `doctor_contact_preference`: F fax, E email, B both."""


def _reachable(preference: str, fax: str, email: str) -> None:
    """A preference names a way the entry has a number or address for."""
    if preference in PREFERS_FAX and not fax:
        raise ValidationError("they want documents by fax: add the fax number")
    if preference in PREFERS_EMAIL and not email:
        raise ValidationError("they want documents by email: add the email address")


def clean_place(place: Place, lists: Sequence[ListDef]) -> Place:
    cleaned = replace(
        place,
        name=_text(place.name, 200),
        kind=_choice(lists, "facility_type", place.kind, "the facility type"),
        npi=clean_npi(place.npi, "the facility's NPI"),
        phone=clean_phone(place.phone, "the facility's phone"),
        fax=clean_phone(place.fax, "the facility's fax"),
        line1=_text(place.line1, 120),
        line2=_text(place.line2, 120),
        city=_text(place.city, 60),
        state=_state(lists, place.state),
        zip=_zip(place.zip),
        notes=place.notes.strip()[:2000],
        contact_preference=_choice(
            lists, "doctor_contact_preference", place.contact_preference, "how they want documents"
        ),
        email=_email(place.email),
        medicaid_id=clean_medicaid_id(place.medicaid_id),
        medicaid_state=_state(lists, place.medicaid_state),
        working_hours=clean_hours(place.working_hours),
        details=clean_place_details(place.details, lists),
    )
    if cleaned.price_cents is not None and not 0 <= cleaned.price_cents <= 100_000_000:
        raise ValidationError("the quoted price must be between $0 and $1,000,000")
    if not cleaned.name:
        raise ValidationError("a facility needs a name")
    _reachable(cleaned.contact_preference, cleaned.fax, cleaned.email)
    return cleaned


def name_key(text: str) -> frozenset[str]:
    """The words of a doctor's name, in any order, without "Dr." or a credential."""
    return frozenset(
        word for word in words(text).split() if word not in _TITLES and word not in CREDENTIALS
    )


def split_name(written: str) -> tuple[str, str, str]:
    """First name, last name and credential from a name as a fax writes it, such as
    "Dr. Pat Exampleson" or "Sam Dummy, DO". "Last, First" is not guessed at."""
    credential = ""
    kept: list[str] = []
    for part in re.split(r"[\s,]+", written.strip()):
        bare = part.strip(".").casefold()
        if not bare or bare in _TITLES:
            continue
        if bare.replace(".", "") in CREDENTIALS:
            credential = credential or bare.replace(".", "").upper()
            continue
        kept.append(part.strip(","))
    if len(kept) < 2:
        return "", " ".join(kept), credential
    return " ".join(kept[:-1]), kept[-1], credential


MatchedBy = Literal["npi", "name"]


@dataclass(frozen=True, slots=True)
class PersonMatch:
    person: Person
    by: MatchedBy

    @property
    def doctor(self) -> Person:
        """The same entry, in Intake's word for it."""
        return self.person


def find_person(
    people: Sequence[Person], *, npi: str, name: str, phone: str, fax: str
) -> PersonMatch | None:
    """The directory entry for the doctor on a fax.

    The NPI comes first. Without one in the directory, the same name with the same fax or
    the same phone finds a doctor, but only one entered without an NPI: a doctor with
    another NPI is someone else. An active entry wins over an inactive one.
    """
    ordered = sorted(people, key=lambda person: not person.active)
    if npi:
        found = next((person for person in ordered if person.npi == npi), None)
        if found is not None:
            return PersonMatch(found, "npi")
    key = name_key(name)
    if not key:
        return None
    for person in ordered:
        if person.npi or name_key(person.name) != key:
            continue
        if (fax and person.fax == fax) or (phone and person.phone == phone):
            return PersonMatch(person, "name")
    return None


@dataclass(frozen=True, slots=True)
class PlaceMatch:
    place: Place
    by: MatchedBy

    @property
    def facility(self) -> Place:
        """The same entry, in Intake's word for it."""
        return self.place


def find_place(places: Sequence[Place], *, npi: str, name: str) -> PlaceMatch | None:
    """The NPI first, then the exact name (case and punctuation aside)."""
    ordered = sorted(places, key=lambda place: not place.active)
    if npi:
        found = next((place for place in ordered if place.npi == npi), None)
        if found is not None:
            return PlaceMatch(found, "npi")
    wanted = words(name)
    if not wanted:
        return None
    for place in ordered:
        if (not npi or not place.npi) and words(place.name) == wanted:
            return PlaceMatch(place, "name")
    return None


def person_duplicate(person: Person, others: Sequence[Person]) -> None:
    """Refuse a second entry for the same doctor: the same NPI, or without an NPI the same
    name and the same fax. The message names the entry already there."""
    for other in others:
        if other.id == person.id:
            continue
        if person.npi and other.npi == person.npi:
            raise ConflictError(
                f"{other.label} is already in your directory with NPI {person.npi}. "
                "Change that entry instead."
            )
        if (
            not person.npi
            and person.fax
            and other.fax == person.fax
            and name_key(other.name) == name_key(person.name)
        ):
            raise ConflictError(
                f"{other.label} is already in your directory with the same fax number. "
                "Change that entry instead."
            )


def place_duplicate(place: Place, others: Sequence[Place]) -> None:
    for other in others:
        if other.id == place.id:
            continue
        if place.npi and other.npi == place.npi:
            raise ConflictError(
                f"{other.label} is already in your directory with NPI {place.npi}. "
                "Change that entry instead."
            )
        if (
            not place.npi
            and place.fax
            and other.fax == place.fax
            and words(other.name) == words(place.name)
        ):
            raise ConflictError(
                f"{other.name} is already in your directory with the same fax number. "
                "Change that entry instead."
            )


def search_terms(query: str) -> tuple[str, str]:
    """What a search box holds: its words, and its digits when it looks like a number."""
    text = " ".join(query.split())[:100]
    digits = "".join(character for character in text if character.isdigit())
    numeric = bool(digits) and not any(character.isalpha() for character in text)
    return ("" if numeric else text.casefold()), (digits if numeric else "")


def person_matches(person: Person, query: str) -> bool:
    """Whether a person fits a search: by name, practice or city, or by NPI, phone or fax
    digits."""
    text, digits = search_terms(query)
    if digits:
        return any(digits in value for value in (person.npi, person.phone, person.fax))
    if not text:
        return True
    haystack = f"{person.name} {person.practice_name} {person.city}".casefold()
    return all(part in haystack for part in text.split())


def place_matches(place: Place, query: str) -> bool:
    text, digits = search_terms(query)
    if digits:
        return any(digits in value for value in (place.npi, place.phone, place.fax))
    if not text:
        return True
    haystack = f"{place.name} {place.city}".casefold()
    return all(part in haystack for part in text.split())


def written_phone(digits: str) -> str:
    """A 10-digit number as a person writes it."""
    if len(digits) != 10:
        return digits
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
