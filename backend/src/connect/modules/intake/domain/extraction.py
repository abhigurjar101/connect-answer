"""Deciding which read values can be trusted.

A model proposes a value with the page and the words it took it from. Code checks that the
words are on that page and that they hold the value. Two independent readings are then
compared. Whatever code cannot prove goes to a person.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from connect.modules.intake.domain.confidence import (
    OCR_UNCLEAR,
    OCR_UNREADABLE,
    UNCLEAR_SCAN,
    UNREADABLE_SCAN,
    Confidence,
)
from connect.modules.intake.domain.fields import FieldSpec, normalise, supports

_SPACES = re.compile(r"\s+")

# A quote may run over a line break, but a long one is a model pasting a whole page.
MAX_QUOTE_CHARS = 300


@dataclass(frozen=True, slots=True)
class Box:
    """A rectangle on a page, as fractions of its width and height from the top left."""

    left: float
    top: float
    right: float
    bottom: float


@dataclass(frozen=True, slots=True)
class Line:
    text: str
    box: Box
    confidence: float | None = None
    """The document reader's score for the words on this line, 0 to 1, when it gives one."""


@dataclass(frozen=True, slots=True)
class Page:
    number: int
    lines: tuple[Line, ...]


@dataclass(frozen=True, slots=True)
class Proposal:
    """One value a model says it found."""

    name: str
    value: str
    page: int
    quote: str


@dataclass(frozen=True, slots=True)
class Evidence:
    """Where a value was found: the page, the words, and the place on the page."""

    page: int
    quote: str
    box: Box
    ocr: float | None = None
    """The lowest document reader score of the lines the quote is on. None when the reader
    gave no score."""


@dataclass(frozen=True, slots=True)
class CheckedValue:
    name: str
    value: str
    """The normalised value, used for comparing."""
    raw: str
    """The value as the model wrote it."""
    evidence: Evidence


RejectionReason = Literal[
    "unknown_field",
    "unusable_value",
    "no_such_page",
    "quote_too_long",
    "quote_not_on_page",
    "value_not_in_quote",
]


@dataclass(frozen=True, slots=True)
class Rejected:
    proposal: Proposal
    reason: RejectionReason


def _flat(text: str) -> str:
    return _SPACES.sub(" ", text.casefold()).strip()


def locate(page: Page, quote: str) -> Box | None:
    """The place of `quote` on the page, or None when those words are not there.

    Lines are joined with a space, so a quote may run from one line onto the next.
    """
    lines = quoted_lines(page, quote)
    if not lines:
        return None
    return Box(
        left=min(line.box.left for line in lines),
        top=min(line.box.top for line in lines),
        right=max(line.box.right for line in lines),
        bottom=max(line.box.bottom for line in lines),
    )


def scan_score(lines: Sequence[Line]) -> float | None:
    """The lowest document reader score among these lines, or None when none has one."""
    scores = [line.confidence for line in lines if line.confidence is not None]
    return min(scores) if scores else None


def quoted_lines(page: Page, quote: str) -> tuple[Line, ...]:
    """The lines of the page the quote is on. Empty when those words are not there."""
    wanted = _flat(quote)
    if not wanted:
        return ()
    joined = ""
    spans: list[tuple[int, int, Line]] = []
    for line in page.lines:
        text = _flat(line.text)
        if not text:
            continue
        start = len(joined) + (1 if joined else 0)
        joined = f"{joined} {text}" if joined else text
        spans.append((start, start + len(text), line))
    at = joined.find(wanted)
    if at < 0:
        return ()
    end = at + len(wanted)
    return tuple(line for start, stop, line in spans if start < end and stop > at)


def check(
    pages: Sequence[Page], specs: dict[str, FieldSpec], proposal: Proposal
) -> CheckedValue | Rejected:
    """Keep a proposed value only when its quote is on the page and holds the value."""
    spec = specs.get(proposal.name)
    if spec is None:
        return Rejected(proposal, "unknown_field")
    value = normalise(spec.kind, proposal.value)
    if not value:
        return Rejected(proposal, "unusable_value")
    page = next((page for page in pages if page.number == proposal.page), None)
    if page is None:
        return Rejected(proposal, "no_such_page")
    if len(proposal.quote) > MAX_QUOTE_CHARS:
        return Rejected(proposal, "quote_too_long")
    box = locate(page, proposal.quote)
    if box is None:
        return Rejected(proposal, "quote_not_on_page")
    if not supports(spec.kind, proposal.quote, value):
        return Rejected(proposal, "value_not_in_quote")
    return CheckedValue(
        name=spec.name,
        value=value,
        raw=proposal.value.strip(),
        evidence=Evidence(
            page=page.number,
            quote=proposal.quote.strip(),
            box=box,
            ocr=scan_score(quoted_lines(page, proposal.quote)),
        ),
    )


FieldStatus = Literal["accepted", "needs_person", "missing"]
FieldReason = Literal[
    "readings_agree",
    "one_reading_only",
    "readings_differ",
    "several_values",
    "not_found",
    "hard_to_read",
    "read_once",
]

_WHY: dict[FieldReason, str] = {
    "readings_agree": "both readings gave this value and it is on the page",
    "one_reading_only": "one reading found it and it is on the page",
    "readings_differ": "the two readings gave different values",
    "several_values": "several values were read where one is expected",
    "not_found": "not found on the fax",
    "hard_to_read": UNREADABLE_SCAN,
    "read_once": "read once only: both readings used the same method, so their agreement "
    "adds nothing",
}

READ_ONCE = _WHY["read_once"]
"""Why a field both readings agree on is only medium when they used the same method."""


@dataclass(frozen=True, slots=True)
class FieldResult:
    name: str
    status: FieldStatus
    reason: FieldReason
    values: tuple[CheckedValue, ...]
    """The accepted values. Empty unless the status is `accepted`."""
    candidates: tuple[CheckedValue, ...]
    """Every checked value from both readings, for the person who decides."""
    confidence: Confidence = "low"
    why: str = ""
    """The reason for the confidence, in plain words."""
    ocr: float | None = None
    """The lowest scan score behind the values, when the document reader gave one."""


def _distinct(values: Sequence[CheckedValue]) -> dict[str, CheckedValue]:
    found: dict[str, CheckedValue] = {}
    for value in values:
        found.setdefault(value.value, value)
    return found


def reconcile(
    spec: FieldSpec,
    first: Sequence[CheckedValue],
    second: Sequence[CheckedValue],
    *,
    same_method: bool = False,
) -> FieldResult:
    """Compare two readings of one field.

    A critical field is accepted only when both readings give the same answer. Any other
    field is also accepted from one reading, because its value was still found on the page;
    it goes to a person only when the readings contradict each other.

    Each result carries a confidence. Readings that agree are high; one reading of a field
    that is not critical is medium; anything that goes to a person is low. A scan the
    document reader scored below `OCR_UNCLEAR` lowers a high to medium, and one below
    `OCR_UNREADABLE` sends the field to a person.

    `same_method` is True when both readings came from the same method. Their agreement
    then adds nothing: the field counts as read once, so it is never above medium and the
    review floor stops the order for a person.
    """
    a, b = _distinct(first), _distinct(second)
    candidates = (*a.values(), *(value for key, value in b.items() if key not in a))
    ocr = scan_score_of(candidates)

    def result(status: FieldStatus, reason: FieldReason) -> FieldResult:
        accepted = candidates if status == "accepted" else ()
        level: Confidence = "low"
        why = _WHY[reason]
        if status == "needs_person" and reason == "one_reading_only":
            why = "only one reading found it, and this field needs both"
        if status == "accepted":
            level = "high" if reason == "readings_agree" else "medium"
            if ocr is not None and ocr < OCR_UNREADABLE:
                return FieldResult(
                    spec.name,
                    "needs_person",
                    "hard_to_read",
                    (),
                    tuple(candidates),
                    "low",
                    _WHY["hard_to_read"],
                    ocr,
                )
            if ocr is not None and ocr < OCR_UNCLEAR:
                level, why = "medium", f"{why}, but {UNCLEAR_SCAN}"
        return FieldResult(
            spec.name, status, reason, tuple(accepted), tuple(candidates), level, why, ocr
        )

    if not a and not b:
        return result("missing", "not_found")
    if not spec.many and (len(a) > 1 or len(b) > 1):
        return result("needs_person", "several_values")
    if a and b:
        if a.keys() == b.keys():
            return result("accepted", "read_once" if same_method else "readings_agree")
        return result("needs_person", "readings_differ")
    if spec.critical:
        return result("needs_person", "one_reading_only")
    return result("accepted", "one_reading_only")


def scan_score_of(values: Sequence[CheckedValue]) -> float | None:
    """The lowest scan score behind these values, or None when the reader gave none."""
    scores = [value.evidence.ocr for value in values if value.evidence.ocr is not None]
    return min(scores) if scores else None


@dataclass(frozen=True, slots=True)
class Reading:
    """What was read from one document."""

    fields: tuple[FieldResult, ...]
    rejected: tuple[Rejected, ...]
    """Proposals that failed the evidence check, kept for the numbers."""

    @property
    def needs_person(self) -> bool:
        return any(field.status == "needs_person" for field in self.fields)

    def field(self, name: str) -> FieldResult:
        return next(field for field in self.fields if field.name == name)


def read(
    pages: Sequence[Page],
    specs: Sequence[FieldSpec],
    first: Sequence[Proposal],
    second: Sequence[Proposal],
    *,
    same_method: bool = False,
) -> Reading:
    """Check both readings against the pages, then compare them field by field. With
    `same_method` the two readings count as one (see `reconcile`)."""
    by_name = {spec.name: spec for spec in specs}
    rejected: list[Rejected] = []

    def checked(proposals: Sequence[Proposal]) -> dict[str, list[CheckedValue]]:
        kept: dict[str, list[CheckedValue]] = {}
        for proposal in proposals:
            outcome = check(pages, by_name, proposal)
            if isinstance(outcome, Rejected):
                rejected.append(outcome)
            else:
                kept.setdefault(outcome.name, []).append(outcome)
        return kept

    one, two = checked(first), checked(second)
    fields = tuple(
        reconcile(spec, one.get(spec.name, ()), two.get(spec.name, ()), same_method=same_method)
        for spec in specs
    )
    return Reading(fields=fields, rejected=tuple(rejected))
