"""The work list: one status for each order, how old it is, and whether it is over the time
limit.

The status is worked out from what the case already holds: its stage, its state and, for a
few stages, whether it waits on a person or on the outside world. It is not a second state
machine and nothing stores it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.contact_hours import DEFAULT_TIME_ZONE, zone
from connect.modules.intake.domain.work_queues import (
    NO_QUEUE,
    StaffQueue,
    overrides_of,
    queue_key,
    queue_named,
    status_queue_map,
)
from connect.modules.intake.domain.workflow import CaseState, Settings, Stage
from connect.platform.common.errors import ValidationError


@dataclass(frozen=True, slots=True)
class WorkStatus:
    key: str
    label: str
    open: bool = True
    """False for an order that is finished or closed. Such an order is never over the time
    limit and is not counted in "All open"."""
    next_action: str = ""
    """What happens next, in a few words: the wireframe's NEXT ACTION column."""


NEW_FAX = WorkStatus("new_fax", "New fax", next_action="Intake reads it")
INDEXING = WorkStatus("indexing", "Indexing review", next_action="Confirm fields")
PATIENT_MATCH = WorkStatus("patient_match", "Patient match review", next_action="Link or create")
ORDER_MATCH = WorkStatus("order_match", "Order match review", next_action="File or create")
DOCS_FILED = WorkStatus("docs_filed", "Docs filed, existing order", next_action="Acknowledge alert")
QUALIFICATION = WorkStatus(
    "qualification", "Qualification review", next_action="Approve or fail rule"
)
DOCS_MISSING = WorkStatus(
    "docs_missing", "Docs missing, awaiting doctor", next_action="Fax order status form"
)
ELIGIBILITY_MANUAL = WorkStatus(
    "eligibility_manual", "Eligibility, manual", next_action="Verify by hand"
)
ELIGIBILITY = WorkStatus("eligibility", "Eligibility check", next_action="Intake checks")
SAME_SIMILAR = WorkStatus("same_similar", "Same or Similar pending", next_action="Call payer")
AUTH_SUBMITTED = WorkStatus(
    "auth_submitted", "Auth submitted (portal)", next_action="Scheduled status check"
)
AUTH_FAX = WorkStatus("auth_fax", "Auth, fax sent", next_action="Track the reply")
AUTH_PENDING = WorkStatus("auth_pending", "Auth pending", next_action="Intake submits")
AUTH_MORE_INFO = WorkStatus(
    "auth_more_info", "Auth, more information needed", next_action="Wait for the doctor"
)
AUTH_CALL = WorkStatus("auth_call", "Auth, call the payer", next_action="Call the payer")
AUTH_DENIED = WorkStatus("auth_denied", "Auth denied", next_action="Correct, resubmit or appeal")
REGISTRATION = WorkStatus(
    "registration", "Waiting for the patient", next_action="Await patient actions"
)
REVIEW = WorkStatus("review", "Ready for review", next_action="Review the order")
READY = WorkStatus("ready", "Ready, patient notified", next_action="Await patient actions")
HANDOVER = WorkStatus("handover", "Hand-over", next_action="Enter in your system")
REOPENED = WorkStatus("reopened", "Reopened", next_action="File documents or close")
SHADOW = WorkStatus("shadow", "Stopped in Shadow", open=False)
FINISHED = WorkStatus("finished", "Finished", open=False)
CLOSED = WorkStatus("closed", "Closed", open=False)

WORK_STATUSES: tuple[WorkStatus, ...] = (
    NEW_FAX,
    INDEXING,
    PATIENT_MATCH,
    ORDER_MATCH,
    DOCS_FILED,
    QUALIFICATION,
    DOCS_MISSING,
    ELIGIBILITY_MANUAL,
    ELIGIBILITY,
    SAME_SIMILAR,
    AUTH_SUBMITTED,
    AUTH_FAX,
    AUTH_PENDING,
    AUTH_MORE_INFO,
    AUTH_CALL,
    AUTH_DENIED,
    REGISTRATION,
    REVIEW,
    READY,
    HANDOVER,
    REOPENED,
    SHADOW,
    FINISHED,
    CLOSED,
)
"""In the order the work passes through them. The strip on the work list shows them so."""

_BY_STAGE: dict[Stage, WorkStatus] = {
    "sort": NEW_FAX,
    "read": NEW_FAX,
    "patient": PATIENT_MATCH,
    "order": ORDER_MATCH,
    "qualify": QUALIFICATION,
    "documents": DOCS_MISSING,
    "eligibility": ELIGIBILITY,
    "same_similar": SAME_SIMILAR,
    "authorization": AUTH_PENDING,
    "registration": REGISTRATION,
    "checks": QUALIFICATION,
    "review": REVIEW,
    "schedule": READY,
    "handover": HANDOVER,
    "done": FINISHED,
}


_AUTH_BY_REASON: dict[str, WorkStatus] = {
    "denial": AUTH_DENIED,
    "authorization_more_info": AUTH_MORE_INFO,
    "authorization_no_answer": AUTH_CALL,
    "authorization_call": AUTH_CALL,
}
AUTH_DOCTOR = "auth_doctor"
"""What an authorization waits for while the doctor is asked for what the payer wants."""
AUTH_BY_FAX = "authorization_fax"
"""What an authorization sent by fax waits for: the payer's reply by fax. A portal
submission waits for "authorization"."""
REOPENED_WAIT = "reopened"
"""What a finished order a manager reopened waits for (`domain/reopen.py`)."""
DOCS_FILED_MARK = "alert:docs_filed"
"""Mark on an order's case: documents from a later fax were filed on it and the alert to
its owner is not acknowledged yet."""


def work_status(
    stage: Stage,
    state: CaseState,
    *,
    shadow: bool = False,
    reason: str | None = None,
    waiting_for: str = "",
    docs_filed: bool = False,
) -> WorkStatus:
    """The one status an order shows on the work list.

    A closed order is Closed and a finished one Finished, whatever stage it stopped at. An
    order stopped in Shadow says so. An order with documents filed on it from a later fax
    shows "Docs filed" until its owner acknowledges the alert. A fax being sorted or read
    is a New fax; one stopped there for a person is Indexing review (low confidence or a
    page type not known). Otherwise the stage decides; eligibility waiting on a person is
    "manual". An authorization sent by fax and waiting is "fax sent".
    For prior authorization: waiting on the payer is "submitted",
    waiting on the doctor for what the payer asked is "more information needed", and a
    person's item says denied, more information or call the payer by its reason.
    """
    if state == "closed":
        return CLOSED
    if state == "done":
        return SHADOW if shadow else FINISHED
    if docs_filed:
        return DOCS_FILED
    if state == "waiting" and waiting_for == REOPENED_WAIT:
        return REOPENED
    if stage in ("sort", "read") and state == "needs_person":
        return INDEXING
    if stage == "eligibility" and state == "needs_person":
        return ELIGIBILITY_MANUAL
    if stage == "authorization" and state == "waiting":
        if waiting_for == AUTH_DOCTOR:
            return AUTH_MORE_INFO
        return AUTH_FAX if waiting_for == AUTH_BY_FAX else AUTH_SUBMITTED
    if stage == "authorization" and state == "needs_person" and reason in _AUTH_BY_REASON:
        return _AUTH_BY_REASON[reason]
    return _BY_STAGE[stage]


def age_words(age: timedelta) -> str:
    """How long ago, in short plain words: "40 min", "3 h", "2 d"."""
    minutes = max(0, int(age.total_seconds() // 60))
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} h"
    return f"{hours // 24} d"


def over_limit(status: WorkStatus, received_at: datetime, now: datetime, hours: int) -> bool:
    """Whether an open order has taken longer than the client's time limit since its fax
    arrived. A finished or closed order is never over."""
    return status.open and now - received_at > timedelta(hours=hours)


def local_day(when: datetime, time_zone: str) -> date:
    """The day `when` falls on in the client's time zone. A zone that no longer reads
    counts as the default one."""
    try:
        where = zone(time_zone)
    except ValidationError:
        where = zone(DEFAULT_TIME_ZONE)
    return when.astimezone(where).date()


def case_status(case: Case) -> WorkStatus:
    """The work status of one case, from what it holds. Every screen asks this."""
    return work_status(
        case.stage,
        case.state,
        shadow=case.shadow,
        reason=case.reason,
        waiting_for=case.waiting_for,
        docs_filed=DOCS_FILED_MARK in case.marks,
    )


STATUS_KEYS: frozenset[str] = frozenset(status.key for status in WORK_STATUSES)


def queue_of(status: WorkStatus, settings: Settings) -> StaffQueue | None:
    """The people's queue a status belongs to for this client, or None when Intake works
    it by itself."""
    key = status_queue_map(settings.status_queues).get(status.key, NO_QUEUE)
    return queue_named(settings.work_queues, key)


def clean_status_queues(wanted: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    """A client's map from status to queue, checked: known statuses, known queues (or none).
    Only what differs from the built-in map is kept."""
    for status, key in wanted.items():
        if status not in STATUS_KEYS:
            raise ValidationError(f"unknown status: {status}")
        if key != NO_QUEUE and queue_key(key) is None:
            raise ValidationError(f"unknown queue: {key}")
    return overrides_of(wanted)
