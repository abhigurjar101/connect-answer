"""Messages on a stage change, and the problems a running workflow ran into.

A stage rule says: when a record of a kind enters a stage, prepare a message. A text or an
email goes to the record's contact through messaging; a note is written on the record.
The rule's own words are used, or, when it has none, the organization's template for
workflow messages on that channel.

A prepared message waits for a person by default. A rule may say "send automatically";
that is off unless a person who approves workflows turns it on, and the rule then names
who did. A person may change the words before sending, or turn the message down with a
reason. Nothing is sent twice: a message leaves its waiting state once.

A problem is something a running workflow could not do on its own: a timed move refused
by the owner's checks, or a stage message that could not go. Problems are only ever added.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

Channel = Literal["text", "email", "note"]
CHANNELS: tuple[Channel, ...] = get_args(Channel)
CHANNEL_WORDS: Mapping[Channel, str] = {"text": "a text", "email": "an email", "note": "a note"}

MessageStatus = Literal["waiting", "queued", "sent", "not_sent", "turned_down"]
"""waiting: for a person to approve. queued: approved by its rule, to be sent by the
workflow worker. sent: handed to messaging (or the note written). not_sent: messaging
refused or failed, with the problem. turned_down: a person said no."""
MESSAGE_STATUSES: tuple[MessageStatus, ...] = get_args(MessageStatus)
OPEN_STATUSES: tuple[MessageStatus, ...] = ("waiting", "queued")

RuleAction = Literal["created", "changed", "automatic_on", "automatic_off", "switched_off"]
RULE_ACTIONS: tuple[RuleAction, ...] = get_args(RuleAction)

ProblemKind = Literal["timer_refused", "message_not_sent"]
PROBLEM_KINDS: tuple[ProblemKind, ...] = get_args(ProblemKind)

MAX_RULE_NAME = 120
MAX_BODY = 1500
MAX_PROBLEM = 300
FIELDS: tuple[str, ...] = ("stage", "record", "previous_stage")
"""The merge fields a stage message may use. None names a person or a health detail."""
_FIELD = re.compile(r"\{([a-z_]+)\}")


@dataclass(frozen=True, slots=True)
class StageRule:
    id: UUID
    tenant_id: UUID
    record_type: str
    stage: str
    channel: Channel
    name: str
    body: str
    """The rule's own words. Empty: the organization's template for the channel."""
    send_automatically: bool
    active: bool
    created_at: datetime
    created_by: UUID
    updated_at: datetime
    updated_by: UUID
    automatic_by: UUID | None = None
    """The person who turned on "send automatically"; a note sent automatically is
    written in their name."""


@dataclass(frozen=True, slots=True)
class RuleLine:
    """One change to a rule. Only ever added."""

    id: UUID
    tenant_id: UUID
    rule_id: UUID
    at: datetime
    action: RuleAction
    by_user: UUID
    note: str = ""


@dataclass(frozen=True, slots=True)
class StageMessage:
    id: UUID
    tenant_id: UUID
    rule_id: UUID
    instance_id: UUID
    record_type: str
    record_id: UUID
    to_stage: str
    channel: Channel
    body: str
    """The words prepared when the record entered the stage, filled in."""
    status: MessageStatus
    automatic: bool
    prepared_at: datetime
    from_stage: str | None = None
    decided_by: UUID | None = None
    decided_at: datetime | None = None
    sent_at: datetime | None = None
    problem: str = ""
    """Why it was not sent, or why a person turned it down."""
    message_id: UUID | None = None
    """The message messaging keeps, for a text or an email; the note, for a note."""


@dataclass(frozen=True, slots=True)
class Problem:
    id: UUID
    tenant_id: UUID
    instance_id: UUID
    at: datetime
    kind: ProblemKind
    detail: str


@dataclass(frozen=True, slots=True)
class Sent:
    """What sending a stage message came to."""

    sent: bool
    message_id: UUID | None = None
    problem: str = ""


def channel_of(value: object) -> Channel:
    for option in CHANNELS:
        if option == value:
            return option
    raise ValidationError(f"{value} is not a text, an email or a note")


def status_of(value: object) -> MessageStatus:
    for option in MESSAGE_STATUSES:
        if option == value:
            return option
    raise ValidationError(f"{value} is not a state of a stage message")


def rule_action_of(value: object) -> RuleAction:
    for option in RULE_ACTIONS:
        if option == value:
            return option
    raise ValidationError(f"{value} is not a change to a rule")


def problem_kind_of(value: object) -> ProblemKind:
    for option in PROBLEM_KINDS:
        if option == value:
            return option
    raise ValidationError(f"{value} is not a kind of problem")


def clean_body(value: object) -> str:
    """The words of a rule or a message: at most `MAX_BODY` characters, and only the merge
    fields a stage message may use."""
    text = str(value or "").strip()
    if len(text) > MAX_BODY:
        raise ValidationError(f"a message can be at most {MAX_BODY} characters")
    unknown = [name for name in _FIELD.findall(text) if name not in FIELDS]
    if unknown:
        allowed = ", ".join("{" + name + "}" for name in FIELDS)
        raise ValidationError(
            f"{{{unknown[0][:30]}}} cannot be used in a stage message; use {allowed}"
        )
    return text


def clean_rule_name(value: object, fallback: str) -> str:
    name = " ".join(str(value or "").split()) or fallback
    if len(name) > MAX_RULE_NAME:
        raise ValidationError(f"a rule's name can be at most {MAX_RULE_NAME} characters")
    return name


def fill(body: str, values: Mapping[str, str]) -> str:
    """The words with the merge fields filled in. An unknown field is left as written."""
    return _FIELD.sub(lambda match: values.get(match.group(1), match.group(0)), body)


def clean_problem(value: object) -> str:
    return " ".join(str(value or "").split())[:MAX_PROBLEM]
