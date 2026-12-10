"""Patient-record retention (audit row C0533): how long each kind of patient record is kept
after its last activity, and the job that finds the records past it.

The policy is the organization's own: years per record kind. It starts as a starter draft
marked "needs your review" (the years below are common starting points for a DME supplier,
not legal advice; state law, payer contracts and minors' records can need longer). The job
is off for every organization:

- off: nothing is marked. A person can still see, as a dry run, which records are past
  retention (the preview);
- on (switched on after seeing the preview, audited): each run marks the records past
  retention in a new batch and raises a "Needs you" item. A person then approves the batch
  to archive those records, or keeps some. Nothing is ever deleted by the job; deleting a
  record for good is not done here at all.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

RecordKind = Literal["patient", "document", "order", "message"]
RECORD_KINDS: tuple[RecordKind, ...] = get_args(RecordKind)
KIND_LABEL: dict[str, str] = {
    "patient": "Patient records (contacts with no activity)",
    "document": "Documents",
    "order": "Orders",
    "message": "Messages (texts, emails, faxes)",
}
DRAFT_YEARS: dict[str, int] = {"patient": 10, "document": 7, "order": 7, "message": 7}
"""Starter draft, needs your review. Medicare asks suppliers to keep records 7 years; HIPAA
documentation 6; many states ask longer for medical records and for minors."""
REVIEW_NOTE = (
    "Starter draft, needs your review: these years are common starting points, not legal "
    "advice. Your compliance lead confirms them against your state law and payer contracts."
)
MIN_YEARS = 1
MAX_YEARS = 100
MAX_PREVIEW = 1000
"""The most records one preview or one run looks at per kind."""
MAX_LISTED = 50
MarkState = Literal["marked", "archived", "kept"]
MARK_STATES: tuple[MarkState, ...] = get_args(MarkState)
NEEDS_YOU_KIND = "retention_batch"


@dataclass(frozen=True, slots=True)
class RetentionPolicy:
    tenant_id: UUID
    job_on: bool = False
    years: Mapping[str, int] = field(default_factory=lambda: dict(DRAFT_YEARS))
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @property
    def draft(self) -> bool:
        """Still the starter draft: no person has confirmed the years."""
        return self.reviewed_by is None

    def years_for(self, kind: str) -> int:
        return int(self.years.get(kind, DRAFT_YEARS[kind]))


def clean_years(years: Mapping[str, int]) -> dict[str, int]:
    cleaned = dict(DRAFT_YEARS)
    for kind, value in years.items():
        if kind not in RECORD_KINDS:
            raise ValidationError(f"{kind} is not a kind of patient record kept here")
        if not MIN_YEARS <= int(value) <= MAX_YEARS:
            raise ValidationError(f"keep {kind} records {MIN_YEARS} to {MAX_YEARS} years")
        cleaned[kind] = int(value)
    return cleaned


def cutoff(now: datetime, years: int) -> datetime:
    """The last activity before which a record is past retention."""
    try:
        return now.replace(year=now.year - years)
    except ValueError:  # 29 February
        return now.replace(year=now.year - years, day=28)


def check_switch_on(on: bool, previewed: int | None) -> None:
    if on and previewed is None:
        raise ValidationError("see the preview before switching the retention job on")


@dataclass(frozen=True, slots=True)
class PastRetention:
    """One record whose last activity is before its kind's cutoff. No patient data."""

    record_kind: RecordKind
    record_id: UUID
    last_activity: datetime


@dataclass(frozen=True, slots=True)
class RetentionMark:
    id: UUID
    tenant_id: UUID
    batch_id: UUID
    record_kind: str
    record_id: UUID
    last_activity: datetime
    marked_at: datetime
    state: MarkState = "marked"
    decided_by: UUID | None = None
    decided_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class RetentionPreview:
    """What the job would mark now: how many per kind, and the first ones."""

    cutoffs: Mapping[str, datetime]
    counts: Mapping[str, int]
    records: tuple[PastRetention, ...]
    total: int
    words: str


def preview_of(
    now: datetime, policy: RetentionPolicy, found: Mapping[str, list[PastRetention]]
) -> RetentionPreview:
    counts = {kind: len(found.get(kind, [])) for kind in RECORD_KINDS}
    total = sum(counts.values())
    listed = sorted(
        (r for kind in RECORD_KINDS for r in found.get(kind, [])),
        key=lambda r: r.last_activity,
    )
    return RetentionPreview(
        cutoffs={kind: cutoff(now, policy.years_for(kind)) for kind in RECORD_KINDS},
        counts=counts,
        records=tuple(listed[:MAX_LISTED]),
        total=total,
        words=(
            f"{total} record{'s' if total != 1 else ''} past retention would be marked for a "
            "person to approve. Nothing is deleted."
        ),
    )
