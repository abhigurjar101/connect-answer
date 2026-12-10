"""Screening a doctor against public exclusion lists (the OIG's LEIE; SAM.gov later).

Each screening is kept with the day it was done; the newest is the doctor's status. A
lookup never decides on its own that a doctor is excluded (master prompt 3A: "do not label
a provider fraudulent or deceased solely on a failed lookup"):

- `no_match`: nobody on the list as read matched the doctor's NPI or name. It is not a
  statement that the doctor may order or bill.
- `possible_match`: an entry has the same NPI or the same name. A person reviews it; a
  name match may be someone else.
- `not_checked`: the lookup failed or is not set up. A person reviews it.
- `confirmed` / `cleared`: a person's own review of a possible match or a failed lookup,
  with their note.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

ListSource = Literal["oig_leie", "sam"]
Outcome = Literal["no_match", "possible_match", "not_checked", "confirmed", "cleared"]
REVIEWABLE: frozenset[Outcome] = frozenset({"possible_match", "not_checked"})
"""Outcomes a person reviews; each raises a review item."""
SOURCE_LABELS: dict[ListSource, str] = {
    "oig_leie": "OIG exclusion list (LEIE)",
    "sam": "SAM.gov exclusions",
}
MAX_NOTE = 1000
MAX_MATCHES = 20


@dataclass(frozen=True, slots=True)
class ListedEntry:
    """A list's own public values for an entry that may be the doctor."""

    last_name: str = ""
    first_name: str = ""
    organization: str = ""
    npi: str = ""
    specialty: str = ""
    state: str = ""
    exclusion_type: str = ""
    excluded_on: str = ""
    reinstated_on: str = ""
    matched_by: str = ""


@dataclass(frozen=True, slots=True)
class ExclusionCheck:
    id: UUID
    tenant_id: UUID
    person_id: UUID
    source: ListSource
    outcome: Outcome
    checked_at: datetime
    reason: str = ""
    matches: tuple[ListedEntry, ...] = ()
    list_date: str = ""
    checked_by: UUID | None = None
    """None when the scheduled screening did it."""
    review_item_id: UUID | None = None
    reviews_check_id: UUID | None = None
    """For a person's review: the screening it settles."""

    @property
    def needs_review(self) -> bool:
        return self.outcome in REVIEWABLE


def judge(matches: tuple[ListedEntry, ...]) -> tuple[Outcome, str]:
    """What a lookup that answered means. Never more than "possible": a person decides."""
    if not matches:
        return "no_match", "Nobody on the list matched the NPI or name."
    by_npi = sum(1 for item in matches if item.matched_by == "npi")
    if by_npi:
        return "possible_match", (
            f"{by_npi} list {'entry has' if by_npi == 1 else 'entries have'} the same NPI."
            " A person checks it before anything changes."
        )
    return "possible_match", (
        f"{len(matches)} list {'entry has' if len(matches) == 1 else 'entries have'} the same"
        " name but no NPI; it may be someone else. A person checks it."
    )


def clean_review(decision: str, note: str) -> tuple[Outcome, str]:
    """A person's review: `confirmed` (the doctor is the one listed) or `cleared` (not the
    doctor, or the failed lookup was done another way), with a note saying why."""
    if decision not in ("confirmed", "cleared"):
        raise ValidationError("choose confirmed or cleared")
    text = " ".join(note.split())
    if not text:
        raise ValidationError("write why")
    if len(text) > MAX_NOTE:
        raise ValidationError(f"a note can be at most {MAX_NOTE:,} characters")
    return ("confirmed" if decision == "confirmed" else "cleared"), text
