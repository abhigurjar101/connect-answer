"""The wording of each message Intake sends, which a client may change.

A template is text with merge fields in braces, such as `{first_name}`. The fields are a
fixed list. A patient message may use only the fields that carry nothing clinical. An
empty template means the built-in wording.

Since wave 2, step 1 the rules (fields per template, length per channel, braces, STOP) and
the client's wording are kept by the shared `messaging` module; Intake registers its
templates there as `TEMPLATES`, under the owner "intake".
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.messaging.domain.templates import (
    CHANNEL_LIMIT,
    Purpose,
    TemplateDef,
    clean_body,
)
from connect.modules.messaging.domain.templates import render as fill
from connect.platform.common.errors import ValidationError

OWNER = "intake"
"""Intake's templates are kept by `messaging` under this owner."""

MessageKind = Literal[
    "doctor_request",
    "order_received",
    "waiting_on_doctor",
    "registration_link",
    "order_confirmed",
    "new_insurance_card",
    "follow_up",
    "setup_confirmed",
    "setup_reminder",
    "compliance_request",
    "assignment_of_benefits",
    "privacy_notice",
    "financial_responsibility",
    "appeal_letter",
    "doctor_cover_note",
    "authorization_packet",
    "order_delayed",
]
MESSAGE_KINDS: tuple[MessageKind, ...] = get_args(MessageKind)
PatientKind = Literal[
    "order_received",
    "waiting_on_doctor",
    "registration_link",
    "order_confirmed",
    "new_insurance_card",
    "follow_up",
    "setup_confirmed",
    "setup_reminder",
    "order_delayed",
]
PATIENT_KINDS: tuple[PatientKind, ...] = get_args(PatientKind)
PaperKind = Literal["assignment_of_benefits", "privacy_notice", "financial_responsibility"]
PAPER_KINDS: tuple[PaperKind, ...] = get_args(PaperKind)
"""The documents a patient signs on the secure link. Their wording is kept with the message
wording, on the channel `document`."""
DOCTOR_KINDS: frozenset[MessageKind] = frozenset(
    {"doctor_request", "compliance_request", "doctor_cover_note"}
)
PAYER_KINDS: frozenset[MessageKind] = frozenset({"appeal_letter", "authorization_packet"})
"""Letters to a payer. They go in a packet, on the channel `document`."""
RECORD_ONLY: frozenset[MessageKind] = frozenset({"authorization_packet"})
"""Kinds kept only as the record of a send, with no wording of their own: the packet to a
payer is its cover sheet and documents. They have no template."""

Audience = Literal["doctor", "patient", "payer"]
TemplateChannel = Literal["text", "email", "fax", "document"]

KIND_LABEL: dict[MessageKind, str] = {
    "doctor_request": "Request to the doctor for missing documents",
    "order_received": "We received your order",
    "waiting_on_doctor": "We are waiting on your doctor",
    "registration_link": "Registration link",
    "order_confirmed": "Order ready: choose a setup time",
    "new_insurance_card": "Ask for a new insurance card",
    "follow_up": "Follow-up after the setup",
    "setup_confirmed": "Your setup time is booked",
    "setup_reminder": "Reminder: your setup is tomorrow",
    "compliance_request": "Request to the doctor for renewal documents",
    "assignment_of_benefits": "Assignment of benefits",
    "privacy_notice": "HIPAA notice of privacy practices",
    "financial_responsibility": "Financial responsibility",
    "appeal_letter": "Appeal letter to the payer",
    "doctor_cover_note": "Note on the cover sheet of a request to the doctor",
    "authorization_packet": "Prior authorization packet to the payer",
    "order_delayed": "Your order is taking longer (starter wording, needs your review)",
}
STARTER_KINDS: frozenset[MessageKind] = frozenset({"order_delayed"})
"""Messages whose built-in wording is a starter the organization reviews before it switches
the message on (wave 3: the delay notice, audit C0262)."""


def _channels(kind: MessageKind) -> tuple[TemplateChannel, ...]:
    if kind in RECORD_ONLY:
        return ()
    if kind in DOCTOR_KINDS:
        return ("fax",)
    if kind in PAPER_KINDS or kind in PAYER_KINDS:
        return ("document",)
    return ("text", "email")


CHANNELS: dict[MessageKind, tuple[TemplateChannel, ...]] = {
    kind: _channels(kind) for kind in MESSAGE_KINDS
}

LINK_PURPOSE: dict[PatientKind, str] = {
    "registration_link": "register",
    "order_confirmed": "schedule",
    "follow_up": "feedback",
}
"""The patient link a message carries, for the kinds that carry one."""

PATIENT_FIELDS: tuple[str, ...] = (
    "first_name",
    "client_name",
    "client_phone",
    "link",
    "appointment_date",
    "appointment_time",
)
"""Fields a patient message may use. None of them says anything clinical."""
FOLLOW_UP_FIELDS: tuple[str, ...] = (*PATIENT_FIELDS, "review_link")
"""The follow-up after the setup may also carry the client's public review page."""
REVIEW_ASK = " If you have a moment, please review us: {url}"
"""Added to the follow-up when the client set a review page and its own wording does not
place `{review_link}` itself."""
PAPER_FIELDS: tuple[str, ...] = ("client_name", "client_phone")
"""Fields the wording of a signed document may use."""
DOCTOR_FIELDS: tuple[str, ...] = (
    "client_name",
    "client_phone",
    "doctor_name",
    "patient_initials",
    "patient_dob",
    "order_number",
    "reference",
    "missing_items",
    "on_file",
)
"""Fields a request to the doctor may use. The patient is named by initials only."""
COVER_FIELDS: tuple[str, ...] = (
    "client_name",
    "client_phone",
    "client_fax",
    "doctor_name",
    "order_number",
    "reference",
    "page_count",
)
"""Fields the note on a cover sheet may use. Nothing about the patient: a cover sheet is
the page anyone at the office may see first."""
APPEAL_FIELDS: tuple[str, ...] = (
    "client_name",
    "client_phone",
    "payer_name",
    "patient_name",
    "patient_dob",
    "member_id",
    "order_number",
    "hcpcs",
    "denial_reference",
    "denial_date",
    "denial_reason",
    "today",
)
"""Fields an appeal letter may use. It goes to the payer, who needs to find the member."""

FIELD_LABEL: dict[str, str] = {
    "first_name": "Patient's first name",
    "client_name": "Your business name",
    "client_phone": "Your phone number",
    "link": "The patient's secure link",
    "review_link": "Your public review page (follow-up only, when set)",
    "doctor_name": "Doctor's name",
    "patient_initials": "Patient's initials",
    "patient_dob": "Patient's date of birth",
    "order_number": "Order number",
    "reference": "Order status form reference",
    "missing_items": "The numbered list of what is missing",
    "on_file": "What is already on file (codes and NPI)",
    "appointment_date": "Setup date",
    "appointment_time": "Setup time",
    "payer_name": "Payer's name",
    "patient_name": "Patient's full name",
    "member_id": "Member ID",
    "hcpcs": "HCPCS codes on the order",
    "denial_reference": "Reference of the denied request",
    "denial_date": "Date of the denial",
    "denial_reason": "The payer's reason for the denial",
    "today": "Today's date",
    "client_fax": "Your fax number for replies",
    "page_count": "How many pages the fax has",
}

SAMPLE: dict[str, str] = {
    "first_name": "Sam",
    "client_name": "Sample Medical Supply",
    "client_phone": "(555) 010-0100",
    "link": "https://app.example.test/p/abc123",
    "review_link": "https://reviews.example.test/sample-medical-supply",
    "doctor_name": "Dr. Pat Example",
    "patient_initials": "S.S.",
    "patient_dob": "1950-01-01",
    "order_number": "ORD-000123",
    "reference": "OS-7K3M-9QX2",
    "missing_items": "  1. The sleep study\n  2. Length of need",
    "on_file": "  HCPCS: E0601\n  Ordering doctor NPI: 1999999984",
    "appointment_date": "Tuesday, December 1",
    "appointment_time": "10:00 AM to 12:00 PM",
    "payer_name": "Sample Health Plan",
    "patient_name": "Sam Sample",
    "member_id": "ZZT0000000",
    "hcpcs": "E0601",
    "denial_reference": "PA-0000001",
    "denial_date": "Nov 20, 2026",
    "denial_reason": "Not medically necessary.",
    "today": "Nov 24, 2026",
    "client_fax": "(555) 010-0101",
    "page_count": "3",
}
"""Made-up values for the preview."""

STOP = " Reply STOP to stop these messages."
BUILT_IN: dict[MessageKind, str] = {
    "doctor_request": (
        "To {doctor_name}:\n\n"
        "We received your order {order_number} for patient {patient_initials}, born "
        "{patient_dob}. Before we can supply it, we need the following:\n\n"
        "{missing_items}\n\n"
        "The order status form is attached. Tick what you send, sign and date it, and fax it "
        "back with the documents. Its reference {reference} files your reply on this order.\n"
        "\nOn file:\n{on_file}\n\n"
        "Thank you,\n{client_name}\n{client_phone}"
    ),
    "order_received": (
        "{client_name}: we received your order from your doctor and are working on it." + STOP
    ),
    "waiting_on_doctor": (
        "{client_name}: we are waiting on your doctor's office for a few papers before we can "
        "go ahead with your order. We will let you know." + STOP
    ),
    "registration_link": (
        "{client_name}: please confirm your details and sign your forms here: {link}" + STOP
    ),
    "order_confirmed": (
        "{client_name}: your order is ready. Choose a setup time here: {link}" + STOP
    ),
    "new_insurance_card": (
        "{client_name}: we could not confirm your insurance. Please send us a photo of the "
        "front and back of your current insurance card. Questions? Call {client_phone}." + STOP
    ),
    "follow_up": "{client_name}: how is your new equipment? Tell us here: {link}" + STOP,
    "setup_confirmed": (
        "{client_name}: your setup is booked for {appointment_date}, {appointment_time}. "
        "Questions? Call {client_phone}." + STOP
    ),
    "setup_reminder": (
        "{client_name}: a reminder that your setup is tomorrow, {appointment_date}, "
        "{appointment_time}. Questions? Call {client_phone}." + STOP
    ),
    "compliance_request": (
        "To {doctor_name}:\n\n"
        "Our patient {patient_initials}, born {patient_dob}, has order {order_number} with us. "
        "To keep supplying it, we need the following:\n\n"
        "{missing_items}\n\n"
        "The order status form is attached. Tick what you send, sign and date it, and fax it "
        "back with the documents. Its reference {reference} files your reply on this order.\n"
        "\nOn file:\n{on_file}\n\n"
        "Thank you,\n{client_name}\n{client_phone}"
    ),
    "assignment_of_benefits": (
        "SAMPLE WORDING, TO BE REPLACED BY THE CLIENT'S OWN.\n\n"
        "Assignment of benefits\n\n"
        "I ask that payment of the insurance benefits for the equipment and supplies "
        "{client_name} provides to me be made directly to {client_name}. I allow "
        "{client_name} to give my insurer the information it needs to process my claims. "
        "This assignment stays in effect until I cancel it in writing. A copy of this "
        "assignment is as valid as the original.\n\n"
        "Questions? Call {client_phone}."
    ),
    "privacy_notice": (
        "SAMPLE WORDING, TO BE REPLACED BY THE CLIENT'S OWN.\n\n"
        "Acknowledgment of the notice of privacy practices\n\n"
        "{client_name} keeps a notice of privacy practices. It says how your health "
        "information may be used and shared, and what your rights are. You may ask for a "
        "paper copy at any time. By signing, you say that you were offered the notice. "
        "Signing does not change your rights.\n\n"
        "Questions? Call {client_phone}."
    ),
    "financial_responsibility": (
        "SAMPLE WORDING, TO BE REPLACED BY THE CLIENT'S OWN.\n\n"
        "Financial responsibility\n\n"
        "I understand that I am responsible for any amount my insurance does not pay, such "
        "as a deductible, coinsurance or co-payment, and for any item my insurance does not "
        "cover. An estimate given before my claim is processed may change. {client_name} "
        "will tell me the final amount.\n\n"
        "Questions? Call {client_phone}."
    ),
    "appeal_letter": (
        "{today}\n\n"
        "To {payer_name}, appeals department:\n\n"
        "We ask you to review again your denial of the prior authorization request "
        "{denial_reference}, dated {denial_date}, for {patient_name}, born {patient_dob}, "
        "member ID {member_id}. The request is for {hcpcs} on our order {order_number}.\n\n"
        "Your reason for the denial was: {denial_reason}\n\n"
        "The documents attached show that the patient meets your coverage criteria. Please "
        "approve the request.\n\n"
        "Thank you,\n{client_name}\n{client_phone}"
    ),
    "doctor_cover_note": (
        "We need a few documents to go ahead with an order for your patient. The list and "
        "the reason for each are on the next page. Please sign the pages that ask for it and "
        "fax everything back to {client_fax}, with this page on top. Questions: call "
        "{client_phone}. Thank you."
    ),
    "authorization_packet": "",
    "order_delayed": (
        "{client_name}: your order is taking longer than we hoped. We are still working on "
        "it and will let you know when it moves. Questions? Call {client_phone}." + STOP
    ),
}
SAMPLE_MARK = "SAMPLE WORDING, TO BE REPLACED BY THE CLIENT'S OWN."
"""The first line of the built-in wording of each signed document."""

FALLBACK: dict[str, str] = {
    "client_name": "Your medical equipment provider",
    "client_phone": "our office",
    "doctor_name": "the ordering physician",
    "patient_dob": "date not given",
    "first_name": "there",
    "appointment_date": "the day we agree with you",
    "appointment_time": "at the time we agree with you",
    "payer_name": "the payer",
    "denial_reason": "not given",
    "denial_reference": "on file",
    "denial_date": "on file",
    "client_fax": "us",
}
"""What a field says when the client or the order has no value for it."""

MAX_LENGTH = CHANNEL_LIMIT["text"]
MAX_PAPER_LENGTH = CHANNEL_LIMIT["document"]
"""A signed document may be longer than a message. Kept by `messaging` per channel."""

PURPOSE: dict[MessageKind, Purpose] = {
    "doctor_request": "transactional",
    "order_received": "care",
    "waiting_on_doctor": "care",
    "registration_link": "care",
    "order_confirmed": "care",
    "new_insurance_card": "care",
    "follow_up": "care",
    "setup_confirmed": "transactional",
    "setup_reminder": "care",
    "compliance_request": "transactional",
    "assignment_of_benefits": "transactional",
    "privacy_notice": "transactional",
    "financial_responsibility": "transactional",
    "appeal_letter": "transactional",
    "doctor_cover_note": "transactional",
    "authorization_packet": "transactional",
    "order_delayed": "care",
}
"""Why each message is sent, for the consent gate in `messaging`. Every patient message
still needs the patient's consent first, as Intake has always asked: `care` needs it in
the gate too, and waits out the quiet hours. `setup_confirmed` confirms a time the patient
booked, so it is `transactional`. Requests to a doctor and letters to a payer go by fax or
in a packet, not through the gate."""


def audience(kind: MessageKind) -> Audience:
    if kind in PAYER_KINDS:
        return "payer"
    return "doctor" if kind in DOCTOR_KINDS else "patient"


def allowed_fields(kind: MessageKind) -> tuple[str, ...]:
    if kind in PAPER_KINDS:
        return PAPER_FIELDS
    if kind in PAYER_KINDS:
        return APPEAL_FIELDS
    if kind == "doctor_cover_note":
        return COVER_FIELDS
    if kind == "follow_up":
        return FOLLOW_UP_FIELDS
    return DOCTOR_FIELDS if audience(kind) == "doctor" else PATIENT_FIELDS


_REFUSAL: dict[Audience, str] = {
    "patient": (
        "{field} cannot go in a message to a patient. "
        "Patient messages carry no clinical or order detail."
    ),
    "payer": "{field} cannot go in a letter to a payer",
    "doctor": "{field} cannot go in a request to a doctor",
}


def definition(kind: MessageKind, channel: TemplateChannel) -> TemplateDef:
    """The rules `messaging` keeps for this message on this channel."""
    who = audience(kind)
    return TemplateDef(
        owner=OWNER,
        key=kind,
        channel=channel,
        label=KIND_LABEL[kind],
        audience=who,
        built_in=BUILT_IN[kind],
        fields=allowed_fields(kind),
        known=FIELD_LABEL,
        refusal=_REFUSAL[who],
        owner_name="Intake",
        fallback=FALLBACK,
        purpose=PURPOSE[kind],
        needs_stop=who == "patient" and channel == "text",
        sample=SAMPLE,
    )


TEMPLATES: tuple[TemplateDef, ...] = tuple(
    definition(kind, channel) for kind in MESSAGE_KINDS for channel in CHANNELS[kind]
)
"""Intake's templates, as the host registers them with `messaging`."""


def clean_template(kind: MessageKind, channel: str, body: str) -> str:
    """Refuse wording that uses a field not on the list, or, for a patient, a field that is
    not safe to send to a patient. Empty is the built-in wording. The rules are kept by
    `messaging`."""
    if channel not in CHANNELS[kind]:
        raise ValidationError(f"{KIND_LABEL[kind]} is not sent by {channel}")
    return clean_body(definition(kind, template_channel(kind, channel)), body)


def render(kind: MessageKind, template: str, values: Mapping[str, str]) -> str:
    """The message with its fields filled. Only allowed fields are filled; a field with no
    value takes its fallback words."""
    return fill(definition(kind, CHANNELS[kind][0]), template, values)


@dataclass(frozen=True, slots=True)
class Template:
    """A client's wording for one kind of message on one channel."""

    tenant_id: UUID
    kind: MessageKind
    channel: TemplateChannel
    body: str
    """Empty means the built-in wording."""
    version: int
    """Goes up by one on each save, so a sent message can say which wording it used."""
    updated_at: datetime
    updated_by: UUID | None = None


def message_kind(text: str) -> MessageKind:
    for kind in MESSAGE_KINDS:
        if kind == text:
            return kind
    raise ValidationError("unknown message kind")


def patient_kind(text: str) -> PatientKind:
    for kind in PATIENT_KINDS:
        if kind == text:
            return kind
    raise ValidationError("choose a patient message")


def paper_kind(text: str) -> PaperKind:
    for kind in PAPER_KINDS:
        if kind == text:
            return kind
    raise ValidationError("choose one of the documents to sign")


def template_channel(kind: MessageKind, text: str) -> TemplateChannel:
    for channel in CHANNELS[kind]:
        if channel == text:
            return channel
    raise ValidationError(f"{KIND_LABEL[kind]} is not sent by {text}")
