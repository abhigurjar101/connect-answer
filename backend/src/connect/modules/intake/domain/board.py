"""The order board's filters, search, built-in views and progress.

A filter is cleaned here, once, from what the browser sent. The desk applies it on the
server to the orders it already reads for the board. Patient names are compared the way
the `contacts` module compares its sealed fingerprints: whole words, and a date as a date
of birth.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol, get_args
from uuid import UUID

from connect.modules.contacts.domain.people import Search, parse_date, search_terms, words
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.confidence import Confidence
from connect.modules.intake.domain.orders import Order
from connect.modules.intake.domain.queue import WORK_STATUSES
from connect.modules.intake.domain.work_queues import queue_key
from connect.platform.common.errors import ValidationError

PatientKind = Literal["any", "new", "existing"]
PATIENT_KINDS: tuple[PatientKind, ...] = get_args(PatientKind)
ASSIGNEE_WORDS = ("anyone", "me", "unassigned")
"""An assignee filter is one of these words or a person's id."""
STATUS_KEYS = frozenset(status.key for status in WORK_STATUSES)
OPEN_STATUSES = frozenset(status.key for status in WORK_STATUSES if status.open)
"""The board shows these when no status is chosen."""
CONFIDENCE_LEVELS: tuple[Confidence, ...] = get_args(Confidence)
MAX_SEARCH = 100
MAX_CHOSEN = 50
"""At most this many tags, payers or order types in one filter."""
EXISTING = "patient:existing"
NEW = "patient:new"
MY_QUEUES = "mine"
"""The queue filter word for the queues the person works."""


@dataclass(frozen=True, slots=True)
class BoardFilter:
    """What a person narrowed the board to. Every part is optional."""

    received_from: date | None = None
    received_to: date | None = None
    """Days the fax arrived on, both included, in the client's time zone."""
    assignee: str = "anyone"
    """anyone, me, unassigned, or a person's id."""
    tags: frozenset[str] = frozenset()
    statuses: frozenset[str] = OPEN_STATUSES
    confidence: Confidence | Literal[""] = ""
    payers: frozenset[str] = frozenset()
    order_types: frozenset[str] = frozenset()
    patient: PatientKind = "any"
    search: str = ""
    queue: str = ""
    """Every queue (empty), the queues I work ("mine"), or one queue's key."""


def _day(text: str, what: str) -> date | None:
    if not text.strip():
        return None
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise ValidationError(f"{what} is not a date like 2026-11-29") from None


def _chosen(values: Iterable[str]) -> frozenset[str]:
    found = frozenset(value.strip() for value in values if value.strip())
    if len(found) > MAX_CHOSEN:
        raise ValidationError(f"choose at most {MAX_CHOSEN} values in one filter")
    return found


def clean_filter(
    *,
    received_from: str = "",
    received_to: str = "",
    assignee: str = "",
    tags: Sequence[str] = (),
    statuses: Sequence[str] = (),
    confidence: str = "",
    payers: Sequence[str] = (),
    order_types: Sequence[str] = (),
    patient: str = "",
    search: str = "",
    queue: str = "",
) -> BoardFilter:
    """The filter as the browser sent it, checked. No status chosen means the open ones."""
    start = _day(received_from, "the first day")
    end = _day(received_to, "the last day")
    if start and end and end < start:
        raise ValidationError("the last day is before the first day")
    who = assignee.strip() or "anyone"
    if who not in ASSIGNEE_WORDS:
        try:
            who = str(UUID(who))
        except ValueError:
            raise ValidationError("choose who the orders are assigned to from the list") from None
    keys = _chosen(statuses)
    if keys - STATUS_KEYS:
        raise ValidationError("choose the statuses from the list")
    level = confidence.strip()
    if level and level not in CONFIDENCE_LEVELS:
        raise ValidationError("choose the confidence from the list")
    kind = patient.strip() or "any"
    if kind not in PATIENT_KINDS:
        raise ValidationError("choose new or existing patients from the list")
    text = " ".join(search.split())
    if len(text) > MAX_SEARCH:
        raise ValidationError(f"a search can be at most {MAX_SEARCH} characters")
    wanted_queue = queue.strip()
    if wanted_queue and wanted_queue != MY_QUEUES and queue_key(wanted_queue) is None:
        raise ValidationError("choose the queue from the list")
    return BoardFilter(
        received_from=start,
        received_to=end,
        assignee=who,
        tags=_chosen(tags),
        statuses=keys or OPEN_STATUSES,
        confidence=level,
        payers=_chosen(payers),
        order_types=_chosen(order_types),
        patient=kind,
        search=text,
        queue=wanted_queue,
    )


class Listed(Protocol):
    """What the board's own filters read of an order: a whole case, or the plain row the
    list reads take from the database without opening its sealed values."""

    @property
    def marks(self) -> frozenset[str]: ...

    @property
    def filed_on(self) -> UUID | None: ...

    @property
    def assigned_to(self) -> UUID | None: ...


def is_existing(case: Listed) -> bool:
    """An order for a patient already on file, or a fax filed on an open order."""
    return EXISTING in case.marks or case.filed_on is not None


PatientMatch = Literal["new", "existing", ""]


def patient_match(case: Listed) -> PatientMatch:
    """Whether the order's patient was found on file, added as new, or not decided yet."""
    if is_existing(case):
        return "existing"
    return "new" if NEW in case.marks else ""


def fits_patient(case: Listed, kind: PatientKind) -> bool:
    """New is every order that is not for an existing patient, so the two views split the
    board between them."""
    if kind == "any":
        return True
    return is_existing(case) == (kind == "existing")


def fits_assignee(case: Listed, assignee: str, me: UUID) -> bool:
    if assignee == "anyone":
        return True
    if assignee == "unassigned":
        return case.assigned_to is None
    if assignee == "me":
        return case.assigned_to == me
    return case.assigned_to is not None and str(case.assigned_to) == assignee


def fits_days(received: date, start: date | None, end: date | None) -> bool:
    return (start is None or received >= start) and (end is None or received <= end)


def payer_of(case: Case, order: Order | None) -> str:
    """The order's payer, or the one read from the fax before there is an order."""
    return (order.payer_id if order is not None else "") or case.payer_id


def fits_order(
    case: Listed,
    received: date,
    *,
    payer: str,
    order_type: str,
    me: UUID,
    wanted: BoardFilter,
    queue: str = "",
    my_queues: Iterable[str] = (),
) -> bool:
    """The filters the board and the work list share: the days the fax arrived on, who the
    order is assigned to, its payer, its order type and its people's queue (`queue` is the
    key of the queue its work status goes to, empty when Intake works it alone; `my_queues`
    the queues the person works). Status, tags, patient and confidence are each list's
    own."""
    if not fits_queue(queue, wanted.queue, my_queues):
        return False
    if not fits_days(received, wanted.received_from, wanted.received_to):
        return False
    if not fits_assignee(case, wanted.assignee, me):
        return False
    if wanted.payers and payer not in wanted.payers:
        return False
    return not (wanted.order_types and order_type not in wanted.order_types)


def fits_queue(queue: str, wanted: str, my_queues: Iterable[str] = ()) -> bool:
    """Every queue; the queues I work (an order Intake works alone is in none of them);
    or one queue."""
    if not wanted:
        return True
    if wanted == MY_QUEUES:
        return bool(queue) and queue in set(my_queues)
    return queue == wanted


def patient_search(text: str) -> Search:
    """The patient part of a search: names and a date of birth, as `contacts` reads it."""
    return search_terms(text)


def asks_for_patient(search: Search) -> bool:
    """A search with no name and no date asks nothing of the patient. Asking `contacts`
    with it would return every contact, so it is never asked."""
    return bool(search.names or search.dob)


def names_match(case: Case, search: Search) -> bool:
    """Whether the patient as read on the order fits the search: the date of birth when
    one is given, and each name word as the first or last name, whole."""
    if not asks_for_patient(search):
        return False
    own, dob = patient_words(case)
    if search.dob and dob != search.dob:
        return False
    return all(name in own for name in search.names)


def patient_words(case: Case) -> tuple[frozenset[str], str]:
    """The patient's name words as read on the order (first and last, whole words) and
    the date of birth as an ISO date, or empty. A search compares these; their keyed
    fingerprints are kept beside the sealed values (t_0061) so the database can compare
    them without opening the order."""
    own = frozenset(
        word
        for name in ("patient_first_name", "patient_last_name")
        for word in words(case.value(name)).split()
    )
    return own, parse_date(case.value("patient_dob"))


def reference_match(text: str, references: Iterable[str]) -> bool:
    """Whether the search is part of an order or case number or a reference. Compared
    without case; a search shorter than 3 characters matches only a whole reference."""
    wanted = text.strip().casefold()
    if not wanted:
        return False
    for reference in references:
        found = reference.strip().casefold()
        if not found:
            continue
        if found == wanted or (len(wanted) >= 3 and wanted in found):
            return True
    return False


def progress(states: Iterable[str]) -> tuple[int, int]:
    """Stages finished, and stages in the order's process. A stage switched off for the
    client (`skipped`) does not count."""
    done = total = 0
    for state in states:
        if state == "skipped":
            continue
        total += 1
        if state == "done":
            done += 1
    return done, total
