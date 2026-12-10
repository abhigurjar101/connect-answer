"""The recipient check before patient data leaves (check catalog `s4.verify_recipient_before_phi`).

One policy for every outbound channel that can carry protected health information: email
(a message or a document), fax, text and a portal share. A recipient is verified when it is

- `directory`: the number, address or place the organization's directory holds,
- `on_file`: the contact's own address on file (the one their consent was given for, or the
  one on their record),
- `confirmed`: a person of the organization confirmed this very address for this channel.

Any other recipient is not verified. While the organization's switch is off (every
organization starts with it off) nothing changes: the send goes as it does today. With the
switch on, a send carrying patient data to a recipient that is not verified does not go; it
waits for a person, who confirms the recipient (then sends again) or corrects it.

Addresses are compared as messaging fingerprints them: the digits of a number, a lower-case
email; a portal recipient is the directory place's id.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.modules.messaging.domain.messages import phone_digits
from connect.platform.common.errors import ValidationError

RecipientChannel = Literal["email", "fax", "text", "portal"]
RECIPIENT_CHANNELS: tuple[RecipientChannel, ...] = get_args(RecipientChannel)
CHANNEL_LABEL: dict[str, str] = {
    "email": "Email",
    "fax": "Fax",
    "text": "Text",
    "portal": "Portal share",
}
VerifiedBy = Literal["directory", "on_file", "confirmed", ""]
VERIFIED_LABEL: dict[str, str] = {
    "directory": "In the directory",
    "on_file": "On file for the contact",
    "confirmed": "Confirmed by a person",
    "": "Not verified",
}

PREVIEW_DAYS = 30
"""How far back the preview looks at what was sent."""
MAX_PREVIEW = 500
"""The most sends a preview reads."""
MAX_LISTED = 50
"""The most sends a preview lists one by one."""
WAIT_KIND = "recipient_not_verified"
"""The kind of the "Needs you" item a send that waits raises."""


def recipient_address(channel: str, address: str) -> str:
    """The address as it is compared: digits of a number, a lower-case email, a place id."""
    if channel in ("fax", "text", "voice"):
        return phone_digits(address)
    return address.strip().lower()


def same_recipient(channel: str, one: str, other: str) -> bool:
    first, second = recipient_address(channel, one), recipient_address(channel, other)
    return bool(first) and first == second


def check_channel(channel: str) -> RecipientChannel:
    if channel not in RECIPIENT_CHANNELS:
        raise ValidationError("the recipient check covers email, fax, text and portal shares")
    return channel  # type: ignore[return-value]


@dataclass(frozen=True, slots=True)
class RecipientFacts:
    """What is known about one recipient of one send."""

    channel: RecipientChannel
    address: str
    on_file: tuple[str, ...] = ()
    """The contact's own addresses on file for this channel."""
    in_directory: bool = False
    confirmed: bool = False


def verified_by(facts: RecipientFacts) -> VerifiedBy:
    """Why the recipient is verified, or "" when it is not. The directory first, then the
    contact's file, then a person's confirmation."""
    if not recipient_address(facts.channel, facts.address):
        return ""
    if facts.in_directory:
        return "directory"
    if any(same_recipient(facts.channel, facts.address, known) for known in facts.on_file):
        return "on_file"
    if facts.confirmed:
        return "confirmed"
    return ""


@dataclass(frozen=True, slots=True)
class RecipientSwitch:
    """The organization's switch. Off (today's behavior) until an administrator switches it
    on after seeing the preview."""

    tenant_id: UUID
    on: bool = False
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class Verdict:
    channel: RecipientChannel
    verified_by: VerifiedBy
    waits: bool
    """True only when the switch is on, the send carries patient data and the recipient is
    not verified."""
    why: str = ""


def decide(switch_on: bool, carries_phi: bool, facts: RecipientFacts) -> Verdict:
    """Whether the send goes or waits for a person."""
    by = verified_by(facts)
    if by:
        return Verdict(facts.channel, by, False, VERIFIED_LABEL[by])
    if not carries_phi:
        return Verdict(facts.channel, "", False, "carries no patient data")
    if not switch_on:
        return Verdict(facts.channel, "", False, "recipient check is off: sent as before")
    return Verdict(
        facts.channel,
        "",
        True,
        f"{CHANNEL_LABEL[facts.channel]} to a recipient not in the directory, not on file and "
        "not confirmed by a person: waits for a person to confirm the recipient",
    )


def masked(channel: str, address: str) -> str:
    """The recipient shown on a preview or a "Needs you" item without the whole address: the
    last four digits of a number, the first letter and the domain of an email."""
    if channel in ("fax", "text", "voice"):
        digits = phone_digits(address)
        return f"***-***-{digits[-4:]}" if len(digits) >= 4 else "***"
    if channel == "email":
        local, _, domain = address.strip().partition("@")
        return f"{local[:1]}***@{domain}" if domain else "***"
    return address.strip()[:40]


# ---- the preview ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SentRecipient:
    """One send seen by the preview, from any module, with no words."""

    ref: str
    """The message, document history entry or share id."""
    channel: RecipientChannel
    module: str
    at: datetime
    status: str
    address: str
    contact_id: UUID | None = None
    record_type: str = ""
    record_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class PreviewSend:
    ref: str
    channel: RecipientChannel
    module: str
    at: datetime
    status: str
    recipient: str
    """Masked."""
    record_type: str = ""
    record_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class RecipientPreview:
    since: datetime
    looked_at: int
    would_wait: int
    by_channel: dict[str, int]
    sends: tuple[PreviewSend, ...]
    words: str


def preview_since(now: datetime, days: int = PREVIEW_DAYS) -> datetime:
    return now - timedelta(days=max(1, min(days, 90)))


def preview(
    since: datetime,
    looked: Sequence[tuple[SentRecipient, VerifiedBy]],
) -> RecipientPreview:
    """What switching the check on would have done to these sends: "these N sends would now
    wait for a person". Nothing is changed."""
    waiting = [sent for sent, by in looked if not by]
    counts = {channel: 0 for channel in RECIPIENT_CHANNELS}
    for sent in waiting:
        counts[sent.channel] += 1
    count = len(waiting)
    plural = "s" if count != 1 else ""
    words = f"{count} send{plural} since {since:%B} {since.day} would now wait for a person."
    return RecipientPreview(
        since=since,
        looked_at=len(looked),
        would_wait=count,
        by_channel=counts,
        sends=tuple(
            PreviewSend(
                ref=sent.ref,
                channel=sent.channel,
                module=sent.module,
                at=sent.at,
                status=sent.status,
                recipient=masked(sent.channel, sent.address),
                record_type=sent.record_type,
                record_id=sent.record_id,
            )
            for sent in sorted(waiting, key=lambda s: s.at, reverse=True)[:MAX_LISTED]
        ),
        words=words,
    )


def check_switch_on(on: bool, previewed: int | None) -> None:
    """Switching on needs the preview first, like the other safety switches."""
    if on and previewed is None:
        raise ValidationError("see the preview before switching the recipient check on")


def unique_addresses(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(v for v in values if v))
