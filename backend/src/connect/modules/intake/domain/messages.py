"""What intake sends to doctors and patients, and the record of each message.

The record is kept by the shared `messaging` module since wave 2, step 1: each message
names its case as the record (`intake_case`) and Intake as the module that sent it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.templates import (
    OWNER,
    PURPOSE,
    REVIEW_ASK,
    STOP,
    Audience,
    MessageKind,
    PatientKind,
    message_kind,
    render,
)
from connect.modules.messaging.domain.messages import Message

Channel = Literal["text", "email"]


@dataclass(frozen=True, slots=True)
class Consent:
    """What a patient has agreed to. No consent, no message."""

    text: bool = False
    email: bool = False
    phone: str = ""
    email_address: str = ""

    def channels(self) -> tuple[Channel, ...]:
        found: list[Channel] = []
        if self.text and self.phone:
            found.append("text")
        if self.email and self.email_address:
            found.append("email")
        return tuple(found)

    def allows(self, channel: str) -> bool:
        return channel in self.channels()

    def address(self, channel: str) -> str:
        return self.phone if channel == "text" else self.email_address


@dataclass(frozen=True, slots=True)
class DoctorRequest:
    """One request to the ordering doctor, listing everything that is missing."""

    to_name: str
    subject: str
    body: str
    prefilled: tuple[tuple[str, str], ...]
    """Lines of the detailed written order filled in from the documents. Anything not
    found on the fax is left for the doctor."""


def reminder_word(reminder: int, final: bool) -> str:
    if final:
        return "FINAL REMINDER: "
    return "REMINDER: " if reminder else ""


def doctor_request(
    *,
    practice: str,
    callback_phone: str,
    order_number: str,
    physician_name: str,
    patient_initials: str,
    patient_dob: str,
    missing: Sequence[str],
    prefilled: Sequence[tuple[str, str]],
    reminder: int = 0,
    final: bool = False,
    reference: str = "",
    template: str = "",
    kind: MessageKind = "doctor_request",
) -> DoctorRequest:
    """Everything missing goes in one request: an office does not like being asked twice.
    The last reminder says it is the last. `kind` is `compliance_request` for documents to
    keep supplying an order: a new prescription, notes, a renewal."""
    again = reminder_word(reminder, final)
    known = tuple((label, value) for label, value in prefilled if value)
    body = render(
        kind,
        template,
        {
            "client_name": practice,
            "client_phone": callback_phone,
            "doctor_name": physician_name,
            "patient_initials": patient_initials,
            "patient_dob": patient_dob,
            "order_number": order_number,
            "reference": reference,
            "missing_items": "\n".join(
                f"  {number}. {item}" for number, item in enumerate(missing, start=1)
            ),
            "on_file": "\n".join(f"  {label}: {value}" for label, value in known)
            or "  Nothing yet.",
        },
    )
    return DoctorRequest(
        to_name=physician_name,
        subject=(
            f"{again}Renewal documents needed for order {order_number}"
            if kind == "compliance_request"
            else f"{again}Documents needed for order {order_number}"
        ),
        body=f"{again}{body}",
        prefilled=known,
    )


def initials(first_name: str, last_name: str) -> str:
    """A patient is named by initials on anything that leaves by fax or email."""
    return "".join(
        f"{name.strip()[:1].upper()}." for name in (first_name, last_name) if name.strip()
    )


def patient_message(
    kind: PatientKind,
    template: str,
    *,
    practice: str,
    callback_phone: str,
    first_name: str = "",
    link: str = "",
    reminder: int = 0,
    appointment_date: str = "",
    appointment_time: str = "",
    review_link: str = "",
) -> str:
    """A message to a patient. It carries no clinical detail: no product, no diagnosis, no
    insurance name. Only the fields allowed for a patient are filled. `review_link` is the
    client's public review page: only the follow-up after the setup carries it, and only
    when the client set one."""
    review = review_link if kind == "follow_up" else ""
    body = render(
        kind,
        template,
        {
            "client_name": practice,
            "client_phone": callback_phone,
            "first_name": first_name,
            "link": link,
            "appointment_date": appointment_date,
            "appointment_time": appointment_time,
            "review_link": review,
        },
    )
    if review and "{review_link}" not in (template or "") and review not in body:
        ask = REVIEW_ASK.format(url=review)
        body = body.replace(STOP, ask + STOP, 1) if STOP in body else body + ask
    return f"Reminder: {body}" if reminder else body


MessageStatus = Literal[
    "scheduled",
    "queued",
    "sent",
    "delivered",
    "failed",
    "not_connected",
    "held",
    "no_consent",
    "cancelled",
    "blocked",
]

STATUS_LABEL: dict[MessageStatus, str] = {
    "scheduled": "Scheduled",
    "queued": "Queued",
    "sent": "Sent",
    "delivered": "Delivered",
    "failed": "Failed",
    "not_connected": "Not connected",
    "held": "Held by Shadow",
    "no_consent": "Not sent: no consent",
    "cancelled": "Cancelled",
    "blocked": "Not sent: blocked",
}

MessageChannel = Literal["text", "email", "fax", "portal"]


@dataclass(frozen=True, slots=True)
class SentMessage:
    """One message Intake sent, tried to send, or will send. The words are not kept: the
    kind and the version of the wording say what was sent."""

    id: UUID
    tenant_id: UUID
    case_id: UUID
    audience: Audience
    channel: MessageChannel
    kind: MessageKind
    status: MessageStatus
    created_at: datetime
    send_at: datetime | None = None
    """For a message waiting to go: when it goes."""
    sent_at: datetime | None = None
    provider_id: str = ""
    template_version: int = 0
    """0 for the built-in wording."""
    attempt: int = 0
    """0 for the first message, then 1, 2... for reminders."""
    key: str = ""
    """The key of the outside write, so a message is never sent twice."""
    scheduled_by: UUID | None = None
    """The person who chose to send it, or None for Intake."""
    problem: str = ""
    final: bool = False
    """For a reminder to the doctor: the last one."""
    contact_id: UUID | None = None
    """The patient, for a message to the patient. Kept by `messaging`, not shown."""
    address: str = ""
    """For a fax to a doctor's office or a payer: the number it went to, a business
    contact. Kept sealed by `messaging`. Empty for a patient message and for a message
    recorded before it was kept."""


CASE_RECORD = "intake_case"
"""How `messaging` names an Intake case as the record of a message."""

_AUDIENCES: dict[str, Audience] = {"doctor": "doctor", "patient": "patient", "payer": "payer"}
_CHANNELS: dict[str, MessageChannel] = {
    "text": "text",
    "email": "email",
    "fax": "fax",
    "portal": "portal",
}
_STATUSES: dict[str, MessageStatus] = {status: status for status in STATUS_LABEL}


def shared_message(message: SentMessage) -> Message:
    """An Intake message as `messaging` keeps it, on its case. The words are not kept."""
    return Message(
        id=message.id,
        tenant_id=message.tenant_id,
        channel=message.channel,
        status=message.status,
        created_at=message.created_at,
        direction="out",
        record_type=CASE_RECORD,
        record_id=message.case_id,
        contact_id=message.contact_id,
        address=message.address if message.audience != "patient" else "",
        audience=message.audience,
        purpose=PURPOSE[message.kind],
        module=OWNER,
        template_key=message.kind,
        template_version=message.template_version,
        not_before=message.send_at,
        sent_at=message.sent_at,
        provider_ref=message.provider_id,
        attempt=message.attempt,
        final=message.final,
        key=message.key,
        sent_by=message.scheduled_by,
        problem=message.problem,
        source="intake",
    )


def intake_message(message: Message) -> SentMessage | None:
    """A message `messaging` keeps, as Intake reads it. None for one that is not an Intake
    message on a case."""
    if message.module != OWNER or message.record_type != CASE_RECORD or message.record_id is None:
        return None
    return SentMessage(
        id=message.id,
        tenant_id=message.tenant_id,
        case_id=message.record_id,
        audience=_AUDIENCES.get(message.audience, "patient"),
        channel=_CHANNELS.get(message.channel, "text"),
        kind=message_kind(message.template_key),
        status=_STATUSES.get(message.status, "failed"),
        created_at=message.created_at,
        send_at=message.not_before,
        sent_at=message.sent_at,
        provider_id=message.provider_ref,
        template_version=message.template_version,
        attempt=message.attempt,
        key=message.key,
        scheduled_by=message.sent_by,
        problem=message.problem,
        final=message.final,
        contact_id=message.contact_id,
        address=message.address if message.audience != "patient" else "",
    )
