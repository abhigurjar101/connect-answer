"""What sits around a contact's record besides the person: the channels a message may use,
the alerts shown at the top of the record, the allergy and disease lists, the history of
changed fields, the settings, the identity lock and the birthday greeting.

Pure rules: no storage, no framework. The sealed values (an alert's words, an allergy, a
changed field's before and after) are sealed where they are stored.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.contacts.domain.people import (
    EARLIEST_BIRTH_YEAR,
    ChannelConsent,
    Person,
    parse_date,
    phone_digits,
)
from connect.platform.common.errors import ValidationError

# ---- the channels a message may use ------------------------------------------------------

MessageChannel = Literal["text", "email", "voice"]
MESSAGE_CHANNELS: tuple[MessageChannel, ...] = get_args(MessageChannel)
MessagePurpose = Literal["transactional", "care", "marketing"]
MESSAGE_PURPOSES: tuple[MessagePurpose, ...] = get_args(MessagePurpose)
_VERB: dict[str, str] = {"text": "text", "email": "email", "voice": "call"}
CHANNEL_LABEL: dict[str, str] = {"text": "Text", "email": "Email", "voice": "Phone call"}


def channel_blocked(person: Person, channel: str) -> bool:
    """The person asked not to be reached on this one channel."""
    return {
        "text": person.do_not_text,
        "email": person.do_not_email,
        "voice": person.do_not_call,
    }.get(channel, False)


def _same(channel: str, one: str, other: str) -> bool:
    if channel in ("text", "voice"):
        return bool(phone_digits(one)) and phone_digits(one) == phone_digits(other)
    return bool(one.strip()) and one.strip().lower() == other.strip().lower()


def channel_refusal(
    person: Person | None,
    consent: ChannelConsent,
    *,
    purpose: str,
    channel: str,
    address: str = "",
) -> str:
    """The one "allowed channels" rule every sender asks before a message goes: why this
    message may not go to this person on this channel, or "" when it may.

    Nothing goes to a person not on file, merged into another record, inactive, marked do
    not contact, or marked do not contact on this channel. A message the person asked for
    (`transactional`) needs nothing more. Anything else needs the person's consent to the
    channel, and goes only to the number or address the consent was given for, when one
    was recorded."""
    if channel not in MESSAGE_CHANNELS:
        return f"{channel} is not sent to a contact"
    if person is None:
        return "the contact is not on file"
    if person.merged_into is not None:
        return "the contact was merged into another record"
    if not person.active:
        return "the contact is inactive"
    if person.do_not_contact:
        return "the contact is marked do not contact"
    verb = _VERB[channel]
    if channel_blocked(person, channel):
        return f"the contact asked not to be reached by {CHANNEL_LABEL[channel].lower()}"
    if purpose == "transactional":
        return ""
    agreed, given_for = {
        "text": (consent.text, consent.phone),
        "email": (consent.email, consent.email_address),
        "voice": (consent.call, consent.phone),
    }[channel]
    if not agreed:
        return f"there is no consent on file to {verb} the contact"
    if address and given_for and not _same(channel, address, given_for):
        return f"there is no consent on file to {verb} the contact at this address"
    return ""


@dataclass(frozen=True, slots=True)
class ChannelAnswer:
    channel: MessageChannel
    allowed: bool
    reason: str
    """Why not, when not allowed."""
    address: str
    """Where a message on this channel goes: the number or address the consent was given
    for, else the one on the record. Empty when there is none."""


def channel_address(person: Person, consent: ChannelConsent, channel: str) -> str:
    if channel == "email":
        return consent.email_address or person.email
    return consent.phone or person.mobile or (person.phone if channel == "voice" else "")


def allowed_channels(
    person: Person | None, consent: ChannelConsent, purpose: str
) -> tuple[ChannelAnswer, ...]:
    """Each channel, whether a message of this purpose may use it, and where it goes."""
    answers: list[ChannelAnswer] = []
    for channel in MESSAGE_CHANNELS:
        address = channel_address(person, consent, channel) if person is not None else ""
        reason = channel_refusal(person, consent, purpose=purpose, channel=channel)
        if not reason and not address:
            reason = "there is no number or address on file for it"
        answers.append(ChannelAnswer(channel, not reason, reason, address))
    return tuple(answers)


# ---- alerts --------------------------------------------------------------------------------

AlertKind = Literal["vip", "insurance", "other"]
ALERT_KINDS: tuple[AlertKind, ...] = get_args(AlertKind)
ALERT_LABEL: dict[str, str] = {
    "vip": "VIP",
    "insurance": "Insurance note",
    "other": "Note",
    "allergy": "Allergy",
    "disease": "Condition",
}
MAX_ALERT = 300


@dataclass(frozen=True, slots=True)
class ContactAlert:
    """A short warning shown at the top of a contact's record: a VIP, a note about their
    insurance, or another note. An allergy or a condition is shown the same way from the
    clinical lists, to people allowed to see them."""

    id: UUID
    tenant_id: UUID
    contact_id: UUID
    kind: AlertKind
    text: str
    created_at: datetime
    updated_at: datetime
    active: bool = True
    created_by: UUID | None = None
    updated_by: UUID | None = None


def alert_kind(value: str) -> AlertKind:
    for kind in ALERT_KINDS:
        if value == kind:
            return kind
    raise ValidationError("choose VIP, insurance note or note")


def clean_alert(alert: ContactAlert) -> ContactAlert:
    text = " ".join(alert.text.split())
    if not text and alert.kind != "vip":
        raise ValidationError("write the alert")
    if len(text) > MAX_ALERT:
        raise ValidationError(f"keep the alert under {MAX_ALERT} characters")
    return replace(alert, kind=alert_kind(alert.kind), text=text)


# ---- clinical lists ------------------------------------------------------------------------

ClinicalKind = Literal["allergy", "disease"]
CLINICAL_KINDS: tuple[ClinicalKind, ...] = get_args(ClinicalKind)
Severity = Literal["", "mild", "moderate", "severe"]
SEVERITIES: tuple[Severity, ...] = get_args(Severity)


@dataclass(frozen=True, slots=True)
class ClinicalEntry:
    """One allergy or one disease (a condition) of a patient. Part of the medical record,
    behind the patient profile's permissions, and sealed where it is stored."""

    id: UUID
    tenant_id: UUID
    contact_id: UUID
    kind: ClinicalKind
    name: str
    created_at: datetime
    updated_at: datetime
    code: str = ""
    """A diagnosis code (ICD-10) for a disease, when known."""
    reaction: str = ""
    """For an allergy: what happens."""
    severity: Severity = ""
    onset: str = ""
    """ISO date, or empty."""
    note: str = ""
    alert: bool = False
    """Shown at the top of the record."""
    active: bool = True
    created_by: UUID | None = None
    updated_by: UUID | None = None


def clinical_kind(value: str) -> ClinicalKind:
    for kind in CLINICAL_KINDS:
        if value == kind:
            return kind
    raise ValidationError("choose allergy or disease")


def _severity(value: str) -> Severity:
    for severity in SEVERITIES:
        if value == severity:
            return severity
    raise ValidationError("choose mild, moderate or severe")


def clean_clinical(entry: ClinicalEntry, today: date) -> ClinicalEntry:
    name = " ".join(entry.name.split())
    if not name:
        raise ValidationError("name the allergy or disease")
    if len(name) > 120:
        raise ValidationError("keep the name under 120 characters")
    code = "".join(entry.code.split()).upper()
    if len(code) > 10:
        raise ValidationError("a diagnosis code is at most 10 characters")
    onset = ""
    if entry.onset.strip():
        onset = parse_date(entry.onset)
        if not onset:
            raise ValidationError("the onset is not a date")
        if date.fromisoformat(onset) > today:
            raise ValidationError("the onset cannot be in the future")
    return replace(
        entry,
        kind=clinical_kind(entry.kind),
        name=name,
        code=code,
        reaction=" ".join(entry.reaction.split())[:200],
        severity=_severity(entry.severity),
        onset=onset,
        note=" ".join(entry.note.split())[:500],
    )


# ---- settings ------------------------------------------------------------------------------

BirthdayChannel = Literal["text", "email", "text_then_email"]
BIRTHDAY_CHANNELS: tuple[BirthdayChannel, ...] = get_args(BirthdayChannel)


@dataclass(frozen=True, slots=True)
class ContactSettings:
    """A client's contact settings. Birthday greetings are off until someone turns them
    on; identity fields lock once a device is on file, unless switched off."""

    tenant_id: UUID
    birthday_greetings: bool = False
    birthday_channel: BirthdayChannel = "text_then_email"
    lock_identity: bool = True
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def birthday_channel(value: str) -> BirthdayChannel:
    for channel in BIRTHDAY_CHANNELS:
        if value == channel:
            return channel
    raise ValidationError("choose text, email, or text and then email")


# ---- the identity lock ---------------------------------------------------------------------

IDENTITY_FIELDS: tuple[str, ...] = ("first_name", "middle_name", "last_name", "suffix", "dob")
"""The fields that say who a person is. Once a device is registered to the person (a
serial number delivered on one of their orders) they are locked: a claim and the device's
records carry them."""


def identity_changes(before: Person, after: Person) -> tuple[str, ...]:
    return tuple(name for name in IDENTITY_FIELDS if getattr(before, name) != getattr(after, name))


# ---- the history of changes ----------------------------------------------------------------

ChangePart = Literal["contact", "consent", "profile", "clinical", "alert"]
CHANGE_PARTS: tuple[ChangePart, ...] = get_args(ChangePart)
MEDICAL_PARTS: frozenset[str] = frozenset({"profile", "clinical"})
"""Changes shown with their values only to people allowed to see the medical part."""

FIELD_LABEL: dict[str, str] = {
    "first_name": "First name",
    "middle_name": "Middle name",
    "last_name": "Last name",
    "title": "Title",
    "suffix": "Suffix",
    "dob": "Date of birth",
    "gender": "Gender",
    "marital_status": "Marital status",
    "language": "Language",
    "contact_methods": "Reach by",
    "phone": "Phone",
    "mobile": "Mobile",
    "work_phone": "Work phone",
    "email": "Email",
    "address": "Address 1",
    "address2": "Address 2",
    "city": "City",
    "state": "State",
    "zip": "ZIP code",
    "county": "County",
    "time_zone": "Time zone",
    "addresses": "Other addresses",
    "status": "Status",
    "branch_id": "Branch",
    "do_not_contact": "Do not contact",
    "do_not_text": "Do not text",
    "do_not_email": "Do not email",
    "do_not_call": "Do not call",
    "active": "Active",
    "text": "Consent to texts",
    "call": "Consent to calls",
    "call_written": "Written permission to call",
    "weight_lbs": "Weight",
    "height_ft": "Height (ft)",
    "height_in": "Height (in)",
    "death_date": "Date of death",
    "race": "Race",
    "ethnicity": "Ethnicity",
    "notes": "Notes",
    "member_id": "Member ID",
    "ssn_on_file": "SSN on file",
    "legacy_ref": "Legacy ID",
    "patient_group": "Patient group",
    "ordering_doctor_id": "Ordering doctor",
    "technician_id": "Technician",
    "compliance_maker": "Manufacturer",
    "compliance_type": "Compliance type",
    "compliance_setup_on": "Compliance setup date",
    "expected_due_date": "Expected due date",
    "scheduling_notes": "Availability notes",
    "name": "Name",
    "code": "Code",
    "reaction": "Reaction",
    "severity": "Severity",
    "onset": "Onset",
    "note": "Note",
    "alert": "Shown as an alert",
    "kind": "Kind",
    "text_alert": "Alert",
}

PERSON_FIELDS: tuple[str, ...] = (
    "first_name",
    "middle_name",
    "last_name",
    "title",
    "suffix",
    "dob",
    "gender",
    "marital_status",
    "language",
    "contact_methods",
    "phone",
    "mobile",
    "work_phone",
    "email",
    "address",
    "address2",
    "city",
    "state",
    "zip",
    "county",
    "time_zone",
    "addresses",
    "status",
    "branch_id",
    "do_not_contact",
    "do_not_text",
    "do_not_email",
    "do_not_call",
    "active",
)


@dataclass(frozen=True, slots=True)
class FieldChange:
    name: str
    before: str
    after: str

    @property
    def label(self) -> str:
        return FIELD_LABEL.get(self.name, self.name.replace("_", " ").capitalize())


@dataclass(frozen=True, slots=True)
class ChangeEntry:
    """Who changed which fields of one part of a contact's record, and when. The values are
    sealed where they are stored; the field names are not."""

    id: UUID
    tenant_id: UUID
    contact_id: UUID
    part: ChangePart
    at: datetime
    by: UUID | None
    changes: tuple[FieldChange, ...]
    what: str = ""
    """What was changed when it is one of several (an allergy's name), else empty."""


def shown(value: object) -> str:
    """A field's value as the history shows it."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple)):
        parts = [shown(item) for item in cast_seq(value)]
        return ", ".join(part for part in parts if part)
    if isinstance(value, Mapping):
        mapping = cast_map(value)
        return " ".join(str(v) for v in mapping.values() if v not in (None, "", True, False))
    return str(value)


def cast_seq(value: object) -> Sequence[object]:
    return value if isinstance(value, (list, tuple)) else ()  # pyright: ignore[reportUnknownVariableType]


def cast_map(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}  # pyright: ignore[reportUnknownVariableType]


def field_changes(
    before: Mapping[str, object], after: Mapping[str, object], names: Sequence[str]
) -> tuple[FieldChange, ...]:
    """The fields whose shown value differs, in the order named."""
    found: list[FieldChange] = []
    for name in names:
        one, other = shown(before.get(name)), shown(after.get(name))
        if one != other:
            found.append(FieldChange(name, one, other))
    return tuple(found)


# ---- birthdays -----------------------------------------------------------------------------


def birthday_dates(today: date) -> tuple[str, ...]:
    """Every date of birth whose birthday is today, from 1911 on. A person born on 29
    February is greeted on 28 February in a year that has no 29th."""
    dates: list[str] = []
    leap_day_today = today.month == 2 and today.day == 29
    no_leap_day = today.month == 2 and today.day == 28 and not _leap(today.year)
    for year in range(EARLIEST_BIRTH_YEAR, today.year + 1):
        if leap_day_today and not _leap(year):
            continue
        dates.append(date(year, today.month, today.day).isoformat())
        if no_leap_day and _leap(year):
            dates.append(date(year, 2, 29).isoformat())
    return tuple(dates)


def _leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def greeting_channel(
    person: Person, consent: ChannelConsent, setting: BirthdayChannel
) -> MessageChannel | None:
    """The channel a birthday greeting goes by, or None when the person may not get one:
    only with consent to that channel, never to a person marked do not contact."""
    orders: dict[str, tuple[MessageChannel, ...]] = {
        "text": ("text",),
        "email": ("email",),
        "text_then_email": ("text", "email"),
    }
    order = orders[setting]
    for channel in order:
        address = channel_address(person, consent, channel)
        if address and not channel_refusal(
            person, consent, purpose="marketing", channel=channel, address=address
        ):
            return channel
    return None


# ---- equipment and the face sheet ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EquipmentLine:
    """One thing a person has from a completed order: what it is, its serial number when
    it is serialized, and the order it came on."""

    order_id: UUID
    order_number: str
    code: str
    quantity: int
    delivered_on: str
    """ISO date the order was completed, or empty."""
    item_name: str = ""
    serial: str = ""
    serial_status: str = ""
    """Where the unit is now as inventory keeps it: `delivered` while the person has it."""
    purpose: str = "delivery"

    @property
    def with_person(self) -> bool:
        return not self.serial or self.serial_status in ("", "delivered", "consumed")


@dataclass(frozen=True, slots=True)
class PolicyLine:
    level: str
    payer: str
    member_id: str
    group_number: str = ""
    starts: str = ""
    ends: str = ""


@dataclass(frozen=True, slots=True)
class FaceSheet:
    """What the printed patient summary shows. The medical lists are given only to a
    person allowed to see them."""

    organization: str
    printed_at: datetime
    person: Person
    branch: str = ""
    links: tuple[tuple[str, str, str], ...] = ()
    """Kind, name and phone of each linked person."""
    policies: tuple[PolicyLine, ...] = ()
    alerts: tuple[tuple[str, str], ...] = ()
    allergies: tuple[ClinicalEntry, ...] = ()
    diseases: tuple[ClinicalEntry, ...] = ()
    equipment: tuple[EquipmentLine, ...] = ()
    medical_shown: bool = False
    extra: Mapping[str, str] = field(default_factory=dict[str, str])
