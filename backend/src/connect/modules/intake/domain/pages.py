"""The versions of a fax file, and when its pages may be changed.

A page edit never changes or deletes a file. It writes a new one, and the fax points at
the newest. The first version is the file as it arrived: the original. Undo goes back one
step by adding a version that brings an earlier file back, so the history only grows.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.case import Case, Fax
from connect.modules.intake.domain.workflow import Stage

FaxEdit = Literal[
    "received", "rotate", "delete", "split", "split_off", "merge", "redact", "undo", "crop"
]
FAX_EDITS: tuple[FaxEdit, ...] = (
    "received",
    "rotate",
    "delete",
    "split",
    "split_off",
    "merge",
    "redact",
    "undo",
    "crop",
)

EDIT_LABEL: dict[FaxEdit, str] = {
    "received": "As it arrived",
    "rotate": "Page turned",
    "delete": "Page deleted",
    "split": "Pages split off",
    "split_off": "Split from another fax",
    "merge": "Another fax added",
    "redact": "Area redacted",
    "undo": "Undo",
    "crop": "Page cropped",
}

# An order made from the fax may still be at these stages when its pages change: nothing
# has been done with what was read yet, so the fax is simply sorted and read again.
OPEN_STAGES: frozenset[Stage] = frozenset({"sort", "read"})

STARTED = (
    "Work on an order from this fax has gone past reading, so its pages can no longer be "
    "changed. Change the order instead, or reject the fax and add a corrected one."
)


@dataclass(frozen=True, slots=True)
class FaxVersion:
    """One file of a fax: who made it, when, and how."""

    tenant_id: UUID
    fax_id: UUID
    number: int
    """1 is the file as it arrived."""
    action: FaxEdit
    file_key: str
    content_type: str
    page_count: int
    made_at: datetime
    made_by: UUID | None = None
    """None for the file as it arrived."""
    previous: int | None = None
    """The version that was in force before this one. None for the first."""
    restores: int | None = None
    """For an undo: the version whose file it brings back."""
    other_fax_id: UUID | None = None
    """For a split, the new fax; for a merge, the fax that was added."""
    detail: str = ""
    """What was done, in plain words. Never any patient detail."""
    restricted: bool = False
    """A later version is a redaction, so this one still shows what it painted over. Its
    pages need `documents.originals.see` (documents decides)."""


def first_version(fax: Fax) -> FaxVersion:
    """The file as it arrived, for a fax that has no recorded versions yet."""
    return FaxVersion(
        tenant_id=fax.tenant_id,
        fax_id=fax.id,
        number=1,
        action="split_off" if fax.split_from else "received",
        file_key=fax.file_key,
        content_type=fax.content_type,
        page_count=fax.page_count,
        made_at=fax.received_at,
    )


def history(fax: Fax, versions: Iterable[FaxVersion]) -> tuple[FaxVersion, ...]:
    """Every version, oldest first. A fax never edited has its original only."""
    found = tuple(sorted(versions, key=lambda version: version.number))
    return found or (first_version(fax),)


def in_force(versions: Sequence[FaxVersion]) -> FaxVersion:
    """The edit whose file the fax uses now. For an undo, the version it brought back."""
    by_number = {version.number: version for version in versions}
    latest = versions[-1]
    while latest.action == "undo" and latest.restores in by_number:
        latest = by_number[latest.restores]
    return latest


def undo_step(versions: Sequence[FaxVersion]) -> tuple[FaxVersion, FaxVersion] | None:
    """The edit an undo takes back, and the version it goes back to. None at the start."""
    by_number = {version.number: version for version in versions}
    edit = in_force(versions)
    if edit.previous is None or edit.previous not in by_number:
        return None
    # `previous` always names an edit, never an undo: it is taken from `in_force`.
    return edit, by_number[edit.previous]


def blocking(cases: Iterable[Case]) -> tuple[Case, ...]:
    """Orders from the fax whose work has gone past reading."""
    return tuple(case for case in cases if case.stage not in OPEN_STAGES)


def page_list(pages: Iterable[int]) -> str:
    """Page numbers in words: "page 3", "pages 3 to 5", "pages 1, 4 and 6"."""
    numbers = sorted(set(pages))
    if len(numbers) == 1:
        return f"page {numbers[0]}"
    if numbers == list(range(numbers[0], numbers[-1] + 1)):
        return f"pages {numbers[0]} to {numbers[-1]}"
    return "pages " + ", ".join(str(n) for n in numbers[:-1]) + f" and {numbers[-1]}"
