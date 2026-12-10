"""The people a client serves: who they are, how to reach them, what they agreed to, how a
second record of the same person is noticed, and how two records become one.

Moved from Intake in wave 1, step 5. A contact holds no medical fields; a patient's medical
part is the `PatientProfile`, kept apart and reached through its own service. The rules on
names, phone numbers and the date of birth are Intake's, unchanged.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from connect.modules.reference.domain.lists import ListDef, allows
from connect.platform.common.errors import ConflictError, ValidationError

EARLIEST_BIRTH_YEAR = 1911
"""A date of birth before this year is a typing mistake."""

ContactSource = Literal["person", "intake", "legacy"]
"""Who added the contact: a person, or the Intake employee from a fax."""

_NOT_WORD = re.compile(r"[^a-z0-9 ]")
_NOT_ALNUM = re.compile(r"[^A-Z0-9]")
_SPACES = re.compile(r"\s+")
_ISO_DATE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_US_DATE = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})$")


@dataclass(frozen=True, slots=True)
class Address:
    kind: str = ""
    line1: str = ""
    line2: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    county: str = ""
    notes: str = ""
    active: bool = True
    time_zone: str = ""
    """A code of the `time_zone` list."""

    @property
    def started(self) -> bool:
        return any((self.line1, self.line2, self.city, self.state, self.zip))


@dataclass(frozen=True, slots=True)
class Person:
    """A contact. Names, the birth date and how to reach the person are sealed where they
    are stored."""

    id: UUID
    tenant_id: UUID
    first_name: str
    last_name: str
    created_at: datetime
    updated_at: datetime
    dob: str = ""
    """ISO date, or empty when not known."""
    middle_name: str = ""
    title: str = ""
    suffix: str = ""
    gender: str = ""
    marital_status: str = ""
    language: str = ""
    contact_methods: tuple[str, ...] = ()
    """How the person prefers to be reached, codes of the `contact_method` list."""
    phone: str = ""
    mobile: str = ""
    work_phone: str = ""
    email: str = ""
    address: str = ""
    address2: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    county: str = ""
    time_zone: str = ""
    addresses: tuple[Address, ...] = ()
    """Addresses besides the main one above: billing, delivery and so on."""
    status: str = "A"
    """A code of the client's status list, as Intake's patient screen sets it."""
    do_not_contact: bool = False
    do_not_text: bool = False
    do_not_email: bool = False
    do_not_call: bool = False
    """Do not contact on one channel only; `do_not_contact` is every channel."""
    branch_id: UUID | None = None
    """The client's branch that serves the person, kept by `tenants` (no foreign key)."""
    active: bool = True
    source: ContactSource = "person"
    legacy_id: str | None = None
    """The person's id in the existing product, for loading its records later. Never
    shown in a browser."""
    merged_into: UUID | None = None
    """Set when this record was merged into another. It is then inactive, and reading it
    gives the other."""
    created_by: UUID | None = None
    updated_by: UUID | None = None

    @property
    def label(self) -> str:
        return " ".join(part for part in (self.first_name, self.last_name) if part)

    @property
    def phones(self) -> frozenset[str]:
        return frozenset(number for number in (self.phone, self.mobile, self.work_phone) if number)


@dataclass(frozen=True, slots=True)
class ChannelConsent:
    """What a person agreed to, per channel, and the number and address they gave for it.
    No consent, no message."""

    text: bool = False
    call: bool = False
    email: bool = False
    phone: str = ""
    """The mobile number the text consent was given for."""
    email_address: str = ""
    call_written: bool = False
    """The consent to calls was given in writing: the written permission Medicare's
    supplier call rule asks for (42 U.S.C. 1395m(a)(17))."""
    call_written_source: str = ""
    """How it was given in writing: a key of `CALL_WRITTEN_SOURCES`."""
    call_wording_version: str = ""
    """The version of the consent wording the patient signed or agreed to."""
    call_recorded_by: UUID | None = None
    call_recorded_at: datetime | None = None

    @property
    def written_call_permission(self) -> bool:
        return self.call and self.call_written


CALL_WRITTEN_SOURCES: dict[str, str] = {
    "signed_form": "Signed form",
    "patient_link": "Patient link",
    "paper": "Paper",
}
"""How a patient gives call consent in writing."""
MAX_WORDING_VERSION = 40


def call_consent(
    before: ChannelConsent,
    *,
    call: bool,
    written: bool,
    source: str,
    wording_version: str,
    by: UUID,
    at: datetime,
) -> ChannelConsent:
    """A person records the patient's consent to calls, and whether it is in writing. In
    writing needs the consent itself, how it was given and the wording version."""
    version = " ".join(wording_version.split())
    if not call:
        return replace(
            before,
            call=False,
            call_written=False,
            call_written_source="",
            call_wording_version="",
            call_recorded_by=by,
            call_recorded_at=at,
        )
    if written:
        if source not in CALL_WRITTEN_SOURCES:
            raise ValidationError("say how the written permission was given")
        if not version:
            raise ValidationError("give the version of the consent wording")
        if len(version) > MAX_WORDING_VERSION:
            raise ValidationError(
                f"the wording version is at most {MAX_WORDING_VERSION} characters"
            )
    return replace(
        before,
        call=True,
        call_written=written,
        call_written_source=source if written else "",
        call_wording_version=version if written else "",
        call_recorded_by=by,
        call_recorded_at=at,
    )


@dataclass(frozen=True, slots=True)
class PatientExtras:
    """The patient details the old patient screens keep beside the medical part: the Social
    Security number, the patient's id in an earlier system, the group, the ordering doctor
    and technician, the compliance set-up, the expected due date, the scheduling notes and
    the registration screening answers. Sealed with the profile."""

    ssn: str = ""
    legacy_ref: str = ""
    """The patient's id in an earlier system, as a person typed it. Not the data loader's
    own id, which is never shown."""
    patient_group: str = ""
    """A code of the `patient_group` list."""
    ordering_doctor_id: UUID | None = None
    """A doctor of the directory (no foreign key)."""
    technician_id: UUID | None = None
    """A user of the organization (no foreign key)."""
    compliance_maker: str = ""
    """A maker's system name, as the compliance module names it."""
    compliance_type: str = ""
    """A code of the `compliance_type` list."""
    compliance_setup_on: str = ""
    expected_due_date: str = ""
    scheduling_notes: str = ""
    screening: Mapping[str, str] = field(default_factory=dict[str, str])
    """The registration screening answers, by question key."""


MAX_SCREENING_ANSWERS = 60


def ssn_digits(value: str) -> str:
    """A Social Security number as 9 digits; empty when none was given."""
    digits = re.sub(r"\D", "", value)
    if not digits:
        return ""
    if len(digits) != 9 or digits.startswith(("000", "666", "9")) or digits[3:5] == "00":
        raise ValidationError("the SSN needs 9 digits, as 123-45-6789")
    if digits[5:] == "0000":
        raise ValidationError("the SSN needs 9 digits, as 123-45-6789")
    return digits


def clean_extras(
    extras: PatientExtras, lists: Sequence[ListDef], *, dob: str, today: date
) -> PatientExtras:
    """The old screens' patient details, checked."""
    setup = _date(extras.compliance_setup_on, "the compliance setup date")
    if setup and date.fromisoformat(setup) > today:
        raise ValidationError("the compliance setup date cannot be in the future")
    due = _date(extras.expected_due_date, "the expected due date")
    if due and dob and due < dob:
        raise ValidationError("the expected due date cannot be before the date of birth")
    if len(extras.screening) > MAX_SCREENING_ANSWERS:
        raise ValidationError(f"at most {MAX_SCREENING_ANSWERS} screening answers")
    screening = {
        _text(str(key), 60): _text(str(value), 500)
        for key, value in extras.screening.items()
        if str(key).strip()
    }
    return replace(
        extras,
        ssn=ssn_digits(extras.ssn),
        legacy_ref=_text(extras.legacy_ref, 40),
        patient_group=_choice(lists, "patient_group", extras.patient_group, "the patient group"),
        compliance_maker=_text(extras.compliance_maker, 40),
        compliance_type=_choice(
            lists, "compliance_type", extras.compliance_type, "the compliance type"
        ),
        compliance_setup_on=setup,
        expected_due_date=due,
        scheduling_notes=_text(extras.scheduling_notes, 1000),
        screening={key: value for key, value in screening.items() if value},
    )


@dataclass(frozen=True, slots=True)
class PatientProfile:
    """The medical part of a contact who is a patient. Sealed where it is stored, and only
    reached through `PatientProfileService`."""

    contact_id: UUID
    tenant_id: UUID
    weight_lbs: float | None = None
    height_ft: int | None = None
    height_in: int | None = None
    death_date: str = ""
    race: str = ""
    ethnicity: str = ""
    notes: str = ""
    member_id: str = ""
    """The member id read from a fax or the primary policy's, so a patient can be found by
    it. The policies themselves are kept by `coverage` since wave 1, step 6."""
    held: Mapping[str, object] = field(default_factory=dict[str, object])
    """Parts of the patient record another module still keeps here until it moves: Intake's
    self pay rows (its policies moved to `coverage` in step 6), its inline contacts and its
    own patient code. Kept sealed and given back as they were."""
    extra: PatientExtras = field(default_factory=PatientExtras)
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class Link:
    """One contact linked to another: the linked contact is the first one's responsible
    party, emergency contact, guardian or other."""

    id: UUID
    tenant_id: UUID
    contact_id: UUID
    linked_contact_id: UUID
    kind: str
    created_at: datetime
    notes: str = ""
    relationship: str = ""
    """How the linked contact is related to the first: a code of `contact_relationship`."""
    created_by: UUID | None = None
    source: str = "person"
    """`person`, or `legacy` for a link the data loader made."""
    legacy_id: str | None = None


@dataclass(frozen=True, slots=True)
class Merge:
    """One merge: `merged_id` became part of `kept_id`. The merged record as it was is kept
    sealed with it."""

    id: UUID
    tenant_id: UUID
    kept_id: UUID
    merged_id: UUID
    merged_by: UUID
    merged_at: datetime


# ---- spelling ---------------------------------------------------------------------------


def words(text: str) -> str:
    """Lower case, punctuation removed, single spaces: one spelling of a name."""
    return _SPACES.sub(" ", _NOT_WORD.sub(" ", text.casefold())).strip()


def identifier_key(text: str) -> str:
    """An identifier such as a member id, letters and digits only, upper case."""
    return _NOT_ALNUM.sub("", text.upper())


def phone_digits(value: str) -> str:
    """A US phone number as 10 digits, a leading 1 dropped. Empty if it is not one."""
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 else ""


def parse_date(value: str) -> str:
    """A date written as 2026-11-26 or 11/26/2026, as an ISO date. Empty if it is not one."""
    text = value.strip()
    found = _ISO_DATE.match(text)
    parts = (int(found[1]), int(found[2]), int(found[3])) if found else None
    if parts is None and (found := _US_DATE.match(text)):
        parts = (int(found[3]), int(found[1]), int(found[2]))
    if parts is None:
        return ""
    try:
        return date(*parts).isoformat()
    except ValueError:
        return ""


# ---- cleaning ---------------------------------------------------------------------------


def _text(value: str, limit: int) -> str:
    return " ".join(value.split())[:limit]


def clean_phone(value: str, what: str) -> str:
    if not value.strip():
        return ""
    found = phone_digits(value)
    if not found:
        raise ValidationError(f"{what} needs a 10-digit number")
    return found


def clean_email(value: str) -> str:
    text = value.strip()
    if text and ("@" not in text or " " in text or len(text) > 125):
        raise ValidationError("enter a valid email address")
    return text


def _date(value: str, what: str) -> str:
    if not value.strip():
        return ""
    found = parse_date(value)
    if not found:
        raise ValidationError(f"{what} is not a date")
    return found


def _choice(lists: Sequence[ListDef], key: str, code: str, what: str) -> str:
    code = code.strip()
    if not allows(lists, key, code):
        raise ValidationError(f"choose {what} from the list")
    return code


def check_birth(dob: str, today: date) -> None:
    """A date of birth is never in the future nor before 1911."""
    if not dob:
        return
    born = date.fromisoformat(dob)
    if born > today or born.year < EARLIEST_BIRTH_YEAR:
        raise ValidationError(
            f"the date of birth cannot be in the future or before {EARLIEST_BIRTH_YEAR}"
        )


def clean_address(address: Address, lists: Sequence[ListDef], what: str) -> Address:
    """An address is all or nothing: once any part is given, type, line 1, city, state and
    ZIP are all needed."""
    cleaned = Address(
        kind=_choice(lists, "address_type", address.kind, "the address type"),
        line1=_text(address.line1, 120),
        line2=_text(address.line2, 120),
        city=_text(address.city, 45),
        state=_choice(lists, "us_state", address.state.upper(), "the state"),
        zip=_text(address.zip, 10),
        county=_text(address.county, 55),
        notes=_text(address.notes, 500),
        active=address.active,
        time_zone=_choice(lists, "time_zone", address.time_zone, "the address's time zone"),
    )
    if not cleaned.started:
        return Address()
    digits = "".join(character for character in cleaned.zip if character.isdigit())
    if not (cleaned.line1 and cleaned.city and cleaned.state and len(digits) in (5, 9)):
        raise ValidationError(f"{what} needs line 1, city, state and a 5 or 9 digit ZIP code")
    return cleaned


def clean_person(person: Person, lists: Sequence[ListDef], today: date) -> Person:
    """A contact as a person entered it, checked: a first and a last name, a date of birth
    that is neither in the future nor before 1911, phones as 10 digits, values from the
    lists, and an address that is whole or empty."""
    main = clean_address(
        Address(
            kind="P",
            line1=person.address,
            line2=person.address2,
            city=person.city,
            state=person.state,
            zip=person.zip,
            county=person.county,
        ),
        lists,
        "the address",
    )
    cleaned = replace(
        person,
        first_name=_text(person.first_name, 45),
        middle_name=_text(person.middle_name, 45),
        last_name=_text(person.last_name, 45),
        title=_choice(lists, "title", person.title, "the title"),
        suffix=_choice(lists, "suffix", person.suffix, "the suffix"),
        dob=_date(person.dob, "the date of birth"),
        gender=_choice(lists, "gender", person.gender, "the gender"),
        marital_status=_choice(
            lists, "marital_status", person.marital_status, "the marital status"
        ),
        language=_choice(lists, "language", person.language, "the language"),
        contact_methods=tuple(
            _choice(lists, "contact_method", method, "the contact method")
            for method in dict.fromkeys(person.contact_methods)
        ),
        phone=clean_phone(person.phone, "the home phone"),
        mobile=clean_phone(person.mobile, "the mobile"),
        work_phone=clean_phone(person.work_phone, "the work phone"),
        email=clean_email(person.email),
        address=main.line1,
        address2=main.line2,
        city=main.city,
        state=main.state,
        zip=main.zip,
        county=main.county,
        time_zone=_choice(lists, "time_zone", person.time_zone, "the time zone"),
        addresses=tuple(
            address
            for row in person.addresses
            if (address := clean_address(row, lists, "each address")).started
        ),
    )
    if not cleaned.first_name or not cleaned.last_name:
        raise ValidationError("a contact needs a first and a last name")
    check_birth(cleaned.dob, today)
    methods = {method.upper() for method in cleaned.contact_methods}
    if "TEXT" in methods and not cleaned.mobile:
        raise ValidationError("a mobile number is needed to reach the person by text")
    if methods & {"CALL", "PHONE"} and not cleaned.phones:
        raise ValidationError("a phone number is needed to reach the person by call")
    if "EMAIL" in methods and not cleaned.email:
        raise ValidationError("an email address is needed to reach the person by email")
    return cleaned


def _number(value: float | None, what: str, low: float, high: float) -> float | None:
    if value is None:
        return None
    if not low <= value <= high:
        raise ValidationError(f"{what} must be between {low:g} and {high:g}")
    return value


def clean_profile(
    profile: PatientProfile, lists: Sequence[ListDef], *, dob: str, today: date
) -> PatientProfile:
    """The medical part as a person entered it, with Intake's limits."""
    height_ft = _number(profile.height_ft, "the height in feet", 0, 8)
    height_in = _number(profile.height_in, "the height in inches", 0, 11)
    death_date = _date(profile.death_date, "the date of death")
    if death_date:
        died = date.fromisoformat(death_date)
        if (dob and died < date.fromisoformat(dob)) or died > today:
            raise ValidationError(
                "the date of death cannot be before the date of birth or in the future"
            )
    return replace(
        profile,
        weight_lbs=_number(profile.weight_lbs, "the weight", 1, 1500),
        height_ft=None if height_ft is None else int(height_ft),
        height_in=None if height_in is None else int(height_in),
        death_date=death_date,
        race=_choice(lists, "race", profile.race, "the race"),
        ethnicity=_text(profile.ethnicity, 80),
        notes=_text(profile.notes, 250),
        extra=clean_extras(profile.extra, lists, dob=dob, today=today),
    )


# ---- a second record of the same person -------------------------------------------------


def is_duplicate(person: Person, other: Person) -> bool:
    """The same last name and date of birth, and the same first name or a phone number in
    common."""
    if other.id == person.id or other.merged_into is not None:
        return False
    if not person.dob or person.dob != other.dob:
        return False
    if words(person.last_name) != words(other.last_name):
        return False
    return words(person.first_name) == words(other.first_name) or bool(person.phones & other.phones)


def duplicates(person: Person, others: Sequence[Person]) -> tuple[Person, ...]:
    return tuple(other for other in others if is_duplicate(person, other))


# ---- search -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Search:
    """What a search asks for. Names are compared whole, as their sealed fingerprints are:
    each word must be the person's first or last name."""

    names: tuple[str, ...] = ()
    dob: str = ""

    @property
    def empty(self) -> bool:
        return not self.names and not self.dob


def search_terms(query: str) -> Search:
    """A date in the search is a date of birth; every other word is a name."""
    names: list[str] = []
    dob = ""
    for part in query.split():
        found = parse_date(part)
        if found:
            dob = found
        elif cleaned := words(part):
            names.extend(cleaned.split())
    return Search(tuple(dict.fromkeys(names)), dob)


def person_matches(person: Person, search: Search) -> bool:
    """Whether a person fits a search, compared as the stored fingerprints are."""
    if search.dob and person.dob != search.dob:
        return False
    own = {words(person.first_name), words(person.last_name)}
    return all(name in own for name in search.names)


# ---- links and merges -------------------------------------------------------------------


def clean_link(link: Link, lists: Sequence[ListDef]) -> Link:
    if link.contact_id == link.linked_contact_id:
        raise ValidationError("a contact cannot be linked to itself")
    kind = link.kind.strip()
    if not kind or not allows(lists, "contact_link_kind", kind):
        raise ValidationError("choose the kind of link from the list")
    relationship = _choice(lists, "contact_relationship", link.relationship, "the relationship")
    return replace(link, kind=kind, notes=_text(link.notes, 500), relationship=relationship)


def check_merge(kept: Person, merged: Person) -> None:
    """Two different records, neither merged already."""
    if kept.id == merged.id:
        raise ValidationError("a contact cannot be merged into itself")
    if merged.merged_into is not None:
        raise ConflictError("that contact was already merged into another")
    if kept.merged_into is not None:
        raise ConflictError("the contact to keep was itself merged into another")


def merged_person(merged: Person, kept_id: UUID, *, by: UUID, at: datetime) -> Person:
    """The merged record after the merge: inactive and pointing at the one kept."""
    return replace(merged, merged_into=kept_id, active=False, updated_at=at, updated_by=by)
