"""Notes, tasks and "Needs you" items on any record, and the marks of what was already seen.

A record is named by a type and an id (`intake_case`, `order`, `contact`), with no foreign
key: the record belongs to another module.

A note is written once. Its author may correct its text within 15 minutes; after that it is
never changed, and no note is ever deleted. Intake's notes can also be closed (a note with
a date and a person is how Intake keeps something still to do), and any note can be pinned
or unpinned: neither changes what the note says.

A task is a thing someone must do on a record. It is open, done or cancelled; every move,
and every reassignment, is kept with who and when. Whether it is overdue is worked out from
its due date, never stored.

A "Needs you" item is raised by a module or an AI employee when it cannot go on without a
person. The module that raised it settles it; a person closes one directly only when its
module does not settle its own.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError

Source = Literal[
    "person",
    "intake",
    "orders",
    "scheduling",
    "inventory",
    "billing",
    "resupply",
    "compliance",
    "crm",
    "payables",
    "integrations",
    "coverage",
    "portal",
    "legacy",
    "knowledge",
]
NoteState = Literal["open", "closed"]
TaskStatus = Literal["open", "done", "cancelled"]
TASK_STATUSES: tuple[TaskStatus, ...] = get_args(TaskStatus)
Priority = Literal["low", "normal", "high", "urgent"]
PRIORITIES: tuple[Priority, ...] = get_args(Priority)
ItemState = Literal["open", "resolved", "withdrawn"]
Severity = Literal["low", "normal", "high", "urgent"]
SEVERITIES: tuple[Severity, ...] = get_args(Severity)
TaskAction = Literal["added", "changed", "assigned", "done", "cancelled", "reopened"]
ItemAction = Literal["approve", "reject", "answer", "review"]
ITEM_ACTIONS: tuple[ItemAction, ...] = get_args(ItemAction)
OnExpiry = Literal["escalate", "withdraw", "keep"]
ON_EXPIRY: tuple[OnExpiry, ...] = get_args(OnExpiry)

ACTION_LABELS: dict[ItemAction, str] = {
    "approve": "Approved",
    "reject": "Rejected",
    "answer": "Answered",
    "review": "Reviewed",
}
ON_EXPIRY_LABELS: dict[OnExpiry, str] = {
    "escalate": "Raised to urgent and kept open for a person",
    "withdraw": "Withdrawn: the employee goes on without it, as its module decides",
    "keep": "Kept open as it is",
}
MAX_ANSWER = 2000

EDIT_WINDOW = timedelta(minutes=15)
MAX_NOTE = 4000
MAX_TITLE = 200
MAX_RESOLUTION = 500
_RECORD_TYPE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")

TASK_MOVES: dict[TaskStatus, frozenset[TaskStatus]] = {
    "open": frozenset({"done", "cancelled"}),
    "done": frozenset({"open"}),
    "cancelled": frozenset({"open"}),
}


@dataclass(frozen=True, slots=True)
class Note:
    id: UUID
    tenant_id: UUID
    record_type: str
    record_id: UUID
    kind: str
    reason: str
    severity: str
    text: str
    """Sealed where it is stored: a note may name a patient's health."""
    created_by: UUID
    created_at: datetime
    state: NoteState = "open"
    assigned_to: UUID | None = None
    needed_by: str = ""
    """ISO date the thing is needed by, or empty."""
    closed_at: datetime | None = None
    closed_by: UUID | None = None
    pinned: bool = False
    updated_at: datetime | None = None
    """When the author last corrected the text, or None."""
    source: Source = "person"
    legacy_id: str | None = None


@dataclass(frozen=True, slots=True)
class Task:
    id: UUID
    tenant_id: UUID
    title: str
    record_type: str
    record_id: UUID
    created_by: UUID | None
    created_at: datetime
    updated_at: datetime
    status: TaskStatus = "open"
    assigned_to: UUID | None = None
    due_on: str = ""
    """ISO date, or empty."""
    priority: Priority = "normal"
    done_at: datetime | None = None
    done_by: UUID | None = None
    source: Source = "person"
    legacy_id: str | None = None
    assigned_team_id: UUID | None = None
    """A team the task was given to: anyone in it may take it. Kept when someone does."""
    bucket: str = ""
    """The bucket the raising module put it in (`order_type:CPAP`, `queue:fax-intake`)."""

    def overdue(self, today: date) -> bool:
        return self.status == "open" and bool(self.due_on) and self.due_on < today.isoformat()


@dataclass(frozen=True, slots=True)
class TaskEvent:
    """One line of a task's history. Only ever added."""

    id: UUID
    tenant_id: UUID
    task_id: UUID
    at: datetime
    action: TaskAction
    by_user: UUID | None = None
    from_status: TaskStatus | None = None
    to_status: TaskStatus | None = None
    assigned_to: UUID | None = None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Item:
    """One thing a module or an AI employee cannot go on without a person for."""

    id: UUID
    tenant_id: UUID
    kind: str
    """Why it is needed, in the raising module's words (Intake: its reason code)."""
    record_type: str
    record_id: UUID
    summary: str
    raised_by: str
    """The employee or part of a module that raised it (Intake: its sub-employee)."""
    raised_by_module: str
    opened_at: datetime
    step: str = ""
    """Where in its work the raising module was (Intake: its stage)."""
    severity: Severity = "normal"
    details: Any = None
    """What the raising module keeps with the item, as JSON (Intake: the choices it shows).
    Sealed where it is stored."""
    state: ItemState = "open"
    assigned_to: UUID | None = None
    closed_at: datetime | None = None
    closed_by: UUID | None = None
    resolution: str = ""
    source: Source = "intake"
    legacy_id: str | None = None
    actions: tuple[ItemAction, ...] = ()
    """What a person may do with it here. Empty: the item is only settled (closed, or
    where its module asks for it), as before."""
    assigned_role: str = ""
    """A role of the organization (owner, admin, member or its own); anyone holding it may
    act. Empty: no role."""
    assigned_team_id: UUID | None = None
    """A team; anyone in it may act."""
    due_at: datetime | None = None
    """When a person should have acted. Past it the item shows as overdue; nothing else."""
    expires_at: datetime | None = None
    """When the request lapses, and `on_expiry` happens. Never before it is due."""
    on_expiry: OnExpiry = "escalate"
    expired_at: datetime | None = None
    response: ItemAction | None = None
    """What the person did."""
    answer: str = ""
    """The person's answer or reason. Sealed where it is stored."""
    bucket: str = ""
    """The bucket the raising module put it in (`order_type:CPAP`, `queue:fax-intake`)."""

    def overdue(self, now: datetime) -> bool:
        return self.state == "open" and self.due_at is not None and self.due_at < now

    def directed_at(self, user_id: UUID, role: str | None, teams: frozenset[UUID]) -> bool:
        """Given to this person, their role or one of their teams."""
        return (
            self.assigned_to == user_id
            or (bool(self.assigned_role) and self.assigned_role == role)
            or (self.assigned_team_id is not None and self.assigned_team_id in teams)
        )


@dataclass(frozen=True, slots=True)
class Audience:
    """One person as an item may be given to them: themselves, their role, their teams."""

    user_id: UUID
    role: str | None
    teams: frozenset[UUID]


@dataclass(frozen=True, slots=True)
class ItemCounts:
    """How many open items there are, by kind, by severity and by who raised them."""

    total: int
    by_kind: Mapping[str, int]
    by_severity: Mapping[str, int]
    by_raised_by: Mapping[str, int] = field(default_factory=dict)


def clean_record_type(value: object) -> str:
    text = str(value or "").strip()
    if not _RECORD_TYPE.match(text):
        raise ValidationError("name the record with lower case letters, digits and _")
    return text


def clean_note_text(value: object) -> str:
    body = str(value or "").strip()
    if not body:
        raise ValidationError("write the note")
    if len(body) > MAX_NOTE:
        raise ValidationError("a note can be at most 4,000 characters")
    return body


def clean_title(value: object) -> str:
    title = " ".join(str(value or "").split())
    if not title:
        raise ValidationError("say what is to be done")
    if len(title) > MAX_TITLE:
        raise ValidationError(f"a task title can be at most {MAX_TITLE} characters")
    return title


def clean_date(value: object, what: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValidationError(f"{what} is not a date") from None


def priority_of(value: object) -> Priority:
    for priority in PRIORITIES:
        if priority == value:
            return priority
    raise ValidationError("choose a priority: low, normal, high or urgent")


def severity_of(value: object) -> Severity:
    for severity in SEVERITIES:
        if severity == value:
            return severity
    raise ValidationError("choose a severity: low, normal, high or urgent")


def check_note_edit(note: Note, by: UUID, now: datetime) -> None:
    """Only the author corrects a note, within 15 minutes of writing it, while it is open."""
    if note.created_by != by:
        raise PermissionDeniedError("only the person who wrote a note can correct it")
    if note.state == "closed":
        raise ConflictError("a closed note is not changed")
    if now - note.created_at > EDIT_WINDOW:
        raise ConflictError("a note can be corrected only in the 15 minutes after it is written")


def check_task_move(current: TaskStatus, to: TaskStatus) -> None:
    if to == current:
        raise ConflictError(f"the task is already {to}")
    if to not in TASK_MOVES[current]:
        raise ConflictError(f"a task that is {current} cannot be made {to}")


def clean_resolution(value: object) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise ValidationError("say how it was settled")
    if len(text) > MAX_RESOLUTION:
        raise ValidationError(f"the resolution can be at most {MAX_RESOLUTION} characters")
    return text


def action_of(value: object) -> ItemAction | None:
    for action in ITEM_ACTIONS:
        if action == value:
            return action
    return None


def on_expiry_of(value: object) -> OnExpiry:
    for choice in ON_EXPIRY:
        if choice == value:
            return choice
    return "escalate"


def check_request(item: Item) -> Item:
    """What a module asks of a person, made whole: known actions, each once, in order; a
    role name of letters; an expiry after it opens and not before it is due."""
    unknown = [action for action in item.actions if action not in ITEM_ACTIONS]
    if unknown:
        raise ValidationError("an item's actions are approve, reject, answer and review")
    actions = tuple(action for action in ITEM_ACTIONS if action in item.actions)
    role = item.assigned_role.strip().lower()
    if role and not re.match(r"^[a-z][a-z0-9_]{0,39}$", role):
        raise ValidationError("name the role with lower case letters, digits and _")
    if item.on_expiry not in ON_EXPIRY:
        raise ValidationError("on expiry, an item is escalated, withdrawn or kept")
    if item.expires_at is not None:
        if item.expires_at <= item.opened_at:
            raise ValidationError("an item expires after it is raised")
        if item.due_at is not None and item.expires_at < item.due_at:
            raise ValidationError("an item does not expire before it is due")
    return replace(item, actions=actions, assigned_role=role)


def respond(item: Item, *, action: str, answer: str, by: UUID, at: datetime) -> Item:
    """A person acts on an open item with one of its actions. An answer needs words; a
    rejection needs a reason. The item is settled with what they did."""
    if item.state != "open":
        raise ConflictError("this item was already settled")
    chosen = action_of(action)
    if chosen not in item.actions:
        chosen = None
    if chosen is None:
        raise ValidationError("that is not one of the things this item asks for")
    text = " ".join(str(answer or "").split())
    if len(text) > MAX_ANSWER:
        raise ValidationError(f"an answer can be at most {MAX_ANSWER:,} characters")
    if chosen == "answer" and not text:
        raise ValidationError("write the answer")
    if chosen == "reject" and not text:
        raise ValidationError("say why it is rejected")
    return replace(
        item,
        state="resolved",
        closed_at=at,
        closed_by=by,
        response=chosen,
        answer=text,
        resolution=ACTION_LABELS[chosen],
    )


def expire(item: Item, at: datetime) -> Item:
    """What happens to an open item no one acted on in time. It is never approved or
    rejected for a person: it is raised to urgent, withdrawn, or kept, as its module asked."""
    if item.state != "open" or item.expired_at is not None:
        return item
    if item.on_expiry == "withdraw":
        return replace(
            item,
            state="withdrawn",
            expired_at=at,
            closed_at=at,
            resolution="Expired: no one acted in time",
        )
    if item.on_expiry == "escalate":
        return replace(item, expired_at=at, severity="urgent")
    return replace(item, expired_at=at)


def seen_key(item_id: UUID, user_id: UUID) -> str:
    """The mark that one person has seen one item."""
    return f"workqueue_item:{item_id}:{user_id}"
