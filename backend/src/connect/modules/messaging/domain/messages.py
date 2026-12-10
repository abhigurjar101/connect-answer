"""A message, the history of its attempts, and the rules that decide whether it may go now.

A message is kept for every text, email, fax or letter a module sent, tried to send or will
send, and for every one that came in. Its words are kept only when the sender asks for it
(so it can be sent later or again), sealed; its address is sealed too, with a keyed
fingerprint to match a reply. Neither is ever logged.

Before a message leaves, the consent gate asks: is the contact on file, active, not merged
into another record, not marked do-not-contact, and did they agree to this channel at this
address? A transactional message (a reply the person asked for) may go without channel
consent, but never to someone marked do-not-contact. Care and marketing texts and calls
also wait out the client's quiet hours, in the contact's time zone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from connect.modules.messaging.domain.templates import Purpose
from connect.platform.common.errors import ValidationError

Channel = Literal["text", "email", "fax", "portal", "voice"]
CHANNELS: tuple[Channel, ...] = ("text", "email", "fax", "portal", "voice")
GATED: tuple[Channel, ...] = ("text", "email", "voice")
"""The channels that reach a contact, and so pass the consent gate. Fax and the portal go
to a professional or a payer."""
Direction = Literal["out", "in"]
Status = Literal[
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
    "received",
]
STATUSES: tuple[Status, ...] = (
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
    "received",
)
SENDING: tuple[Status, ...] = ("queued", "sent", "delivered")
"""The provider took it."""
Source = Literal["person", "intake", "legacy", "messaging"]

DEFAULT_TIME_ZONE = "America/New_York"
REPLY_DAYS = 14
"""How long a question waits for its answer, by default."""


@dataclass(frozen=True, slots=True)
class Message:
    """One message, out or in."""

    id: UUID
    tenant_id: UUID
    channel: Channel
    status: Status
    created_at: datetime
    direction: Direction = "out"
    record_type: str = ""
    """What the message is about, such as `intake_case`. Empty for none."""
    record_id: UUID | None = None
    contact_id: UUID | None = None
    """The contact it went to or came from. No key: contacts keeps them."""
    address: str = ""
    """The number or email address used. Sealed where it is stored."""
    audience: str = "patient"
    purpose: Purpose = "care"
    module: str = ""
    """The module that sent it, such as `intake`."""
    employee: str = ""
    """The AI employee (or its team member) that sent it, if one did."""
    template_key: str = ""
    template_version: int = 0
    """0 for the built-in wording."""
    not_before: datetime | None = None
    """For a message waiting to go: when it may go."""
    sent_at: datetime | None = None
    provider_ref: str = ""
    attempt: int = 0
    """0 for the first message, then 1, 2... for reminders."""
    final: bool = False
    """For a reminder: the last one."""
    key: str = ""
    """The key of the outside write, so a message is never sent twice."""
    sent_by: UUID | None = None
    """The person who chose to send it, or None for a module."""
    problem: str = ""
    """Why it did not go, or what went wrong."""
    body: str = ""
    """The words, when they are kept. Sealed where they are stored."""
    source: Source = "intake"
    legacy_id: str | None = None
    """The message's id in the existing product. Never shown in a browser."""
    asks: str = ""
    """For a message out that asks a question: what it asks, in the words of the module
    that sent it (resupply's `ask`). A reply to it goes to that module. Empty for none."""
    reply_until: datetime | None = None
    """The last moment a reply still answers the question."""
    answered_by: UUID | None = None
    """The reply that answered the question. A later reply answers nothing."""
    answer_of: UUID | None = None
    """For a reply: the question it answered."""
    routed_to: str = ""
    """For a reply: the module it was passed to."""
    allowed_why: str = ""
    """For a message the consent gate let through: which consent or rule allowed it, in one
    line. Empty for one refused, for one that came in and for every message kept before
    this was recorded."""
    consent_purpose: str = ""
    """What the sender asked of contact permission beyond the purpose (see `Outgoing`), so
    a message sent again or after the quiet hours asks the same."""
    ai_voice: bool = False
    recorded: bool = False

    @property
    def waiting(self) -> bool:
        """A question still waiting for its answer."""
        return bool(self.asks) and self.answered_by is None


@dataclass(frozen=True, slots=True)
class Attempt:
    """One step in a message's life: each status it took, with the provider's reference and
    the reason."""

    id: UUID
    tenant_id: UUID
    message_id: UUID
    at: datetime
    status: Status
    provider_ref: str = ""
    problem: str = ""
    by: UUID | None = None


@dataclass(frozen=True, slots=True)
class Outgoing:
    """A message to send now, through `MessagingService.send`."""

    tenant_id: UUID
    channel: Channel
    contact_id: UUID | None
    address: str
    body: str
    purpose: Purpose
    module: str
    idempotency_key: str
    record_type: str = ""
    record_id: UUID | None = None
    template_key: str = ""
    template_version: int = 0
    audience: str = "patient"
    employee: str = ""
    sent_by: UUID | None = None
    message_id: UUID | None = None
    """The message already on file to settle, such as one that was scheduled. None adds a
    new one."""
    key: str = ""
    attempt: int = 0
    final: bool = False
    keep_words: bool = True
    """Keep the words, sealed, so messaging can send it after the quiet hours or again.
    False when the sending module writes them again itself (Intake does: it keeps no
    words)."""
    asks: str = ""
    """The question this message asks, in the sending module's words, so a reply to it is
    passed back to that module. Empty for a message that asks nothing."""
    reply_days: int = REPLY_DAYS
    """How long a reply still answers the question, in days."""
    consent_purpose: str = ""
    """The contact-permission purpose the sender asks for (`care_coordination`,
    `order_updates`, `marketing`, `acquisition`). Empty asks only what the message's
    `purpose` asked before; `acquisition` needs a consent for it or the organization's
    "outbound to people who did not ask"."""
    ai_voice: bool = False
    """For a call: it uses an AI (artificial) voice, so the person must have agreed to it."""
    recorded: bool = False
    """For a call: it is recorded, so the person must have agreed to it."""
    carries_phi: bool = True
    """Whether the words may carry patient data, so the recipient check applies (when the
    organization switched it on). A sender marks False only for words with none."""


@dataclass(frozen=True, slots=True)
class GateAnswer:
    """The consent gate's answer for one message: why it may not go, else why it may."""

    refusal: str
    why: str = ""


def fallback_why(purpose: Purpose, channel: str) -> str:
    """Why a message went, when only messaging's own copy of the consent check ran."""
    if purpose == "transactional":
        return (
            "the person asked for this message (a reply or a code), so no consent to the "
            "channel is needed"
        )
    return f"the contact's consent to {_VERB.get(channel, channel)} on the contact record"


MAX_ASKS = 120


def clean_asks(value: str) -> str:
    text = value.strip()
    if len(text) > MAX_ASKS or (text and not re.fullmatch(r"[A-Za-z0-9_:.\-]+", text)):
        raise ValidationError("what a message asks is letters, digits, _ : . and -")
    return text


@dataclass(frozen=True, slots=True)
class ReplyAnswer:
    """What the module that asked a question did with the reply."""

    handled: bool
    """It took the reply as the answer."""
    reply: str = ""
    """The words to text back (a thank you, the next question). Empty for none."""
    asks: str = ""
    """When the words texted back ask a further question: what it asks."""
    template_key: str = ""
    note: str = ""
    """Kept on the reply, for the person who reads it. No words of the reply."""


@dataclass(frozen=True, slots=True)
class Reach:
    """What contacts says about reaching one person."""

    found: bool
    active: bool = True
    merged: bool = False
    do_not_contact: bool = False
    text: bool = False
    email: bool = False
    call: bool = False
    phone: str = ""
    """The number the text consent was given for."""
    email_address: str = ""
    time_zone: str = ""
    phone_on_file: str = ""
    """The contact's own mobile (else phone), for a message the person asked for."""
    email_on_file: str = ""


def phone_digits(value: str) -> str:
    digits = "".join(character for character in value if character.isdigit())
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits


def same_address(channel: str, one: str, other: str) -> bool:
    if channel in ("text", "voice"):
        return bool(phone_digits(one)) and phone_digits(one) == phone_digits(other)
    return bool(one.strip()) and one.strip().lower() == other.strip().lower()


def normal_address(channel: str, address: str) -> str:
    """The address as it is fingerprinted: digits of a number, a lower-case email."""
    if channel in ("text", "voice"):
        return phone_digits(address)
    return address.strip().lower()


_VERB = {"text": "text", "email": "email", "voice": "call"}


def refusal(purpose: Purpose, channel: str, address: str, reach: Reach) -> str:
    """Why this message may not go to this contact, or "" when it may."""
    if channel not in GATED:
        return f"{channel} is not sent to a contact"
    if not reach.found:
        return "the contact is not on file"
    if reach.merged:
        return "the contact was merged into another record"
    if not reach.active:
        return "the contact is inactive"
    if reach.do_not_contact:
        return "the contact is marked do not contact"
    if purpose == "transactional":
        return ""
    agreed, consented_at = {
        "text": (reach.text, reach.phone),
        "email": (reach.email, reach.email_address),
        "voice": (reach.call, reach.phone),
    }[channel]
    verb = _VERB[channel]
    if not agreed:
        return f"there is no consent on file to {verb} the contact"
    if consented_at and not same_address(channel, address, consented_at):
        return f"there is no consent on file to {verb} the contact at this address"
    return ""


# ---- quiet hours -------------------------------------------------------------------------

_CLOCK = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


@dataclass(frozen=True, slots=True)
class QuietHours:
    """When no care or marketing text or call goes, in the contact's own time zone: from
    `start` to `end`, across midnight when `start` is later. The default is 21:00 to
    08:00."""

    start: str = "21:00"
    end: str = "08:00"
    keyword_replies: bool = False
    """Answer STOP, START and HELP with the client's own wording. Off by default: the text
    provider answers them itself unless the client turned its own answers off there."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def clock(text: str) -> time:
    found = _CLOCK.match(text.strip())
    if found is None:
        raise ValidationError("give the quiet hours as HH:MM, such as 21:00")
    return time(int(found[1]), int(found[2]))


def clean_quiet_hours(start: str, end: str) -> tuple[str, str]:
    begins, ends = clock(start), clock(end)
    if begins == ends:
        raise ValidationError("the quiet hours must start and end at different times")
    return begins.strftime("%H:%M"), ends.strftime("%H:%M")


def zone(name: str) -> ZoneInfo:
    """The time zone, or the default one for a name that is not a time zone."""
    try:
        return ZoneInfo(name or DEFAULT_TIME_ZONE)
    except ZoneInfoNotFoundError, ValueError:
        return ZoneInfo(DEFAULT_TIME_ZONE)


def quiet_applies(purpose: Purpose, channel: str) -> bool:
    return purpose in ("care", "marketing") and channel in ("text", "voice")


def quiet_until(now: datetime, hours: QuietHours, time_zone: str) -> datetime | None:
    """None when `now` is outside the quiet hours. Otherwise when they end, in UTC. They
    start on the minute and end before the minute: 21:00 to 08:00 holds a message at 21:00
    and at 07:59, not at 08:00."""
    where = zone(time_zone)
    local = now.astimezone(where)
    begins, ends = clock(hours.start), clock(hours.end)
    at = local.time()
    if begins < ends:
        quiet = begins <= at < ends
        day = local.date()
    else:
        quiet = at >= begins or at < ends
        day = local.date() + timedelta(days=1) if at >= begins else local.date()
    if not quiet:
        return None
    return datetime.combine(day, ends, tzinfo=where).astimezone(UTC)


# ---- keywords in a reply -----------------------------------------------------------------

Keyword = Literal["stop", "start", "help"]
ALWAYS_STOP = frozenset({"stop", "cancel", "end", "quit", "revoke", "optout"})
"""Carriers' opt-out words, which turn text consent off whatever a client's words are."""
DEFAULT_STOP_WORDS = "dnd,stop,stopall,unsubscribe"
DEFAULT_START_WORDS = "hello,hi,start,subscribe,unstop"
_HELP = frozenset({"help", "info"})


def _words(text: str) -> frozenset[str]:
    return frozenset(item.strip().lower() for item in text.split(",") if item.strip())


@dataclass(frozen=True, slots=True)
class Keywords:
    """The whole-reply words that turn a number's text consent off or on."""

    stop: frozenset[str]
    start: frozenset[str]

    @classmethod
    def of(cls, *, stop: str, start: str) -> Keywords:
        stops = _words(stop) | ALWAYS_STOP
        # A word in both lists stops: never turn consent on by mistake.
        return cls(stop=stops, start=_words(start) - stops)


DEFAULT_KEYWORDS = Keywords.of(stop=DEFAULT_STOP_WORDS, start=DEFAULT_START_WORDS)


def keyword(text: str, words: Keywords = DEFAULT_KEYWORDS) -> Keyword | None:
    """The keyword a reply is, or None. The whole reply must be the word, in any case,
    with spaces and a full stop around it ignored."""
    word = text.strip().strip(".!").strip().lower()
    if word in words.stop:
        return "stop"
    if word in words.start:
        return "start"
    if word in _HELP:
        return "help"
    return None


def clean_record_type(value: str) -> str:
    text = value.strip()
    if text and not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", text):
        raise ValidationError("a record type is lower case letters, digits and _")
    return text
