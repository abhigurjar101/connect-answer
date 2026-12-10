"""The people's queues on the work list: Intake, Order owner, Doc follow-up, Eligibility,
Auth and CSR.

Each work status (`domain/queue.py`) belongs to one queue, or to none when Intake works it
by itself (a new fax being read, an eligibility check running, a finished order). A client
renames the queues and chooses who works each one from its own people. A case that needs
a person shows in its queue's list, with the person it is assigned to. Anyone in the queue
can take it.

The set of queues is fixed: a client renames them, it does not add or remove them. The
map from status to queue has built-in defaults, as in the client's wireframe, and a client
changes it on Intake Settings. A status key here is a plain string so this module does not
depend on `domain/queue.py`; that module checks the keys.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

QueueKey = Literal["intake", "order_owner", "doc_follow_up", "eligibility", "auth", "csr"]
QUEUE_KEYS: tuple[QueueKey, ...] = get_args(QueueKey)

DEFAULT_QUEUE_NAME: dict[QueueKey, str] = {
    "intake": "Intake",
    "order_owner": "Order owner",
    "doc_follow_up": "Doc follow-up",
    "eligibility": "Eligibility",
    "auth": "Auth",
    "csr": "CSR",
}

NO_QUEUE = ""
"""A status no person's queue owns: Intake works it by itself ("System")."""
SYSTEM_LABEL = "System"

MAX_QUEUE_NAME = 60
MAX_MEMBERS = 200

OVERLAP_DAYS = 30
"""Default: an open order made within this many days of the fax counts as close in time."""
OVERLAP_DAYS_RANGE = (1, 365)


@dataclass(frozen=True, slots=True)
class StaffQueue:
    """One people's queue: its client name and who works it."""

    key: QueueKey
    name: str
    members: tuple[UUID, ...] = ()


DEFAULT_WORK_QUEUES: tuple[StaffQueue, ...] = tuple(
    StaffQueue(key, DEFAULT_QUEUE_NAME[key]) for key in QUEUE_KEYS
)

DEFAULT_STATUS_QUEUE: dict[str, str] = {
    "new_fax": NO_QUEUE,
    "indexing": "intake",
    "patient_match": "intake",
    "order_match": "intake",
    "docs_filed": "order_owner",
    "qualification": "intake",
    "docs_missing": "doc_follow_up",
    "eligibility_manual": "eligibility",
    "eligibility": NO_QUEUE,
    "same_similar": "intake",
    "auth_submitted": "auth",
    "auth_fax": "auth",
    "auth_pending": "auth",
    "auth_more_info": "auth",
    "auth_call": "auth",
    "auth_denied": "auth",
    "registration": "csr",
    "review": "intake",
    "ready": "csr",
    "handover": "intake",
    "reopened": "order_owner",
    "shadow": NO_QUEUE,
    "finished": NO_QUEUE,
    "closed": NO_QUEUE,
}
"""The wireframe's QUEUE column. A status not listed belongs to no queue."""


def queue_key(value: str) -> QueueKey | None:
    return next((key for key in QUEUE_KEYS if key == value), None)


def clean_work_queues(queues: Sequence[StaffQueue]) -> tuple[StaffQueue, ...]:
    """Every queue once, in the built-in order, each with a name and its members once. A
    queue left out keeps its built-in name and no members."""
    seen: set[str] = set()
    for queue in queues:
        if queue_key(queue.key) is None:
            raise ValidationError(f"unknown queue: {queue.key}")
        if queue.key in seen:
            raise ValidationError("each queue can be named only once")
        seen.add(queue.key)
        name = " ".join(queue.name.split())
        if not name:
            raise ValidationError("each queue needs a name")
        if len(name) > MAX_QUEUE_NAME:
            raise ValidationError(f"a queue name can be at most {MAX_QUEUE_NAME} characters")
        if len(queue.members) > MAX_MEMBERS:
            raise ValidationError(f"a queue can have at most {MAX_MEMBERS} people")
    by_key = {queue.key: queue for queue in queues}
    return tuple(
        StaffQueue(
            key,
            " ".join(by_key[key].name.split()),
            tuple(dict.fromkeys(by_key[key].members)),
        )
        if key in by_key
        else StaffQueue(key, DEFAULT_QUEUE_NAME[key])
        for key in QUEUE_KEYS
    )


def clean_overlap_days(days: int) -> int:
    low, high = OVERLAP_DAYS_RANGE
    if not low <= days <= high:
        raise ValidationError(f"the days for an overlapping order must be between {low} and {high}")
    return days


def status_queue_map(overrides: Sequence[tuple[str, str]]) -> dict[str, str]:
    """The built-in map with the client's changes on top."""
    return {**DEFAULT_STATUS_QUEUE, **dict(overrides)}


def queue_named(queues: Sequence[StaffQueue], key: str) -> StaffQueue | None:
    known = queue_key(key)
    if known is None:
        return None
    return next((queue for queue in queues if queue.key == known), None) or StaffQueue(
        known, DEFAULT_QUEUE_NAME[known]
    )


def queues_of(person: UUID, queues: Sequence[StaffQueue]) -> tuple[QueueKey, ...]:
    """The queues a person works."""
    return tuple(queue.key for queue in queues if person in queue.members)


def may_take(person: UUID, queue: StaffQueue | None, *, administrator: bool) -> bool:
    """Whether a person may take an order from a queue: a member of it, or an owner or
    administrator. A queue with no members is open to anyone who works intake orders."""
    if administrator or queue is None:
        return True
    return not queue.members or person in queue.members


def overrides_of(wanted: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    """Only the statuses whose queue differs from the built-in one, sorted, as saved."""
    return tuple(
        sorted(
            (status, queue)
            for status, queue in wanted.items()
            if DEFAULT_STATUS_QUEUE.get(status, NO_QUEUE) != queue
        )
    )
