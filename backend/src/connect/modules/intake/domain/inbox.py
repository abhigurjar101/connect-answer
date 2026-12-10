"""The fax inbox: what kind of document a whole fax is, the queue a non-order document goes
to, and faxes that look like a copy of an earlier one.

A fax is an order, a prior authorization decision, or one of the inbox kinds below. The
sorter proposes the kind of each page; code decides the kind of the whole fax. A records
request, a signed form, a remittance or a payer letter goes to its queue: an item in the
work queue, given to the person who owns that queue. Junk is set aside, never deleted, and
can be taken back. A fax code is not sure of goes to a person as "What is this fax?".

A near copy is a fax from the same sender, with the same number of pages and the same words
on its first pages, received within a few days of an earlier one. It is set aside as a copy
until a person says it is not one. Nothing is ever dropped silently.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

InboxKind = Literal[
    "records_request", "signed_form", "remittance", "payer_letter", "marketing_junk"
]
INBOX_KINDS: tuple[InboxKind, ...] = get_args(InboxKind)
QueueKind = Literal["records_request", "signed_form", "remittance", "payer_letter"]
QUEUE_KINDS: tuple[QueueKind, ...] = get_args(QueueKind)
"""The inbox kinds that go to a queue. Junk is set aside instead."""

ORDER_KINDS = frozenset({"new_order", "authorization_reply"})
"""Whole-fax kinds that stay with Intake's order work, as before the inbox."""

KIND_LABEL: dict[str, str] = {
    "new_order": "Order",
    "authorization_reply": "Prior authorization decision",
    "records_request": "Records request",
    "signed_form": "Signed form returned",
    "remittance": "Remittance or EOB",
    "payer_letter": "Payer letter",
    "marketing_junk": "Junk or marketing",
    "other": "Not known yet",
}
"""The label of each kind of fax, as the inbox shows it."""

KIND_FILTERS: tuple[str, ...] = (
    "new_order",
    "authorization_reply",
    *INBOX_KINDS,
    "other",
)

DEFAULT_QUEUE_NAME: dict[QueueKind, str] = {
    "records_request": "Records requests",
    "signed_form": "Signed forms",
    "remittance": "Remittances",
    "payer_letter": "Payer letters",
}

COPY_DAYS = 14
"""Default: a fax counts as a near copy of one received within this many days."""
COPY_DAYS_RANGE = (1, 90)
FIRST_PAGES = 2
"""How many pages from the start are compared for a near copy."""
MAX_QUEUE_NAME = 60

SET_ASIDE_JUNK = "junk"
"""Mark on a case: set aside as junk. It is kept, and can be taken back."""
INBOX_DONE = "inbox:done"
"""Mark on a case: a person said the document was handled."""
FILED_ON_PATIENT = "inbox:filed_patient"
"""Mark on a case: a person filed the document on a patient (the case keeps the patient)."""
KIND_CHOICE = "kind:"
"""A choice key `kind:<inbox kind>` on "What is this fax?"."""

InboxStatus = Literal["new", "exception", "processed", "rejected", "set_aside"]
INBOX_STATUSES: tuple[InboxStatus, ...] = get_args(InboxStatus)


@dataclass(frozen=True, slots=True)
class InboxQueue:
    """Where one kind of non-order document goes, and who owns it."""

    kind: QueueKind
    name: str
    owner: UUID | None = None
    """The person each new item of this queue is given to. None: anyone may take it."""


DEFAULT_QUEUES: tuple[InboxQueue, ...] = tuple(
    InboxQueue(kind, DEFAULT_QUEUE_NAME[kind]) for kind in QUEUE_KINDS
)


def queue_kind(value: str) -> QueueKind | None:
    return next((kind for kind in QUEUE_KINDS if kind == value), None)


def inbox_kind(value: str) -> InboxKind | None:
    return next((kind for kind in INBOX_KINDS if kind == value), None)


def queue_for(queues: Sequence[InboxQueue], kind: str) -> InboxQueue | None:
    """The queue of an inbox kind, with the client's name and owner. Junk has none."""
    known = queue_kind(kind)
    if known is None:
        return None
    return next((queue for queue in queues if queue.kind == known), None) or InboxQueue(
        known, DEFAULT_QUEUE_NAME[known]
    )


def clean_queues(queues: Sequence[InboxQueue]) -> tuple[InboxQueue, ...]:
    """Every queue once, in the built-in order, each with a name. A queue left out keeps its
    built-in name and no owner."""
    seen: set[str] = set()
    for queue in queues:
        if queue_kind(queue.kind) is None:
            raise ValidationError(f"unknown queue: {queue.kind}")
        if queue.kind in seen:
            raise ValidationError("each queue can be named only once")
        seen.add(queue.kind)
        name = " ".join(queue.name.split())
        if not name:
            raise ValidationError("each queue needs a name")
        if len(name) > MAX_QUEUE_NAME:
            raise ValidationError(f"a queue name can be at most {MAX_QUEUE_NAME} characters")
    by_kind = {queue.kind: queue for queue in queues}
    return tuple(
        InboxQueue(kind, " ".join(by_kind[kind].name.split()), by_kind[kind].owner)
        if kind in by_kind
        else InboxQueue(kind, DEFAULT_QUEUE_NAME[kind])
        for kind in QUEUE_KINDS
    )


def clean_copy_days(days: int) -> int:
    low, high = COPY_DAYS_RANGE
    if not low <= days <= high:
        raise ValidationError(f"the days for a copy must be between {low} and {high}")
    return days


def whole_fax_kind(page_kinds: Iterable[str]) -> InboxKind | Literal["mixed"] | None:
    """The inbox kind of a whole fax from the kinds of its pages, or None when it is not an
    inbox document (an order, an authorization reply, or nothing recognised).

    It is an inbox kind when every page that was recognised, other than a cover sheet, is
    that one kind: a page of an order anywhere keeps the fax an order, as before. Two
    inbox kinds on one fax, with no order page, is "mixed": a person says what it is."""
    real = {kind for kind in page_kinds if kind not in ("cover_sheet", "other")}
    found = {kind for kind in real if inbox_kind(kind) is not None}
    if not found or real - found:
        return None
    if len(found) > 1:
        return "mixed"
    return inbox_kind(next(iter(found)))


_STAMP = re.compile(
    r"\b\d{1,2}:\d{2}\b|\bpage\s*\d+\s*(?:of|/)\s*\d+\b|\bp\.?\s*\d+\s*/\s*\d+\b", re.I
)
_WORD = re.compile(r"[a-z0-9]+")


def first_pages_print(pages: Sequence[Sequence[str]], count: int = FIRST_PAGES) -> str:
    """A fingerprint of the words on a fax's first pages, for finding a near copy. Lines a
    fax machine stamps on each send (a time of day, "page 1 of 3") are left out, so a fax
    sent twice prints the same. Empty when the pages have no words."""
    kept: list[str] = []
    for lines in pages[:count]:
        for line in lines:
            if _STAMP.search(line):
                continue
            kept.extend(_WORD.findall(line.casefold()))
        kept.append("|")
    if not any(word != "|" for word in kept):
        return ""
    return hashlib.sha256(" ".join(kept).encode()).hexdigest()


def matches(haystack: Iterable[str], query: str) -> bool:
    """Whether every word of a search is somewhere in the texts. Case and punctuation do not
    count; digits are compared on their own, so "(555) 010-2000" finds "5550102000"."""
    words = _WORD.findall(query.casefold())
    if not words:
        return True
    text = " ".join(" ".join(_WORD.findall(item.casefold())) for item in haystack)
    digits = "".join(ch for ch in text if ch.isdigit() or ch == " ")
    packed = digits.replace(" ", "")
    return all(word in text or (word.isdigit() and word in packed) for word in words)
