"""Prior authorization as Intake works it: the packet for the payer.

The authorizations themselves, their statuses, moves, log and units belong to the shared
coverage module since wave 1, step 6; their types and rules are re-exported here so
Intake's code reads as it always has. What stays is Intake's own: the packet of an
order's documents, its cover sheet and the appeal letter.

Code decides everything here: the pages of a packet and what its cover sheet says.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from uuid import UUID

from connect.modules.coverage.domain.authorizations import ACTION_LABEL as ACTION_LABEL
from connect.modules.coverage.domain.authorizations import APPEAL_DAYS as APPEAL_DAYS
from connect.modules.coverage.domain.authorizations import AUTH_CHANNELS as AUTH_CHANNELS
from connect.modules.coverage.domain.authorizations import AUTH_KINDS as AUTH_KINDS
from connect.modules.coverage.domain.authorizations import AUTH_STATUSES as AUTH_STATUSES
from connect.modules.coverage.domain.authorizations import CALL_OUTCOMES as CALL_OUTCOMES
from connect.modules.coverage.domain.authorizations import CHANNEL_LABEL as CHANNEL_LABEL
from connect.modules.coverage.domain.authorizations import CHECK_HOURS as CHECK_HOURS
from connect.modules.coverage.domain.authorizations import CHECK_LIMIT as CHECK_LIMIT
from connect.modules.coverage.domain.authorizations import DECIDED as DECIDED
from connect.modules.coverage.domain.authorizations import KIND_LABEL as KIND_LABEL
from connect.modules.coverage.domain.authorizations import LOG_ACTIONS as LOG_ACTIONS
from connect.modules.coverage.domain.authorizations import MOVES as MOVES
from connect.modules.coverage.domain.authorizations import OPEN as OPEN
from connect.modules.coverage.domain.authorizations import STATUS_LABEL as STATUS_LABEL
from connect.modules.coverage.domain.authorizations import WAITING as WAITING
from connect.modules.coverage.domain.authorizations import AuthChannel as AuthChannel
from connect.modules.coverage.domain.authorizations import AuthKind as AuthKind
from connect.modules.coverage.domain.authorizations import AuthLogLine as AuthLogLine
from connect.modules.coverage.domain.authorizations import Authorization as Authorization
from connect.modules.coverage.domain.authorizations import AuthStatus as AuthStatus
from connect.modules.coverage.domain.authorizations import CallRecord as CallRecord
from connect.modules.coverage.domain.authorizations import LogAction as LogAction
from connect.modules.coverage.domain.authorizations import (
    SubmissionDetails as SubmissionDetails,
)
from connect.modules.coverage.domain.authorizations import appeal_days_left as appeal_days_left
from connect.modules.coverage.domain.authorizations import appeal_deadline as appeal_deadline
from connect.modules.coverage.domain.authorizations import appeal_words as appeal_words
from connect.modules.coverage.domain.authorizations import auth_channel as auth_channel
from connect.modules.coverage.domain.authorizations import auth_kind as auth_kind
from connect.modules.coverage.domain.authorizations import auth_status as auth_status
from connect.modules.coverage.domain.authorizations import channel_of as channel_of
from connect.modules.coverage.domain.authorizations import check_settings as check_settings
from connect.modules.coverage.domain.authorizations import checks_used_up as checks_used_up
from connect.modules.coverage.domain.authorizations import clean_call as clean_call
from connect.modules.coverage.domain.authorizations import (
    clean_submission as clean_submission,
)
from connect.modules.coverage.domain.authorizations import current as current
from connect.modules.coverage.domain.authorizations import follow_up_kind as follow_up_kind
from connect.modules.coverage.domain.authorizations import log_action as log_action
from connect.modules.coverage.domain.authorizations import move as move
from connect.modules.coverage.domain.authorizations import newest_approved as newest_approved
from connect.modules.coverage.domain.authorizations import next_check as next_check
from connect.modules.coverage.domain.authorizations import outcome_words as outcome_words
from connect.modules.coverage.domain.authorizations import received_status as received_status
from connect.modules.intake.domain.compliance import LIFETIME, add_months
from connect.modules.intake.domain.contact_hours import zone
from connect.modules.intake.domain.orders import DOCUMENT_LABEL, Document, DocumentKind

PACKET_KINDS: tuple[DocumentKind, ...] = ("prescription", "chart_notes", "study")
"""The documents a packet carries when no rule names the documents an order needs."""

CONFIDENTIAL = (
    "CONFIDENTIAL: This fax holds protected health information. It is meant only for the "
    "payer named above. If you received it by mistake, call the sender at once and destroy "
    "every page."
)

# ---- the packet ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PacketSource:
    """One fax whose documents may go in a packet."""

    fax_id: UUID
    documents: tuple[Document, ...]


@dataclass(frozen=True, slots=True)
class PacketPart:
    """One document in a packet: which fax it is on and its pages there."""

    fax_id: UUID
    kind: DocumentKind
    pages: tuple[int, ...]

    @property
    def label(self) -> str:
        return DOCUMENT_LABEL[self.kind]


def required_kinds(rule_documents: Iterable[str]) -> tuple[DocumentKind, ...]:
    """The document kinds a packet carries: the ones the order's rules ask for, in the
    order a reviewer reads them, or the prescription, notes and study when no rule names
    any."""
    named = set(rule_documents)
    wanted: list[DocumentKind] = [
        kind for kind in DOCUMENT_LABEL if kind in named and kind != "cover_sheet"
    ]
    return tuple(wanted) if wanted else PACKET_KINDS


def packet_parts(
    sources: Sequence[PacketSource], kinds: Sequence[DocumentKind]
) -> tuple[PacketPart, ...]:
    """The documents of the order that go in a packet, grouped by kind in the order of
    `kinds`, then in the order they arrived. A cover sheet never goes in."""
    found: list[PacketPart] = []
    for kind in kinds:
        for source in sources:
            for document in source.documents:
                if document.kind == kind and document.pages:
                    found.append(PacketPart(source.fax_id, kind, document.pages))
    return tuple(found)


def packet_documents(parts: Sequence[PacketPart]) -> tuple[tuple[str, ...], tuple[int, ...]]:
    """The document kinds a packet carried and the pages of each kind, in the packet's
    order (W7, 1 December 2026): what Intake's own submission logs, like a person's."""
    pages: dict[str, int] = {}
    for part in parts:
        pages[part.kind] = pages.get(part.kind, 0) + len(part.pages)
    return tuple(pages), tuple(pages.values())


def requested_words(units: Sequence[tuple[str, int]], length_of_need: int | None) -> str:
    """The units and duration Intake asked for, as a person would log them, such as
    "1 unit E0601, 1 unit E0562, 13 months"."""
    parts = [f"{count} unit{'s' if count != 1 else ''} {code}" for code, count in units if code]
    if length_of_need is not None and length_of_need > 0:
        parts.append(
            "lifetime need" if length_of_need == LIFETIME_NEED else f"{length_of_need} months"
        )
    return ", ".join(parts)[:120]


LIFETIME_NEED = 99
"""A length of need of 99 months means lifetime."""


def page_count(parts: Sequence[PacketPart], *, letter_pages: int = 0) -> int:
    """Pages in the packet: the cover sheet, the pages of the appeal letter when there is
    one, and every page of every document."""
    return 1 + letter_pages + sum(len(part.pages) for part in parts)


@dataclass(frozen=True, slots=True)
class PacketCover:
    """The cover sheet of a packet for the payer, and the appeal letter when it is one."""

    title: str
    client_name: str
    client_lines: tuple[str, ...]
    to_lines: tuple[str, ...]
    about_lines: tuple[str, ...]
    reference: str
    date: str
    page_count: int
    contents: tuple[str, ...]
    notice: str = CONFIDENTIAL
    letter: str = ""
    """The appeal letter, on its own page after the cover. Empty for a request."""


def packet_cover(
    *,
    appeal: bool,
    client_name: str,
    client_phone: str,
    client_fax: str,
    payer_name: str,
    payer_fax: str,
    reference: str,
    denial_reference: str,
    date_text: str,
    patient_initials: str,
    patient_dob: str,
    member_id: str,
    order_number: str,
    hcpcs: Sequence[str],
    parts: Sequence[PacketPart],
    letter: str = "",
    letter_pages: int = 1,
) -> PacketCover:
    """What the cover sheet says. The patient is named by initials, with the date of birth
    and member ID the payer needs to find the member."""
    client_lines = tuple(
        line
        for line in (
            f"Phone {client_phone}" if client_phone else "",
            f"Fax {client_fax}" if client_fax else "",
        )
        if line
    )
    contents = [
        f"{part.label}: {len(part.pages)} page{'s' if len(part.pages) != 1 else ''}"
        for part in parts
    ]
    pages_of_letter = max(letter_pages, 1) if appeal else 0
    if appeal:
        plural = "s" if pages_of_letter != 1 else ""
        contents.insert(0, f"Appeal letter: {pages_of_letter} page{plural}")
    return PacketCover(
        title="APPEAL OF A DENIED AUTHORIZATION" if appeal else "PRIOR AUTHORIZATION REQUEST",
        client_name=client_name or "Your medical equipment provider",
        client_lines=client_lines,
        to_lines=(f"To: {payer_name or 'the payer'}", f"Fax: {payer_fax or 'not given'}"),
        about_lines=tuple(
            line
            for line in (
                f"Patient: {patient_initials}" if patient_initials else "",
                f"Date of birth: {patient_dob}" if patient_dob else "",
                f"Member ID: {member_id}" if member_id else "",
                f"Order: {order_number}" if order_number else "",
                f"HCPCS: {', '.join(hcpcs)}" if hcpcs else "",
                f"Denied request: {denial_reference}" if appeal and denial_reference else "",
            )
            if line
        ),
        reference=reference,
        date=date_text,
        page_count=page_count(parts, letter_pages=pages_of_letter),
        contents=tuple(contents),
        letter=letter if appeal else "",
    )


def packet_file_name(order_number: str, appeal: bool) -> str:
    what = "appeal" if appeal else "authorization"
    return f"{what}-packet-{order_number or 'order'}.pdf"


def request_ends(start: date, length_of_need: int | None) -> str:
    """The day an authorization request asks to run to: the start plus the order's length
    of need in months. Empty when the length is unknown or lifetime: the portal adapter
    then uses its own default."""
    if length_of_need is None or length_of_need < 1 or length_of_need >= LIFETIME:
        return ""
    return add_months(start, length_of_need).isoformat()


_BRANCH_DETAILS = {
    "name": "name",
    "first_name": "first name",
    "npi": "NPI",
    "address": "street address",
    "city": "city",
    "state": "state",
    "zip": "ZIP code",
    "taxonomy": "taxonomy code",
}
_WHO = {
    "provider": "the default billing branch",
    "servicing": "the servicing provider",
    "facility": "the facility",
}
_OTHER_DETAILS = {
    "member_id": "the member ID",
    "patient_name": "the patient's name",
    "birth_date": "the patient's date of birth",
    "patient_condition": "the patient's condition code (this payer asks for one for DME)",
    "diagnoses": "a diagnosis code",
    "hcpcs": "the item codes",
    "units": "the units of each item",
    "service_level": "a level of service the payer takes",
    "dates": "dates the payer takes",
}


def missing_details(keys: Iterable[str]) -> str:
    """What a person must add before a portal request can be sent, in plain words, from
    the neutral keys of `RequestIncomplete` (never values)."""
    by_who: dict[str, list[str]] = {}
    others: list[str] = []
    submitter = False
    for key in dict.fromkeys(keys):
        who, _, what = key.partition("_")
        if key == "submitter_id":
            submitter = True
        elif who in _WHO and what in _BRANCH_DETAILS:
            by_who.setdefault(who, []).append(_BRANCH_DETAILS[what])
        elif key in _OTHER_DETAILS:
            others.append(_OTHER_DETAILS[key])
        else:
            others.append(f"the payer's field {key.removeprefix('payer:')}")
    parts = [f"Add the {_and(details)} of {_WHO[who]}." for who, details in by_who.items()]
    if submitter:
        parts.append("Add the organization's Availity submitter ID in Eligibility settings.")
    if others:
        parts.append(f"The payer also needs {_and(list(dict.fromkeys(others)))}.")
    return " ".join(parts)


def _and(items: Sequence[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"


CALLBACK_HOUR = 8
"""On a call back day the order wakes at this hour, in the client's time zone."""


def callback_due(day: str, time_zone: str) -> datetime:
    """When an authorization with a call back day is next looked at: 08:00 on that day in
    the client's time zone."""
    return datetime.combine(date.fromisoformat(day), time(CALLBACK_HOUR), tzinfo=zone(time_zone))


def fee_schedule_name(payer_id: str, payer_name: str, begins: str) -> str:
    """The name of the fee schedule a line comes from: the payer's own, or the client's
    default, with the day it began when the schedule has one. The fee schedule has no
    other name or version."""
    name = f"{payer_name or payer_id} fee schedule" if payer_id else "Default fee schedule"
    return f"{name}, from {begins}" if begins else name
