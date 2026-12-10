"""The referral portal: hospital staff and nurse navigators send a referral online.

A referral source is a person at a hospital or other facility (a directory facility of
the client), not one of the client's own people: no `app_user`, no membership, no role and
no permission. The client's staff invite them by email, one facility each, and can switch
them off. They sign in the way patients sign in to the patient portal, with a one-time
code, here only by email, with the same limits and lockout; the account and the session
live in the client's own database.

Signed in, a referral source finds one of the client's locations (the branches the client
lists, by ZIP code, city or service), registers a patient (name, date of birth, contact,
insurance, what is needed) and uploads the documents (the order, notes, the face sheet).
The registration is kept sealed and, on Intake's next pass, goes into Intake as one
referral packet: a first page with what was typed, then every uploaded page. From there it
is a referral like one that came by fax or email, except that the patient is never matched
or created by code: a person confirms the patient (Intake's duplicate check shows who is
already on file). The referral source sees what they sent and where it stands.

The portal is off for every client until a person with Intake's settings switches it on.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.branch_choice import BranchOffice, miles_between, zip5
from connect.modules.intake.domain.zip_places import ZIP3_CENTROIDS
from connect.platform.common.errors import ValidationError

# ---- sign-in (the same limits as the patient portal) ----------------------------------

Outcome = Literal["sent", "no_match", "wrong_code", "captcha_failed", "signed_in"]
FAILURES: tuple[Outcome, ...] = ("no_match", "wrong_code")

CODE_DIGITS = 6
CODE_LIFE = timedelta(minutes=10)
RESEND_AFTER = timedelta(seconds=60)
MAX_CODE_TRIES = 5
MAX_SENDS_PER_HOUR = 5
LOCK_WINDOW = timedelta(minutes=30)
MAX_FAILURES_IN_WINDOW = 5
LOCK_TIME = timedelta(minutes=30)
MAX_FAILURES_IN_DAY = 15
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
CALLER_SENDS_PER_HOUR = 20
CALLER_FAILURES_PER_HOUR = 30
SESSION_IDLE = timedelta(minutes=30)
SESSION_LONGEST = timedelta(hours=12)

SENT = (
    "If this email may send referrals to us, we sent a code to it. It works for 10 minutes."
    " Didn't get one? Check the address, or call the office."
)
LOCKED = "Too many tries. Please wait 30 minutes and try again, or call the office."
LOCKED_DAY = "Too many tries today. Please try again tomorrow, or call the office."
SLOW_DOWN = "Too many codes were asked for. Please wait and try again later."
WRONG_CODE = "That code is not right. Check it and try again."
CODE_DONE = "This code no longer works. Ask for a new one."
CAPTCHA = "Please confirm you are not a robot."
SESSION_ENDED = "Your session ended. Please sign in again."
PORTAL_OFF = "Online referrals are not open. Please send the referral by fax or call the office."

REFERRAL_MARK = "source:referral_portal"
"""Mark on an Intake case opened from a referral portal registration."""
CONFIRM_PATIENT = "patient:confirm"
"""Mark on an Intake case whose patient a person confirms: code never links or creates it,
not even on an exact match."""
CONFIRM_PATIENT_TEXT = (
    "Sent through the referral portal: confirm the patient. Choose the patient on file, or"
    " create a new patient if none of them is this person."
)
SUBMISSION_MARK = "referral:"
"""`referral:<submission id>`: the registration the case came from."""

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")


def clean_email(value: str) -> str:
    """The email as compared and kept: trimmed, lower case."""
    text = value.strip().lower()
    if not _EMAIL.match(text) or len(text) > 254:
        raise ValidationError("enter an email address")
    return text


def masked(email: str) -> str:
    name, _, domain = email.partition("@")
    return f"{name[:1]}***@{domain}"


def new_code() -> str:
    return f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"


def code_hash(challenge_id: UUID, code: str) -> bytes:
    return hashlib.sha256(f"referral:{challenge_id}:{code.strip()}".encode()).digest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8", "replace")).digest()


@dataclass(frozen=True, slots=True)
class Counts:
    """Recent sign-in events of one email, and of one caller address."""

    sends_hour: int = 0
    failures_window: int = 0
    failures_day: int = 0
    last_failure: datetime | None = None
    caller_sends_hour: int = 0
    caller_failures_hour: int = 0


def lock_reason(counts: Counts, now: datetime) -> str:
    """Why this email may not try now, or ""."""
    if counts.failures_day >= MAX_FAILURES_IN_DAY:
        return LOCKED_DAY
    if (
        counts.failures_window >= MAX_FAILURES_IN_WINDOW
        and counts.last_failure is not None
        and now - counts.last_failure < LOCK_TIME
    ):
        return LOCKED
    if counts.caller_failures_hour >= CALLER_FAILURES_PER_HOUR:
        return LOCKED
    return ""


def send_refusal(counts: Counts, now: datetime) -> str:
    """Why no code may be sent now, or ""."""
    locked = lock_reason(counts, now)
    if locked:
        return locked
    if counts.sends_hour >= MAX_SENDS_PER_HOUR or counts.caller_sends_hour >= CALLER_SENDS_PER_HOUR:
        return SLOW_DOWN
    return ""


@dataclass(frozen=True, slots=True)
class Challenge:
    """One code sent. `user_id` is None when the email is not a referral source who may sign
    in: no code is then sent, and every try is wrong."""

    id: UUID
    tenant_id: UUID
    address_lookup: bytes
    code_hash: bytes
    created_at: datetime
    expires_at: datetime
    sent_at: datetime
    user_id: UUID | None = None
    send_count: int = 1
    tries: int = 0
    used_at: datetime | None = None

    def usable(self, now: datetime) -> bool:
        return self.used_at is None and now < self.expires_at and self.tries < MAX_CODE_TRIES


@dataclass(frozen=True, slots=True)
class Session:
    id: UUID
    tenant_id: UUID
    user_id: UUID
    token_hash: bytes
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    ended_at: datetime | None = None

    def alive(self, now: datetime) -> bool:
        return (
            self.ended_at is None
            and now < self.expires_at
            and now - self.last_seen_at < SESSION_IDLE
        )


# ---- referral sources --------------------------------------------------------------------

UserStatus = Literal["invited", "active", "disabled"]
USER_STATUS_LABEL: dict[UserStatus, str] = {
    "invited": "Invited",
    "active": "Signed in",
    "disabled": "Switched off",
}


@dataclass(frozen=True, slots=True)
class ReferralUser:
    """A person at a facility who may send referrals. Not one of the client's people."""

    id: UUID
    tenant_id: UUID
    place_id: UUID
    """The facility in the client's directory."""
    first_name: str
    last_name: str
    email: str
    created_at: datetime
    status: UserStatus = "invited"
    phone: str = ""
    title: str = ""
    """Their role at the facility, such as "Nurse navigator"."""
    created_by: UUID | None = None
    invited_at: datetime | None = None
    invite_sent: bool = False
    last_sign_in_at: datetime | None = None
    disabled_at: datetime | None = None
    disabled_by: UUID | None = None

    @property
    def name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def may_sign_in(self) -> bool:
        return self.status != "disabled"


def _text(value: str, limit: int) -> str:
    return " ".join(value.split())[:limit]


def _phone(value: str, what: str) -> str:
    digits = "".join(c for c in value if c.isdigit())
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if digits and len(digits) != 10:
        raise ValidationError(f"enter a 10-digit phone number for {what}")
    return digits


def clean_user(user: ReferralUser) -> ReferralUser:
    first, last = _text(user.first_name, 60), _text(user.last_name, 60)
    if not first or not last:
        raise ValidationError("a referral source needs a first and a last name")
    return ReferralUser(
        id=user.id,
        tenant_id=user.tenant_id,
        place_id=user.place_id,
        first_name=first,
        last_name=last,
        email=clean_email(user.email),
        created_at=user.created_at,
        status=user.status,
        phone=_phone(user.phone, "the referral source"),
        title=_text(user.title, 80),
        created_by=user.created_by,
        invited_at=user.invited_at,
        invite_sent=user.invite_sent,
        last_sign_in_at=user.last_sign_in_at,
        disabled_at=user.disabled_at,
        disabled_by=user.disabled_by,
    )


# ---- the portal's settings and locations --------------------------------------------------


@dataclass(frozen=True, slots=True)
class PortalSettings:
    tenant_id: UUID
    enabled: bool = False
    """Off until a person switches it on."""
    welcome: str = ""
    """A few words the referral source sees above the form."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class ListedLocation:
    """How a branch shows on the portal. No row: not listed."""

    tenant_id: UUID
    branch_id: UUID
    listed: bool
    services: tuple[str, ...] = ()
    note: str = ""
    """Opening hours, a phone to call, anything a referral source should know."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


MAX_SERVICES = 30


def clean_services(values: Iterable[str]) -> tuple[str, ...]:
    """Each service once, trimmed, in the order given."""
    found: list[str] = []
    for value in values:
        text = _text(value, 60)
        if text and text.casefold() not in {item.casefold() for item in found}:
            found.append(text)
    if len(found) > MAX_SERVICES:
        raise ValidationError(f"list at most {MAX_SERVICES} services for a location")
    return tuple(found)


def clean_location(location: ListedLocation) -> ListedLocation:
    return ListedLocation(
        tenant_id=location.tenant_id,
        branch_id=location.branch_id,
        listed=location.listed,
        services=clean_services(location.services),
        note=location.note.strip()[:500],
        updated_at=location.updated_at,
        updated_by=location.updated_by,
    )


@dataclass(frozen=True, slots=True)
class FoundLocation:
    branch: BranchOffice
    services: tuple[str, ...]
    note: str
    miles: float | None = None


def find_locations(
    branches: Sequence[BranchOffice],
    listed: Mapping[UUID, ListedLocation],
    *,
    zip_code: str = "",
    city: str = "",
    service: str = "",
    centroids: Mapping[str, tuple[float, float]] = ZIP3_CENTROIDS,
) -> list[FoundLocation]:
    """The client's listed, active locations that fit the search, nearest first when a ZIP
    code is given (by the middle of the ZIP areas), else by name. A city or a service is
    matched as words in it, ignoring case."""
    wanted_zip = zip5(zip_code)
    home = centroids.get(wanted_zip[:3]) if wanted_zip else None
    city_text = " ".join(city.split()).casefold()
    service_text = " ".join(service.split()).casefold()
    found: list[FoundLocation] = []
    for branch in branches:
        shown = listed.get(branch.id)
        if not branch.active or shown is None or not shown.listed:
            continue
        if city_text and city_text not in branch.city.casefold():
            continue
        if service_text and not any(service_text in item.casefold() for item in shown.services):
            continue
        miles: float | None = None
        place = centroids.get(zip5(branch.zip)[:3]) if zip5(branch.zip) else None
        if home is not None and place is not None:
            miles = round(miles_between(home, place), 1)
        found.append(FoundLocation(branch, shown.services, shown.note, miles))
    if wanted_zip:

        def nearness(item: FoundLocation) -> tuple[int, float, str]:
            same = zip5(item.branch.zip) == wanted_zip
            return (
                0 if same else 1 if item.miles is not None else 2,
                item.miles if item.miles is not None else 0.0,
                item.branch.name.casefold(),
            )

        return sorted(found, key=nearness)
    return sorted(found, key=lambda item: item.branch.name.casefold())


# ---- a registration ------------------------------------------------------------------------

FileKind = Literal["order", "notes", "face_sheet", "insurance_card", "other"]
FILE_KIND_LABEL: dict[FileKind, str] = {
    "order": "Order or prescription",
    "notes": "Clinical notes",
    "face_sheet": "Face sheet",
    "insurance_card": "Insurance card",
    "other": "Other",
}
MAX_FILES = 10
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TOTAL_BYTES = 25 * 1024 * 1024
"""All the files of one registration together: it comes in one request."""
MAX_PER_DAY = 30
"""Registrations one referral source may send in a day."""
FILE_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "image/tiff"})


def sniffed_type(data: bytes) -> str:
    """The file's type from its first bytes, not from its name or what the browser said:
    PDF, PNG, JPEG or TIFF. Anything else is refused."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    return ""


def check_file(data: bytes, declared: str) -> str:
    """The file's type, when it may be sent: not empty, at most 25 MB, and a PDF or a
    picture whose content is what it says it is."""
    if not data:
        raise ValidationError("a file is empty")
    if len(data) > MAX_FILE_BYTES:
        raise ValidationError("a file is larger than 25 MB")
    kind = sniffed_type(data)
    said = declared.split(";")[0].strip().lower()
    if said == "image/jpg":
        said = "image/jpeg"
    if not kind or (said and said not in ("application/octet-stream", kind)):
        raise ValidationError("send PDF files or pictures (PNG, JPEG or TIFF) only")
    return kind


@dataclass(frozen=True, slots=True)
class PatientEntry:
    """What the referral source typed about the patient. Sealed where kept."""

    first_name: str
    last_name: str
    dob: str
    """YYYY-MM-DD."""
    sex: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    payer: str = ""
    member_id: str = ""
    doctor: str = ""
    doctor_npi: str = ""
    doctor_phone: str = ""
    needed: str = ""
    """What the patient needs, in the referral source's words."""
    notes: str = ""
    discharge_on: str = ""
    """When the patient leaves the hospital, when known (YYYY-MM-DD)."""

    @property
    def initials(self) -> str:
        return f"{self.first_name[:1]}. {self.last_name[:1]}.".upper()

    def as_dict(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in PATIENT_FIELDS}


PATIENT_FIELDS: tuple[str, ...] = (
    "first_name",
    "last_name",
    "dob",
    "sex",
    "phone",
    "email",
    "address",
    "city",
    "state",
    "zip",
    "payer",
    "member_id",
    "doctor",
    "doctor_npi",
    "doctor_phone",
    "needed",
    "notes",
    "discharge_on",
)
PATIENT_LABEL: dict[str, str] = {
    "first_name": "Patient first name",
    "last_name": "Patient last name",
    "dob": "Date of birth",
    "sex": "Sex",
    "phone": "Patient phone",
    "email": "Patient email",
    "address": "Address",
    "city": "City",
    "state": "State",
    "zip": "ZIP code",
    "payer": "Insurance",
    "member_id": "Member ID",
    "doctor": "Ordering doctor",
    "doctor_npi": "Doctor NPI",
    "doctor_phone": "Doctor phone",
    "needed": "What the patient needs",
    "notes": "Notes",
    "discharge_on": "Discharge date",
}


def _day(value: str, what: str, *, past: bool) -> str:
    text = value.strip()
    if not text:
        return ""
    try:
        day = date.fromisoformat(text)
    except ValueError as error:
        raise ValidationError(f"enter {what} as a date") from error
    if day.year < 1900 or (past and day > date.today()):
        raise ValidationError(f"enter {what} as a date")
    return day.isoformat()


def clean_patient(entry: PatientEntry) -> PatientEntry:
    first, last = _text(entry.first_name, 60), _text(entry.last_name, 60)
    if not first or not last:
        raise ValidationError("enter the patient's first and last name")
    dob = _day(entry.dob, "the date of birth", past=True)
    if not dob:
        raise ValidationError("enter the patient's date of birth")
    email = entry.email.strip()
    npi = "".join(c for c in entry.doctor_npi if c.isdigit())
    if npi and len(npi) != 10:
        raise ValidationError("a doctor's NPI has 10 digits")
    zip_text = entry.zip.strip()
    if zip_text and not zip5(zip_text):
        raise ValidationError("enter a 5-digit ZIP code")
    needed = entry.needed.strip()[:1000]
    if not needed:
        raise ValidationError("say what the patient needs")
    return PatientEntry(
        first_name=first,
        last_name=last,
        dob=dob,
        sex=_text(entry.sex, 20),
        phone=_phone(entry.phone, "the patient"),
        email=clean_email(email) if email else "",
        address=_text(entry.address, 120),
        city=_text(entry.city, 60),
        state=_text(entry.state, 2).upper(),
        zip=zip5(zip_text) if zip_text else "",
        payer=_text(entry.payer, 120),
        member_id=_text(entry.member_id, 40),
        doctor=_text(entry.doctor, 120),
        doctor_npi=npi,
        doctor_phone=_phone(entry.doctor_phone, "the doctor"),
        needed=needed,
        notes=entry.notes.strip()[:2000],
        discharge_on=_day(entry.discharge_on, "the discharge date", past=False),
    )


def patient_from(values: Mapping[str, str]) -> PatientEntry:
    return PatientEntry(**{name: str(values.get(name, "")) for name in PATIENT_FIELDS})


SubmissionStatus = Literal["received", "handed_over", "declined"]


@dataclass(frozen=True, slots=True)
class SubmissionFile:
    id: UUID
    tenant_id: UUID
    submission_id: UUID
    kind: FileKind
    content_type: str
    size_bytes: int
    sha256: str
    storage_key: str
    created_at: datetime
    name: str = ""
    """As the referral source named it. Kept sealed with the registration: a file's name
    often names the patient."""


@dataclass(frozen=True, slots=True)
class Submission:
    id: UUID
    tenant_id: UUID
    number: str
    user_id: UUID
    place_id: UUID
    patient: PatientEntry
    created_at: datetime
    status: SubmissionStatus = "received"
    branch_id: UUID | None = None
    """The location the referral source chose, if any."""
    service: str = ""
    files: tuple[SubmissionFile, ...] = ()
    handed_over_at: datetime | None = None
    fax_ids: tuple[UUID, ...] = ()
    case_ids: tuple[UUID, ...] = ()
    declined_at: datetime | None = None
    declined_by: UUID | None = None
    decline_reason: str = ""
    problem: str = ""
    """Why the last try to hand it to Intake did not work. For staff only."""


def number_for(submission_id: UUID) -> str:
    return f"R-{submission_id.hex[:8].upper()}"


# ---- where a registration stands -----------------------------------------------------------

Progress = Literal["received", "in_review", "accepted", "closed", "declined"]
PROGRESS_LABEL: dict[Progress, str] = {
    "received": "Received",
    "in_review": "Being reviewed by the office",
    "accepted": "Accepted",
    "closed": "Closed by the office",
    "declined": "Declined",
}


@dataclass(frozen=True, slots=True)
class CaseState:
    """Where one Intake case of a registration stands."""

    state: str
    stage: str = ""


def progress_of(submission: Submission, cases: Sequence[CaseState]) -> Progress:
    """Plain words for the referral source, worked out from Intake's cases: nothing about
    the patient's coverage or the office's work is told."""
    if submission.status == "declined":
        return "declined"
    if submission.status == "received" or not cases:
        return "received"
    if any(case.state == "done" for case in cases):
        return "accepted"
    if all(case.state == "closed" for case in cases):
        return "closed"
    return "in_review"


def check_decline(submission: Submission, reason: str) -> str:
    if submission.status != "received":
        raise ValidationError("only a registration not yet in Intake can be declined")
    text = reason.strip()
    if not text:
        raise ValidationError("say why, in words the referral source will read")
    return text[:500]


# ---- the first page of the packet -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Sheet:
    """What the first page of a referral packet says."""

    title: str
    lines: tuple[tuple[str, str], ...]
    footer: str = ""
    extra: tuple[str, ...] = field(default=())


def sheet_for(
    submission: Submission,
    *,
    organization: str,
    user: ReferralUser | None,
    facility: str,
    location: str,
) -> Sheet:
    """The registration as a referral form, so it is read like any other."""
    patient = submission.patient
    sender = user.name if user is not None else "A referral source"
    lines: list[tuple[str, str]] = [
        ("Referral", submission.number),
        ("Sent", submission.created_at.strftime("%Y-%m-%d %H:%M UTC")),
        ("Referred by", f"{sender}{f', {user.title}' if user and user.title else ''}"),
        ("Facility", facility),
        ("Referral source email", user.email if user is not None else ""),
        ("Referral source phone", user.phone if user is not None else ""),
        ("Location chosen", location),
        ("Service", submission.service),
    ]
    lines.extend((PATIENT_LABEL[name], getattr(patient, name)) for name in PATIENT_FIELDS)
    files = tuple(
        f"{FILE_KIND_LABEL[item.kind]}: {item.name or 'file'}" for item in submission.files
    )
    return Sheet(
        title=f"Patient referral to {organization or 'the office'}",
        lines=tuple((label, value) for label, value in lines if value),
        footer="Sent through the online referral portal. The pages after this one are the"
        " documents the referral source uploaded.",
        extra=files,
    )


def sheet_text(sheet: Sheet) -> str:
    """The same page as plain text, for a fax kept as text when no page tools are set up."""
    body = [sheet.title, "", *(f"{label}: {value}" for label, value in sheet.lines)]
    if sheet.extra:
        body += ["", "Documents:", *(f"- {line}" for line in sheet.extra)]
    return "\n".join([*body, "", sheet.footer]) + "\n"
