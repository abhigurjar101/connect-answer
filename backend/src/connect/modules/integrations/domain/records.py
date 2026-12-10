"""Connections, messages in and out, field maps, links to the records a message made, and
the tables of status moves.

A connection is one outside system a client exchanges records with: its name, kind,
direction, whether it is on, settings that are never a secret (a secret is a name in the
secret store), what it asked to be sent and which identifiers match a person.

A message in is received, mapped, applied, needs a person or rejected. A message out is
queued, sent or failed. Every move is a history line with who and why. A message's payload
is plain structured data, sealed where it is stored.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError

ConnectionKind = Literal["health_system", "partner_portal", "lab", "other"]
CONNECTION_KINDS: tuple[ConnectionKind, ...] = get_args(ConnectionKind)
Direction = Literal["in", "out", "both"]
DIRECTIONS: tuple[Direction, ...] = get_args(Direction)
InStatus = Literal["received", "mapped", "applied", "needs_person", "rejected"]
IN_STATUSES: tuple[InStatus, ...] = get_args(InStatus)
OutStatus = Literal["queued", "sent", "failed"]
OUT_STATUSES: tuple[OutStatus, ...] = get_args(OutStatus)
Origin = Literal["person", "system"]
RecordSource = Literal["person", "legacy"]
MessageDirection = Literal["in", "out"]
LinkKind = Literal["contact", "order", "document", "policy", "appointment", "result"]
LINK_KINDS: tuple[LinkKind, ...] = get_args(LinkKind)

IN_MOVES: dict[InStatus, frozenset[InStatus]] = {
    "received": frozenset({"mapped", "needs_person", "rejected"}),
    "mapped": frozenset({"applied", "needs_person", "rejected"}),
    "needs_person": frozenset({"received", "rejected"}),
    "rejected": frozenset({"received"}),
    "applied": frozenset(),
}
"""Code maps and applies; a person retries (back to received), resolves (back to received
with their choice) or rejects with a reason. Applied is the end."""
OUT_MOVES: dict[OutStatus, frozenset[OutStatus]] = {
    "queued": frozenset({"sent", "failed"}),
    "failed": frozenset({"queued"}),
    "sent": frozenset(),
}
"""Code sends; a person sends a failed message again. Sent is the end."""

SUBSCRIPTIONS: tuple[str, ...] = ("order.status", "hl7.adt", "hl7.siu", "hl7.oru", "hl7.dft")
"""What a connection may ask to be sent. `order.status`: a status change of an order the
connection sent in. On an HL7 connection: `hl7.adt` a person added or changed, `hl7.siu` a
booking made, moved, changed or cancelled, `hl7.oru` a result, `hl7.dft` the charges of a
delivered order."""
MATCH_FIELDS: tuple[str, ...] = ("first_name", "last_name", "dob", "phone", "email", "zip")
MATCH_REQUIRED: frozenset[str] = frozenset({"first_name", "last_name", "dob"})
"""A person is matched only when every one of these, and every other agreed identifier, is
the same. Fewer would be a guess."""
DEFAULT_MATCH: tuple[str, ...] = ("first_name", "last_name", "dob")

MAX_NAME = 120
MAX_REASON = 500
MAX_SETTINGS = 40
MAX_SETTING_TEXT = 500
MAX_EXTERNAL_ID = 200
MAX_KIND = 60
_SETTING_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_SECRET_WORDS = (
    "password",
    "passwd",
    "secret",
    "token",
    "apikey",
    "api_key",
    "private",
    "credential",
    "passphrase",
)
_SECRET_REF = re.compile(r"^[a-z0-9][a-z0-9-]{2,126}$")
_KIND = re.compile(r"^[a-z][a-z0-9_.]{0,59}$")
_ADAPTER = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def one_of[T: str](value: object, options: tuple[T, ...], what: str) -> T:
    for option in options:
        if option == value:
            return option
    raise ValidationError(f"{str(value)[:30]} is not {what}")


def clean_text(value: object, *, limit: int, what: str, required: bool = False) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        raise ValidationError(f"{what} is at most {limit} characters")
    if required and not text:
        raise ValidationError(f"give {what}")
    return text


def clean_kind(value: object) -> str:
    text = str(value or "").strip().lower()
    if not _KIND.match(text):
        raise ValidationError(
            "a message kind is lower case letters, digits, _ and ., at most 60 characters"
        )
    return text


def clean_external_id(value: object) -> str:
    text = str(value or "").strip()
    if not text or len(text) > MAX_EXTERNAL_ID or any(ord(c) < 32 for c in text):
        raise ValidationError(f"an external id is 1 to {MAX_EXTERNAL_ID} printable characters")
    return text


def clean_secret_ref(value: object) -> str:
    """The name of a secret in the secret store, never the secret itself."""
    text = str(value or "").strip()
    if text and not _SECRET_REF.match(text):
        raise ValidationError(
            "a secret reference is the secret's name: lower case letters, digits and -"
        )
    return text


def clean_adapter(value: object) -> str:
    text = str(value or "").strip().lower()
    if not _ADAPTER.match(text):
        raise ValidationError("an adapter is named with lower case letters, digits and _")
    return text


def _setting_value(key: str, value: object) -> object:
    if isinstance(value, bool | int | float) or value is None:
        return value
    if isinstance(value, str):
        if len(value) > MAX_SETTING_TEXT:
            raise ValidationError(f"the setting {key} is at most {MAX_SETTING_TEXT} characters")
        return value
    if isinstance(value, list):
        items: list[object] = []
        for item in value:  # pyright: ignore[reportUnknownVariableType]
            if isinstance(item, list | dict):
                raise ValidationError(f"the setting {key} is a list of plain values")
            items.append(_setting_value(key, item))
        if len(items) > 50:
            raise ValidationError(f"the setting {key} has at most 50 values")
        return items
    raise ValidationError(f"the setting {key} is text, a number, true or false or a list")


def clean_settings(settings: Mapping[str, object]) -> dict[str, object]:
    """A connection's settings: plain values under plain names. Anything that looks like a
    secret is refused: it belongs in the secret store, named by `secret_ref`."""
    if len(settings) > MAX_SETTINGS:
        raise ValidationError(f"at most {MAX_SETTINGS} settings")
    cleaned: dict[str, object] = {}
    for key, value in settings.items():
        if not _SETTING_KEY.match(key):
            raise ValidationError("a setting is named with lower case letters, digits and _")
        if any(word in key for word in _SECRET_WORDS):
            raise ValidationError(
                f"the setting {key} looks like a secret: keep it in the secret store and"
                " give its name as the secret reference"
            )
        cleaned[key] = _setting_value(key, value)
    return cleaned


def clean_subscriptions(values: Sequence[str]) -> tuple[str, ...]:
    found = tuple(
        dict.fromkeys(
            one_of(v, SUBSCRIPTIONS, "something a connection can ask for") for v in values
        )
    )
    return found


def clean_match_on(values: Sequence[str]) -> tuple[str, ...]:
    found = tuple(dict.fromkeys(one_of(v, MATCH_FIELDS, "an identifier") for v in values))
    missing = MATCH_REQUIRED - set(found)
    if missing:
        raise ValidationError(
            "a person is matched on first name, last name and birth date at least"
        )
    return found


@dataclass(frozen=True, slots=True)
class Connection:
    id: UUID
    tenant_id: UUID
    name: str
    kind: ConnectionKind
    direction: Direction
    created_at: datetime
    updated_at: datetime
    active: bool = False
    """Off until a person turns it on."""
    adapter: str = "fake"
    """Which adapter reaches the outside system: `hl7` (HL7 version 2 over MLLP or HTTPS),
    or `fake`, on a developer's machine only."""
    settings: Mapping[str, Any] = field(default_factory=dict[str, Any])
    """Never a secret."""
    secret_ref: str = ""
    """The name of the secret-store entry the adapter reads, never the secret."""
    subscriptions: tuple[str, ...] = ()
    match_on: tuple[str, ...] = DEFAULT_MATCH
    cursor: str = ""
    """Where the next receive starts."""
    received_at: datetime | None = None
    last_error: str = ""
    created_by: UUID | None = None
    updated_by: UUID | None = None
    source: RecordSource = "person"
    legacy_id: str | None = None

    @property
    def inbound(self) -> bool:
        return self.direction in ("in", "both")

    @property
    def outbound(self) -> bool:
        return self.direction in ("out", "both")


@dataclass(frozen=True, slots=True)
class InboundMessage:
    id: UUID
    tenant_id: UUID
    connection_id: UUID
    kind: str
    external_id: str
    payload: Mapping[str, Any]
    """Sealed where it is stored."""
    status: InStatus
    sent_at: datetime
    """When the outside system sent it."""
    received_at: datetime
    updated_at: datetime
    status_reason: str = ""
    map_version: int = 0
    records: Mapping[str, str] = field(default_factory=dict[str, str])
    """What applying it made or matched: `contact`, `order`, `document`, `policy` to ids."""
    resolved_contact_id: UUID | None = None
    """A person's choice of the contact, when they resolved it."""
    create_contact: bool = False
    """A person's choice to add a new contact, when they resolved it."""
    work_item_id: UUID | None = None
    attempts: int = 0
    ack_code: str = ""
    """For an HL7 message: the acknowledgement the client sent back (`AA`, `AE`, `AR`)."""


@dataclass(frozen=True, slots=True)
class OutboundMessage:
    id: UUID
    tenant_id: UUID
    connection_id: UUID
    kind: str
    external_id: str
    payload: Mapping[str, Any]
    """Sealed where it is stored."""
    status: OutStatus
    created_at: datetime
    updated_at: datetime
    next_attempt_at: datetime
    record_type: str = ""
    record_id: UUID | None = None
    status_reason: str = ""
    attempts: int = 0
    last_attempt_at: datetime | None = None
    last_error: str = ""
    partner_reference: str = ""
    sent_at: datetime | None = None
    ack_code: str = ""
    """For an HL7 message: the partner's last acknowledgement (`AA`, `AE`, `AR`)."""


@dataclass(frozen=True, slots=True)
class MessageMove:
    id: UUID
    tenant_id: UUID
    message_id: UUID
    direction: MessageDirection
    from_status: str | None
    to_status: str
    at: datetime
    origin: Origin = "system"
    by_user: UUID | None = None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Link:
    """A record a connection's message made or matched, by the outside system's id."""

    tenant_id: UUID
    connection_id: UUID
    kind: LinkKind
    external_id: str
    record_id: UUID
    created_at: datetime


def in_status_of(value: str) -> InStatus:
    return one_of(value, IN_STATUSES, "a message status")


def out_status_of(value: str) -> OutStatus:
    return one_of(value, OUT_STATUSES, "a message status")


def _check_move(
    current: str, to: str, allowed: frozenset[str], reason: str, *, needs_reason: bool
) -> str:
    if to == current:
        raise ConflictError(f"the message is already {to.replace('_', ' ')}")
    if to not in allowed:
        raise ConflictError(
            f"a message that is {current.replace('_', ' ')} cannot become {to.replace('_', ' ')}"
        )
    cleaned = clean_text(reason, limit=MAX_REASON, what="a reason")
    if needs_reason and not cleaned:
        raise ValidationError("say why")
    return cleaned


def check_in_move(current: InStatus, to: InStatus, reason: str, *, origin: Origin) -> str:
    return _check_move(
        current,
        to,
        IN_MOVES[current],
        reason,
        needs_reason=to == "rejected" and origin == "person",
    )


def check_out_move(current: OutStatus, to: OutStatus, reason: str) -> str:
    return _check_move(current, to, OUT_MOVES[current], reason, needs_reason=False)
