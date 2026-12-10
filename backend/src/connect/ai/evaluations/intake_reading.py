"""Scoring how well intake reads a document, against documents with known answers.

Three outcomes matter and are kept apart. A value sent to a person costs time. A value that
was missed costs time later. A wrong value that was accepted is the dangerous one: nobody is
asked, and the order carries it forward.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from connect.integrations.ports import DocumentText
from connect.modules.intake.domain.extraction import Reading
from connect.modules.intake.domain.fields import CATALOG, FieldSpec, normalise

Outcome = Literal["correct", "to_person", "missed", "wrong"]

# A wrong value here links an order to the wrong person or the wrong policy.
IDENTITY_FIELDS: frozenset[str] = frozenset(
    {"patient_first_name", "patient_last_name", "patient_dob", "member_id"}
)

MIN_CRITICAL_ACCURACY = 0.99


@dataclass(frozen=True, slots=True)
class GoldenCase:
    """One synthetic document and the values a careful person would read from it."""

    name: str
    document: DocumentText
    expected: Mapping[str, tuple[str, ...]]
    """Field name to its values. A field left out is one the document does not give."""


@dataclass(frozen=True, slots=True)
class Scored:
    case: str
    field: str
    critical: bool
    outcome: Outcome


@dataclass(frozen=True, slots=True)
class Report:
    scored: tuple[Scored, ...]

    def count(self, outcome: Outcome, *, critical_only: bool = False) -> int:
        return sum(
            1
            for item in self.scored
            if item.outcome == outcome and (item.critical or not critical_only)
        )

    @property
    def critical_accuracy(self) -> float:
        """Of the critical fields decided without a person, the share decided correctly."""
        decided = [item for item in self.scored if item.critical and item.outcome != "to_person"]
        if not decided:
            return 0.0
        return sum(1 for item in decided if item.outcome == "correct") / len(decided)

    @property
    def review_rate(self) -> float:
        """The share of fields sent to a person."""
        return self.count("to_person") / len(self.scored) if self.scored else 0.0

    @property
    def wrong(self) -> tuple[Scored, ...]:
        return tuple(item for item in self.scored if item.outcome == "wrong")


def score_case(
    case: GoldenCase, reading: Reading, specs: Sequence[FieldSpec] = CATALOG
) -> tuple[Scored, ...]:
    scored: list[Scored] = []
    for spec in specs:
        expected = {normalise(spec.kind, value) for value in case.expected.get(spec.name, ())}
        result = reading.field(spec.name)
        outcome: Outcome
        if result.status == "needs_person":
            outcome = "to_person"
        elif result.status == "missing":
            outcome = "missed" if expected else "correct"
        else:
            outcome = "correct" if {v.value for v in result.values} == expected else "wrong"
        scored.append(Scored(case.name, spec.name, spec.critical, outcome))
    return tuple(scored)


def evaluate(
    cases: Sequence[GoldenCase],
    read: Callable[[GoldenCase], Reading],
    specs: Sequence[FieldSpec] = CATALOG,
) -> Report:
    return Report(tuple(item for case in cases for item in score_case(case, read(case), specs)))


def gate(report: Report) -> tuple[str, ...]:
    """Why a release must not go out. Empty when it may."""
    failures: list[str] = []
    if report.critical_accuracy < MIN_CRITICAL_ACCURACY:
        failures.append(
            f"critical fields are {report.critical_accuracy:.1%} correct, "
            f"below {MIN_CRITICAL_ACCURACY:.0%}"
        )
    failures.extend(
        f"{item.case}: a wrong {item.field} was accepted"
        for item in report.wrong
        if item.field in IDENTITY_FIELDS
    )
    return tuple(failures)
