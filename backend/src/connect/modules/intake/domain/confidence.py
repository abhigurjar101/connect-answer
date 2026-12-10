"""How sure the Intake employee is of its work.

Confidence is worked out by code from evidence: whether two readings agree, whether the
words are on the page, how well the scan reads, what an outside system answered, and what
a person settled. It is never a number a model gives about itself, and never a percentage.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, get_args

if TYPE_CHECKING:
    from connect.modules.intake.domain.workflow import Stage

Confidence = Literal["high", "medium", "low", "confirmed"]
LEVELS: tuple[Confidence, ...] = get_args(Confidence)

LABEL: dict[Confidence, str] = {
    "high": "High",
    "medium": "Medium",
    "low": "Low",
    "confirmed": "Confirmed",
}

# A person's word counts above anything code could prove.
_RANK: dict[Confidence, int] = {"low": 0, "medium": 1, "high": 2, "confirmed": 3}

OCR_UNCLEAR = 0.80
"""Below this score from the document reader, a value both readings agree on is only medium."""
OCR_UNREADABLE = 0.60
"""Below this score the scan is too hard to read: the value goes to a person."""

UNCLEAR_SCAN = "the scan is unclear here"
UNREADABLE_SCAN = "the scan is hard to read here"


def rank(level: Confidence) -> int:
    return _RANK[level]


def lowest(levels: Iterable[Confidence]) -> Confidence | None:
    """The weakest level, or None when there is none."""
    found = list(levels)
    return min(found, key=rank) if found else None


def at_least(level: Confidence, floor: Confidence) -> bool:
    return rank(level) >= rank(floor)


def sure_enough(level: Confidence) -> bool:
    """High or confirmed: good enough to go ahead without a person."""
    return at_least(level, "high")


@dataclass(frozen=True, slots=True)
class StepConfidence:
    """How sure one stage's decision was, and why, in plain words."""

    stage: Stage
    level: Confidence
    reason: str


@dataclass(frozen=True, slots=True)
class OrderConfidence:
    """The whole order: the weakest of its critical fields and its steps."""

    level: Confidence
    reason: str
    high: int = 0
    medium: int = 0
    low: int = 0
    confirmed: int = 0
    """How many fields are at each level."""


@dataclass(frozen=True, slots=True)
class Calibration:
    """For one level: how many fields the AI gave it, and how many a person then changed.

    This shows a client whether "high" really is right."""

    level: Confidence
    fields: int
    share_percent: int
    changed: int
    changed_percent: int | None
    """None when no field was at this level."""
