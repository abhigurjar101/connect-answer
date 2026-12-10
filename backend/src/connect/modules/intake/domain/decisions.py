"""Every match decision on an order, on one list: who the patient is, the branch, the
ordering doctor, the referring provider, the primary care doctor, the facility, the payer.

Each decision is in one state:

- `auto`: code decided it, and says why (an exact patient match, a directory entry found by
  NPI, the nearest branch).
- `person`: a person decided it.
- `needed`: a person must decide. While any decision is needed, the order stops at Review
  and cannot be approved or handed over.
- `skipped`: a person chose to leave it out.
- `pending`: Intake has not reached it yet.

Code never decides by itself what a person must: a match in a directory is made by NPI, or
by name with a phone or fax number, exactly as the reading step does (`domain/directory`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

DecisionKey = Literal[
    "patient", "branch", "ordering_doctor", "referring", "pcp", "facility", "payer"
]
DECISION_KEYS: tuple[DecisionKey, ...] = (
    "patient",
    "branch",
    "ordering_doctor",
    "referring",
    "pcp",
    "facility",
    "payer",
)
DECISION_LABEL: dict[DecisionKey, str] = {
    "patient": "Patient",
    "branch": "Branch office",
    "ordering_doctor": "Ordering doctor",
    "referring": "Referring provider",
    "pcp": "Primary care (PCP)",
    "facility": "Facility",
    "payer": "Payer",
}
DecisionState = Literal["auto", "person", "needed", "skipped", "pending"]
STATE_LABEL: dict[DecisionState, str] = {
    "auto": "Decided automatically",
    "person": "Decided by a person",
    "needed": "Needs a person",
    "skipped": "Skipped by a person",
    "pending": "Not reached yet",
}

DirectoryKey = Literal["ordering_doctor", "referring", "pcp", "facility"]
PEOPLE_KEYS: tuple[DirectoryKey, ...] = ("ordering_doctor", "referring", "pcp")

MARK_PREFIX: dict[DirectoryKey, str] = {
    "ordering_doctor": "doctor:",
    "referring": "referring:",
    "pcp": "pcp:",
    "facility": "facility:",
}
"""The case mark that links an entry of the directory: `doctor:<id>` and so on. The first
and the last are the ones the reading step has always set."""

FIELDS: dict[DirectoryKey, tuple[str, str]] = {
    "ordering_doctor": ("physician_name", "physician_npi"),
    "referring": ("referring_name", "referring_npi"),
    "pcp": ("pcp_name", "pcp_npi"),
    "facility": ("facility_name", "facility_npi"),
}
"""The name and NPI fields read from the fax for each."""

SKIPPED = "skip:"
"""A case mark `skip:<key>`: a person chose to leave this decision out."""
CHOSEN = "chosen:"
"""A case mark `chosen:<key>`: a person made this match (not code)."""
BRANCH_MARK = "branch:"
"""A case mark `branch:<id>`: the branch a person chose for this order."""


@dataclass(frozen=True, slots=True)
class Decision:
    key: DecisionKey
    state: DecisionState
    why: str
    from_fax: str = ""
    """What the fax says, for the screen: a name and an NPI. Empty when it says nothing."""
    in_system: str = ""
    """What it is matched to in the system: a directory entry, a branch, a payer."""
    entry_id: str = ""
    """The id of what it is matched to, when there is one."""
    can_create: bool = False
    """The fax gives enough to add a new directory entry from it (a name and a valid NPI)."""

    @property
    def label(self) -> str:
        return DECISION_LABEL[self.key]


@dataclass(frozen=True, slots=True)
class Decisions:
    items: tuple[Decision, ...]

    def count(self, state: DecisionState) -> int:
        return sum(1 for item in self.items if item.state == state)

    @property
    def needed(self) -> tuple[Decision, ...]:
        return tuple(item for item in self.items if item.state == "needed")

    @property
    def headline(self) -> str:
        """Like "7 decisions: 1 needed, 4 automatic, 1 by a person, 1 skipped"."""
        parts = [
            f"{self.count('needed')} needed",
            f"{self.count('auto')} automatic",
        ]
        if self.count("person"):
            parts.append(f"{self.count('person')} by a person")
        if self.count("skipped"):
            parts.append(f"{self.count('skipped')} skipped")
        if self.count("pending"):
            parts.append(f"{self.count('pending')} not reached yet")
        total = len(self.items)
        return f"{total} decision{'s' if total != 1 else ''}: {', '.join(parts)}"

    @property
    def blocking_words(self) -> str:
        """Why the order cannot be approved, or empty when it can."""
        needed = self.needed
        if not needed:
            return ""
        names = ", ".join(item.label.lower() for item in needed)
        return (
            f"{len(needed)} decision{'s' if len(needed) != 1 else ''} still need"
            f"{'s' if len(needed) == 1 else ''} a person: {names}. Resolve "
            f"{'it' if len(needed) == 1 else 'them'} under Decisions, then approve."
        )


def marked_value(marks: frozenset[str], prefix: str) -> str:
    return next(
        (mark.removeprefix(prefix) for mark in sorted(marks) if mark.startswith(prefix)), ""
    )


def directory_decision(
    key: DirectoryKey,
    *,
    fax_name: str,
    fax_npi: str,
    npi_valid: bool,
    matched_label: str,
    matched_id: str,
    matched_by: str,
    marks: frozenset[str],
    open_question: bool,
    reached: bool,
) -> Decision:
    """A doctor or facility decision. `matched_by` says how code found the entry ("NPI",
    "name and a phone or fax number"), empty when it was linked before."""
    shown = " · NPI ".join(part for part in (fax_name.strip(), fax_npi.strip()) if part)
    can_create = bool(fax_name.strip() and npi_valid)
    optional = key != "ordering_doctor"
    if f"{SKIPPED}{key}" in marks:
        return Decision(key, "skipped", "A person chose to leave it out.", shown)
    if not reached:
        return Decision(key, "pending", "Read once the fields are settled.", shown)
    if open_question:
        return Decision(
            key,
            "needed",
            "The fax and your directory differ. Answer it under Needs you.",
            shown,
            matched_label,
            matched_id,
        )
    if matched_id:
        if f"{CHOSEN}{key}" in marks:
            return Decision(key, "person", "Chosen by a person.", shown, matched_label, matched_id)
        why = (
            f"Found in your directory by {matched_by}."
            if matched_by
            else "Linked to your directory when the fax was read."
        )
        return Decision(key, "auto", why, shown, matched_label, matched_id)
    if not shown:
        if optional:
            return Decision(key, "auto", "None named on the fax: nothing to match.")
        return Decision(
            key,
            "needed",
            "No ordering doctor was read from the fax. Choose one from your directory.",
        )
    return Decision(
        key,
        "needed",
        "Not found in your directory. Choose an entry, create it from the fax, or skip it.",
        shown,
        can_create=can_create,
    )


def summary(items: Sequence[Decision]) -> Decisions:
    order = {key: at for at, key in enumerate(DECISION_KEYS)}
    return Decisions(tuple(sorted(items, key=lambda item: order[item.key])))
