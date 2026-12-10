"""The resupply AI employee: settings, contact attempts, what it noted, the order key and
the funnel. Pure code, no model.

The employee works on top of resupply's own programs, enrolments and cycles; it changes
none of their rules. What it adds:

- **How much it does alone**, as with Intake and Alex: in Shadow it works out each ask and
  sends nothing; in Suggest each ask waits for a person; in Automatic it sends what the
  contact permission (`may_contact`) allows. New organizations start in Shadow.
- **Outbound is off** until the organization switches it on and confirms, in the app, that
  its own review is done; who and when are kept. Off, the employee sends nothing at any
  level.
- **Why allowed**: every attempt keeps the contact permission's one-line reason, and the
  consent that allowed it when one did.
- **One order per patient, period and items**: the key of a reorder is the contact, the
  month it is due and its item codes, kept once.
- **Events** for Connect Intelligence (ids and codes only): due, contacted, confirmed,
  declined and no answer.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

EMPLOYEE_KEY = "resupply"
"""The employee's key in the AI employee list (`plans/domain/employees.py`) and its plan
key in billing."""

Autonomy = Literal["shadow", "suggest", "automatic"]
AUTONOMIES: tuple[Autonomy, ...] = get_args(Autonomy)
AUTONOMY_LABEL: dict[Autonomy, str] = {
    "shadow": "Shadow: works out each ask, sends nothing",
    "suggest": "Suggest: a person approves each ask",
    "automatic": "Automatic: asks when the contact permission allows",
}
NEW_ORGANIZATION_LEVEL: Autonomy = "shadow"

Channel = Literal["text", "email", "voice"]
CHANNELS: tuple[Channel, ...] = get_args(Channel)
CONSENT_PURPOSE = "care_coordination"
"""The contact-permission purpose a resupply ask is for."""

AttemptState = Literal["shadow", "waiting_approval", "sent", "blocked", "rejected"]
ATTEMPT_STATES: tuple[AttemptState, ...] = get_args(AttemptState)
ATTEMPT_LABEL: dict[AttemptState, str] = {
    "shadow": "Worked out, not sent (Shadow or outbound off)",
    "waiting_approval": "Waiting for a person to approve",
    "sent": "Sent",
    "blocked": "Not allowed by the contact permission",
    "rejected": "A person said not to send",
}

EventKind = Literal[
    "due",
    "contacted",
    "confirmed",
    "declined",
    "no_answer",
    "not_now",
    "ordered",
    "handed_off",
    "duplicate",
]
EVENT_KINDS: tuple[EventKind, ...] = get_args(EventKind)
INTELLIGENCE_KINDS: frozenset[EventKind] = frozenset(
    {"due", "contacted", "confirmed", "declined", "no_answer"}
)
"""What is also sent to Connect Intelligence."""
EVENT_LABEL: dict[EventKind, str] = {
    "due": "Supplies due",
    "contacted": "Patient contacted",
    "confirmed": "Patient confirmed",
    "declined": "Patient declined",
    "no_answer": "No answer",
    "not_now": "Not now",
    "ordered": "Reorder made",
    "handed_off": "Handed to a person",
    "duplicate": "Duplicate reorder stopped",
}

HANDOFF = "resupply_employee_handoff"
"""The kind of "Needs you" item the employee raises when something is unclear."""
APPROVAL = "resupply_employee_approval"
"""The kind of "Needs you" item for an ask waiting for a person (Suggest)."""
DUPLICATE = "resupply_employee_duplicate"
"""The kind of "Needs you" item for a reorder that would repeat one already made."""

MAX_REASON = 300
MAX_ROLE = 60


def autonomy_of(value: str) -> Autonomy:
    for level in AUTONOMIES:
        if level == value:
            return level
    raise ValidationError(f"{value[:20]} is not a level")


def channels_of(values: Sequence[str]) -> tuple[Channel, ...]:
    found: list[Channel] = []
    for value in values:
        channel: Channel | None = None
        for known in CHANNELS:
            if known == value:
                channel = known
        if channel is None:
            raise ValidationError(f"{value[:20]} is not a channel")
        if channel not in found:
            found.append(channel)
    if not found:
        raise ValidationError("choose at least one channel")
    return tuple(found)


def attempt_state_of(value: str) -> AttemptState:
    for state in ATTEMPT_STATES:
        if state == value:
            return state
    return "blocked"


def event_kind_of(value: str) -> EventKind:
    for kind in EVENT_KINDS:
        if kind == value:
            return kind
    raise ValidationError(f"{value[:20]} is not an event")


def clean_line(value: str, limit: int = MAX_REASON) -> str:
    return " ".join(value.split())[:limit]


@dataclass(frozen=True, slots=True)
class EmployeeSettings:
    tenant_id: UUID
    autonomy: Autonomy = NEW_ORGANIZATION_LEVEL
    channels: tuple[Channel, ...] = ("text", "email")
    """The channels it may use, in the order they are tried. Voice needs a voice line."""
    outbound_on: bool = False
    """Off until the organization switches it on and confirms its own review."""
    outbound_by: UUID | None = None
    outbound_at: datetime | None = None
    handoff_role: str = ""
    """The role a hand-off is for; empty for anyone who works resupply."""
    questionnaire_set_id: UUID | None = None
    """The question set the approved questionnaire is asked through."""
    questionnaire_version: int = 0
    """The approved version that set holds; 0 for none yet."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @property
    def sends(self) -> bool:
        """Whether anything may be sent at all: outbound on and not Shadow."""
        return self.outbound_on and self.autonomy != "shadow"


def check_settings(settings: EmployeeSettings) -> EmployeeSettings:
    role = clean_line(settings.handoff_role, MAX_ROLE)
    return EmployeeSettings(
        tenant_id=settings.tenant_id,
        autonomy=autonomy_of(settings.autonomy),
        channels=channels_of(settings.channels),
        outbound_on=settings.outbound_on,
        outbound_by=settings.outbound_by,
        outbound_at=settings.outbound_at,
        handoff_role=role,
        questionnaire_set_id=settings.questionnaire_set_id,
        questionnaire_version=settings.questionnaire_version,
        updated_at=settings.updated_at,
        updated_by=settings.updated_by,
    )


def switch_outbound(
    settings: EmployeeSettings, *, on: bool, confirmed: bool, by: UUID, at: datetime
) -> EmployeeSettings:
    """Outbound on needs the person to confirm the organization's own review is done; who
    and when are kept. Off needs nothing."""
    if on and not confirmed:
        raise ValidationError(
            "confirm that your organization's own review of patient contact is done"
        )
    return EmployeeSettings(
        tenant_id=settings.tenant_id,
        autonomy=settings.autonomy,
        channels=settings.channels,
        outbound_on=on,
        outbound_by=by,
        outbound_at=at,
        handoff_role=settings.handoff_role,
        questionnaire_set_id=settings.questionnaire_set_id,
        questionnaire_version=settings.questionnaire_version,
        updated_at=at,
        updated_by=by,
    )


@dataclass(frozen=True, slots=True)
class Verdict:
    """The contact permission's answer for one channel."""

    channel: Channel
    allowed: bool
    reason: str
    consent_event_id: UUID | None = None


def chosen(channels: Sequence[Channel], verdicts: Mapping[Channel, Verdict]) -> Verdict | None:
    """The first channel, in the organization's order, the contact permission allows."""
    for channel in channels:
        found = verdicts.get(channel)
        if found is not None and found.allowed:
            return found
    return None


def refusals(channels: Sequence[Channel], verdicts: Mapping[Channel, Verdict]) -> str:
    """Why no channel may be used, one line."""
    lines = [f"{c}: {verdicts[c].reason}" for c in channels if c in verdicts and verdicts[c].reason]
    return clean_line("; ".join(lines) or "no channel is allowed")


@dataclass(frozen=True, slots=True)
class Attempt:
    """One ask the employee made, would have made (Shadow), or is waiting to make
    (Suggest), with why it was allowed or not."""

    id: UUID
    tenant_id: UUID
    cycle_id: UUID
    contact_id: UUID
    number: int
    """The cycle's ask it is for: 1 for the first."""
    state: AttemptState
    autonomy: Autonomy
    created_at: datetime
    channel: Channel | None = None
    why: str = ""
    """The contact permission's reason: why it was allowed, or why not."""
    consent_event_id: UUID | None = None
    decided_by: UUID | None = None
    decided_at: datetime | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class Activity:
    """One thing the employee noted on a cycle. Ids and codes only, never words a patient
    gave."""

    id: UUID
    tenant_id: UUID
    kind: EventKind
    cycle_id: UUID
    contact_id: UUID
    at: datetime
    autonomy: Autonomy
    dedupe_key: str
    code: str = ""
    """A code: the channel, the work item kind, the reason's short name."""


def dedupe_key(kind: EventKind, cycle_id: UUID, number: int = 0) -> str:
    """Each kind once per cycle; a contact once per ask."""
    return f"{kind}:{cycle_id}:{number}" if kind == "contacted" else f"{kind}:{cycle_id}"


# ---- one order per patient, period and items ---------------------------------------------


def period_of(due_on: date) -> str:
    """The period a reorder is for: the month it is due."""
    return f"{due_on.year:04d}-{due_on.month:02d}"


def order_key(tenant_id: UUID, contact_id: UUID, period: str, codes: Sequence[str]) -> str:
    """The same for the same patient, period and items, whatever the order of the codes."""
    items = ",".join(sorted({c.strip().upper() for c in codes if c.strip()}))
    raw = f"{tenant_id}:{contact_id}:{period}:{items}"
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class OrderClaim:
    tenant_id: UUID
    key: str
    cycle_id: UUID
    contact_id: UUID
    period: str
    codes: tuple[str, ...]
    created_at: datetime


# ---- the funnel ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Funnel:
    due: int
    contacted: int
    confirmed: int
    ordered: int
    declined: int
    not_now: int
    no_answer: int
    handed_off: int
    duplicates: int
    waiting_approval: int
    blocked: int
    shadow: int
    contact_rate: float
    confirm_rate: float
    order_rate: float
    by_kind: Mapping[str, int] = field(default_factory=dict[str, int])


def _rate(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 0.0


def funnel(kinds: Mapping[str, int], attempts: Mapping[str, int]) -> Funnel:
    """The funnel from counts of each kind noted (once per cycle) and of each attempt
    state."""

    def n(kind: str) -> int:
        return int(kinds.get(kind, 0))

    due, contacted, confirmed, ordered = n("due"), n("contacted"), n("confirmed"), n("ordered")
    return Funnel(
        due=due,
        contacted=contacted,
        confirmed=confirmed,
        ordered=ordered,
        declined=n("declined"),
        not_now=n("not_now"),
        no_answer=n("no_answer"),
        handed_off=n("handed_off"),
        duplicates=n("duplicate"),
        waiting_approval=int(attempts.get("waiting_approval", 0)),
        blocked=int(attempts.get("blocked", 0)),
        shadow=int(attempts.get("shadow", 0)),
        contact_rate=_rate(contacted, due),
        confirm_rate=_rate(confirmed, contacted),
        order_rate=_rate(ordered, confirmed),
        by_kind={k: int(v) for k, v in kinds.items()},
    )
