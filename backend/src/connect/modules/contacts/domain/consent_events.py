"""Contact permission: the consent events of a contact, per channel and purpose, the
organization's switch for outbound contact to people who did not ask, and the one answer to
"may we contact this person on this channel for this purpose, and why".

A consent event says that a person agreed (or withdrew) on one channel (text, email or
call) for one purpose (care coordination, order updates, marketing or acquisition), where
it came from (a web form, a Meta lead form, a phone call, paper, the patient portal, an
import, a reply to a text, a person on staff), the wording they saw and its version, when,
the evidence (a document or a recording), and which organization they agreed to hear from.
An event is never deleted; revoking one keeps it and says when and how.

The answer adds to the channel consent already on the contact (`ChannelConsent` and the one
"allowed channels" rule, `channel_refusal`); it never replaces it:

- Anything that rule refuses stays refused, with its own words.
- For the purposes messages had before (a message the person asked for, care, marketing) a
  message that rule lets through still goes, unless a person on staff revoked the consent
  for exactly that purpose on that channel. Before the first such event nothing changes.
- Acquisition (contacting a lead about becoming a customer) needs a consent event for
  acquisition on that channel, or the organization's "outbound to people who did not ask"
  switched on after its own legal review. A revocation for acquisition or for every purpose
  (a STOP) always stops it; a Facebook lead is never permission by itself.
- A call with an AI voice, or a recorded call, needs the person's agreement to that too.

Pure rules: no storage, no framework.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.contacts.domain.people import ChannelConsent, Person, phone_digits
from connect.modules.contacts.domain.record import CHANNEL_LABEL, channel_refusal
from connect.platform.common.errors import ConflictError, ValidationError

ConsentChannel = Literal["text", "email", "voice"]
CONSENT_CHANNELS: tuple[ConsentChannel, ...] = get_args(ConsentChannel)
ConsentPurpose = Literal["care_coordination", "order_updates", "marketing", "acquisition"]
CONSENT_PURPOSES: tuple[ConsentPurpose, ...] = get_args(ConsentPurpose)
EventPurpose = Literal["care_coordination", "order_updates", "marketing", "acquisition", "all"]
"""`all` only for a revocation: the person withdrew from every purpose on the channel."""
EVENT_PURPOSES: tuple[EventPurpose, ...] = get_args(EventPurpose)
ConsentAction = Literal["given", "revoked"]
CONSENT_ACTIONS: tuple[ConsentAction, ...] = get_args(ConsentAction)
ConsentSource = Literal[
    "web_form", "meta_lead_form", "phone", "paper", "portal", "import", "text_reply", "staff"
]
CONSENT_SOURCES: tuple[ConsentSource, ...] = get_args(ConsentSource)
RevokedHow = Literal["text_reply", "phone", "email", "paper", "portal", "staff"]
REVOKED_HOW: tuple[RevokedHow, ...] = get_args(RevokedHow)

PURPOSE_LABEL: dict[str, str] = {
    "care_coordination": "Care coordination",
    "order_updates": "Order updates",
    "marketing": "Marketing",
    "acquisition": "Acquisition (becoming a customer)",
    "all": "Every purpose",
}
SOURCE_LABEL: dict[str, str] = {
    "web_form": "Web form",
    "meta_lead_form": "Meta lead form",
    "phone": "Phone",
    "paper": "Paper",
    "portal": "Patient portal",
    "import": "Import",
    "text_reply": "Text reply",
    "staff": "Recorded by staff",
}
HOW_LABEL: dict[str, str] = {
    "text_reply": "text reply (STOP)",
    "phone": "phone",
    "email": "email",
    "paper": "paper",
    "portal": "patient portal",
    "staff": "staff",
}

MESSAGE_PURPOSE: dict[str, str] = {
    "care_coordination": "care",
    "order_updates": "care",
    "marketing": "marketing",
    "acquisition": "marketing",
}
"""The message purpose (`transactional`, `care`, `marketing`) a consent purpose sends as."""
CONSENT_FOR: dict[str, tuple[ConsentPurpose, ...]] = {
    "transactional": (),
    "care": ("care_coordination", "order_updates"),
    "marketing": ("marketing",),
    "care_coordination": ("care_coordination",),
    "order_updates": ("order_updates",),
    "acquisition": ("acquisition",),
}
"""The consent purposes that allow a message of a purpose."""

MAX_WORDING = 4000
MAX_VERSION = 40
MAX_REF = 200
MAX_ORGANIZATION = 200
MAX_NOTE = 500


@dataclass(frozen=True, slots=True)
class ConsentEvent:
    """One time a person agreed to, or withdrew from, contact on one channel for one
    purpose."""

    id: UUID
    tenant_id: UUID
    contact_id: UUID
    channel: ConsentChannel
    purpose: EventPurpose
    action: ConsentAction
    source: ConsentSource
    given_at: datetime
    """When the person agreed or withdrew (not when it was typed in)."""
    recorded_at: datetime
    recorded_by: UUID | None = None
    """The person on staff who recorded it; None for a module (a STOP reply, an import)."""
    wording_text: str = ""
    """The words the person saw or heard."""
    wording_version: str = ""
    evidence_document_id: UUID | None = None
    """The signed form, screenshot or file, kept by `documents`."""
    evidence_recording_ref: str = ""
    """Where the call recording is kept, such as the provider's recording id."""
    organization: str = ""
    """The supplier or organization the person agreed to hear from, as the wording names it."""
    address: str = ""
    """The number or email address it was given for. Sealed where it is stored."""
    ai_disclosure: bool = False
    """For calls: the person was told calls may use an AI (artificial) voice, and agreed."""
    recording_consent: bool = False
    """For calls: the person agreed to calls being recorded."""
    note: str = ""
    module: str = ""
    """The module that recorded it, such as `messaging` for a STOP. Empty for a person."""
    revoked_at: datetime | None = None
    revoked_how: str = ""
    revoked_by: UUID | None = None

    @property
    def active(self) -> bool:
        return self.action == "given" and self.revoked_at is None


@dataclass(frozen=True, slots=True)
class NewConsent:
    """What a person or a module records."""

    channel: str
    purpose: str
    source: str
    given_at: datetime
    action: str = "given"
    wording_text: str = ""
    wording_version: str = ""
    evidence_document_id: UUID | None = None
    evidence_recording_ref: str = ""
    organization: str = ""
    address: str = ""
    ai_disclosure: bool = False
    recording_consent: bool = False
    note: str = ""
    module: str = ""


def _line(value: str, limit: int, what: str) -> str:
    text = " ".join(value.split())
    if len(text) > limit:
        raise ValidationError(f"{what} is at most {limit} characters")
    return text


def clean_consent(
    new: NewConsent,
    *,
    tenant_id: UUID,
    contact_id: UUID,
    event_id: UUID,
    by: UUID | None,
    now: datetime,
) -> ConsentEvent:
    """A consent event from what was typed or sent, checked."""
    if new.channel not in CONSENT_CHANNELS:
        raise ValidationError("the channel is text, email or voice")
    if new.action not in CONSENT_ACTIONS:
        raise ValidationError("a consent is given or revoked")
    if new.purpose not in EVENT_PURPOSES:
        raise ValidationError(
            "the purpose is care_coordination, order_updates, marketing or acquisition"
        )
    if new.purpose == "all" and new.action != "revoked":
        raise ValidationError("consent is given for one purpose at a time")
    if new.source not in CONSENT_SOURCES:
        raise ValidationError("say where the consent came from")
    if new.given_at > now:
        raise ValidationError("a consent cannot be given in the future")
    wording = new.wording_text.strip()
    if len(wording) > MAX_WORDING:
        raise ValidationError(f"the wording is at most {MAX_WORDING} characters")
    version = _line(new.wording_version, MAX_VERSION, "the wording version")
    # Where the person read or heard the words, the words are the proof.
    shown = new.source not in ("text_reply", "staff", "import")
    if new.action == "given" and shown and not wording and not version:
        raise ValidationError("give the wording the person agreed to, or its version")
    if new.channel != "voice" and (new.ai_disclosure or new.recording_consent):
        raise ValidationError("AI voice and recording apply to calls only")
    address = new.address.strip()
    if new.channel in ("text", "voice") and address:
        address = phone_digits(address)
        if len(address) != 10:
            raise ValidationError("give a 10-digit phone number")
    elif new.channel == "email" and address:
        address = address.lower()
        if "@" not in address or len(address) > 254:
            raise ValidationError("give an email address")
    return ConsentEvent(
        id=event_id,
        tenant_id=tenant_id,
        contact_id=contact_id,
        channel=new.channel,
        purpose=new.purpose,
        action=new.action,
        source=new.source,
        given_at=new.given_at,
        recorded_at=now,
        recorded_by=by,
        wording_text=wording,
        wording_version=version,
        evidence_document_id=new.evidence_document_id,
        evidence_recording_ref=_line(new.evidence_recording_ref, MAX_REF, "the recording"),
        organization=_line(new.organization, MAX_ORGANIZATION, "the organization"),
        address=address,
        ai_disclosure=new.ai_disclosure and new.action == "given",
        recording_consent=new.recording_consent and new.action == "given",
        note=_line(new.note, MAX_NOTE, "the note"),
        module=new.module,
    )


def revoke(event: ConsentEvent, *, how: str, by: UUID | None, at: datetime) -> ConsentEvent:
    """Withdraw a consent that was given. It stays on file, with when and how."""
    if event.action != "given":
        raise ConflictError("only a consent that was given can be revoked")
    if event.revoked_at is not None:
        raise ConflictError("this consent was already revoked")
    if how not in REVOKED_HOW:
        raise ValidationError("say how the person withdrew")
    return replace(event, revoked_at=at, revoked_how=how, revoked_by=by)


# ---- the organization's switch -----------------------------------------------------------

OUTBOUND_WORDING_VERSION = "2026-12-06"
OUTBOUND_WORDING = (
    "Our organization has completed its own legal review of calling, texting and emailing "
    "people who did not ask to be contacted, including the TCPA (artificial voice and "
    "written consent), Medicare supplier contact rules (42 CFR 424.57(c)(11)), state law, "
    "HIPAA and the terms of the platforms our leads come from. We are responsible for "
    "that review and for this decision. Connect Answer does not give legal advice."
)
"""What the administrator confirms before outbound contact to people who did not ask is
switched on. A new version is a new confirmation."""


@dataclass(frozen=True, slots=True)
class OutboundSetting:
    """The organization's "outbound to people who did not ask". Off until an administrator
    switches it on and confirms, in the app, that the organization's own legal review is
    done."""

    unasked_outbound: bool = False
    confirmed_by: UUID | None = None
    confirmed_by_email: str = ""
    confirmed_at: datetime | None = None
    wording_version: str = ""
    """The version of `OUTBOUND_WORDING` that was confirmed."""
    updated_by: UUID | None = None
    updated_at: datetime | None = None


def switch_outbound(
    before: OutboundSetting,
    *,
    on: bool,
    confirmed: bool,
    wording_version: str,
    by: UUID,
    email: str,
    at: datetime,
) -> OutboundSetting:
    """Switch it on (with the confirmation of the wording shown) or off. Switching off
    needs no confirmation; who confirmed it last stays on file."""
    if not on:
        return replace(before, unasked_outbound=False, updated_by=by, updated_at=at)
    if not confirmed:
        raise ValidationError(
            "confirm that your organization's own legal review is done before switching this on"
        )
    if wording_version != OUTBOUND_WORDING_VERSION:
        raise ConflictError("the wording changed: read it again and confirm the new version")
    return OutboundSetting(
        unasked_outbound=True,
        confirmed_by=by,
        confirmed_by_email=email.strip()[:254],
        confirmed_at=at,
        wording_version=wording_version,
        updated_by=by,
        updated_at=at,
    )


# ---- the answer --------------------------------------------------------------------------

Rule = Literal[
    "refused",
    "transactional",
    "consent_event",
    "channel_consent",
    "unasked_outbound",
    "revoked",
    "no_consent",
    "call_terms",
]


@dataclass(frozen=True, slots=True)
class ContactVerdict:
    """May we contact this person on this channel for this purpose, and why."""

    allowed: bool
    rule: Rule
    reason: str
    """One plain line: why it may go, or why not."""
    channel: str = ""
    purpose: str = ""
    consent_event_id: UUID | None = None
    """The consent that allows it, when one does."""
    ai_disclosure: bool = False
    """For calls: the person agreed to an AI voice."""
    recording_consent: bool = False
    """For calls: the person agreed to be recorded."""


def _same(channel: str, one: str, other: str) -> bool:
    if channel in ("text", "voice"):
        return phone_digits(one) == phone_digits(other)
    return one.strip().lower() == other.strip().lower()


def _day(at: datetime) -> str:
    return at.strftime("%Y-%m-%d")


def _describe(event: ConsentEvent) -> str:
    parts = [SOURCE_LABEL.get(event.source, event.source).lower()]
    if event.wording_version:
        parts.append(f"wording {event.wording_version}")
    parts.append(_day(event.given_at))
    if event.organization:
        parts.append(f"to hear from {event.organization}")
    return ", ".join(parts)


def _revokes(event: ConsentEvent, purpose: str, *, all_counts: bool) -> bool:
    if event.action != "revoked":
        return False
    return event.purpose == purpose or (all_counts and event.purpose == "all")


def _state(
    events: Sequence[ConsentEvent],
    channel: str,
    purpose: ConsentPurpose,
    address: str,
    *,
    all_counts: bool,
) -> tuple[ConsentEvent | None, datetime | None, str]:
    """The consent in force for one purpose on one channel, else when and how the last one
    was withdrawn (None when there never was one)."""
    mine = [one for one in events if one.channel == channel]
    stops = [one.given_at for one in mine if _revokes(one, purpose, all_counts=all_counts)]
    last_stop = max(stops) if stops else None
    given = sorted(
        (one for one in mine if one.action == "given" and one.purpose == purpose),
        key=lambda one: one.given_at,
        reverse=True,
    )
    for one in given:
        if one.revoked_at is not None:
            continue
        if last_stop is not None and last_stop >= one.given_at:
            continue
        if address and one.address and not _same(channel, address, one.address):
            continue
        return one, None, ""
    withdrawn: list[tuple[datetime, str]] = []
    if last_stop is not None:
        how = next(
            (
                HOW_LABEL.get(one.source, one.source)
                for one in mine
                if _revokes(one, purpose, all_counts=all_counts) and one.given_at == last_stop
            ),
            "",
        )
        withdrawn.append((last_stop, how))
    withdrawn.extend(
        (one.revoked_at, HOW_LABEL.get(one.revoked_how, one.revoked_how))
        for one in given
        # A STOP is followed by the channel consent, which a START turns back on: only for
        # acquisition does it count here.
        if one.revoked_at is not None and (all_counts or one.revoked_how != "text_reply")
    )
    if not withdrawn:
        return None, None, ""
    at, how = max(withdrawn, key=lambda item: item[0])
    return None, at, how


def call_terms(events: Sequence[ConsentEvent]) -> tuple[bool, bool]:
    """Whether the person agreed to an AI voice and to recording on calls: as the newest
    call consent in force says."""
    calls = sorted(
        (one for one in events if one.channel == "voice" and one.active),
        key=lambda one: one.given_at,
        reverse=True,
    )
    newest = calls[0] if calls else None
    return (
        (newest.ai_disclosure, newest.recording_consent) if newest is not None else (False, False)
    )


def consent_verdict(
    person: Person | None,
    consent: ChannelConsent,
    events: Sequence[ConsentEvent],
    setting: OutboundSetting,
    *,
    channel: str,
    purpose: str,
    address: str = "",
    ai_voice: bool = False,
    recorded: bool = False,
) -> ContactVerdict:
    """The one answer. `purpose` is a message purpose (`transactional`, `care`,
    `marketing`) or a consent purpose (`care_coordination`, `order_updates`, `marketing`,
    `acquisition`)."""
    if purpose not in CONSENT_FOR:
        raise ValidationError(
            "the purpose is transactional, care, marketing, care_coordination, "
            "order_updates or acquisition"
        )
    label = CHANNEL_LABEL.get(channel, channel).lower()
    acquisition = purpose == "acquisition"
    sends_as = MESSAGE_PURPOSE.get(purpose, purpose)
    base = channel_refusal(
        person,
        consent,
        purpose="transactional" if acquisition else sends_as,
        channel=channel,
        address=address,
    )
    if base:
        return ContactVerdict(
            allowed=False, rule="refused", reason=base, channel=channel, purpose=purpose
        )
    ai_ok, recording_ok = call_terms(events) if channel == "voice" else (False, False)

    def answer(verdict: ContactVerdict) -> ContactVerdict:
        verdict = replace(verdict, ai_disclosure=ai_ok, recording_consent=recording_ok)
        if not verdict.allowed or channel != "voice":
            return verdict
        if ai_voice and not ai_ok:
            return replace(
                verdict,
                allowed=False,
                rule="call_terms",
                reason="the contact has not agreed to calls with an AI voice",
                consent_event_id=None,
            )
        if recorded and not recording_ok:
            return replace(
                verdict,
                allowed=False,
                rule="call_terms",
                reason="the contact has not agreed to calls being recorded",
                consent_event_id=None,
            )
        return verdict

    if sends_as == "transactional":
        return answer(
            ContactVerdict(
                allowed=True,
                rule="transactional",
                reason="the person asked for this message (a reply or a code), so no consent "
                "to the channel is needed",
                channel=channel,
                purpose=purpose,
            )
        )
    revoked: list[tuple[datetime, str, str]] = []
    for each in CONSENT_FOR[purpose]:
        # A STOP (every purpose) already turned the channel consent off, and a START turns
        # it back on: for the purposes messages had before, the channel consent decides
        # it. For acquisition a STOP stops it for good.
        found, at, how = _state(events, channel, each, address, all_counts=acquisition)
        if found is not None:
            return answer(
                ContactVerdict(
                    allowed=True,
                    rule="consent_event",
                    reason=f"consent to {label} for {PURPOSE_LABEL[each].lower()} "
                    f"({_describe(found)})",
                    channel=channel,
                    purpose=purpose,
                    consent_event_id=found.id,
                )
            )
        if at is not None:
            revoked.append((at, how, each))
    if acquisition:
        if revoked:
            at, how, _ = max(revoked)
            return answer(
                ContactVerdict(
                    allowed=False,
                    rule="revoked",
                    reason=f"the contact withdrew consent to {label} on {_day(at)}"
                    + (f" by {how}" if how else ""),
                    channel=channel,
                    purpose=purpose,
                )
            )
        if setting.unasked_outbound:
            who = setting.confirmed_by_email or "an administrator"
            when = _day(setting.confirmed_at) if setting.confirmed_at else ""
            return answer(
                ContactVerdict(
                    allowed=True,
                    rule="unasked_outbound",
                    reason="no consent on file; outbound to people who did not ask is on "
                    f"(legal review confirmed by {who} on {when}, wording "
                    f"{setting.wording_version})",
                    channel=channel,
                    purpose=purpose,
                )
            )
        return answer(
            ContactVerdict(
                allowed=False,
                rule="no_consent",
                reason=f"there is no consent on file to {label} the contact about becoming a "
                "customer, and outbound to people who did not ask is off",
                channel=channel,
                purpose=purpose,
            )
        )
    if revoked:
        # A person on staff recorded that the person withdrew for this purpose, and no
        # consent for it was given since.
        at, how, which = max(revoked)
        return answer(
            ContactVerdict(
                allowed=False,
                rule="revoked",
                reason=f"the contact withdrew consent to {label} for "
                f"{PURPOSE_LABEL[which].lower()} on {_day(at)}" + (f" by {how}" if how else ""),
                channel=channel,
                purpose=purpose,
            )
        )
    return answer(
        ContactVerdict(
            allowed=True,
            rule="channel_consent",
            reason=f"the contact's consent to {label} on the contact record",
            channel=channel,
            purpose=purpose,
        )
    )
