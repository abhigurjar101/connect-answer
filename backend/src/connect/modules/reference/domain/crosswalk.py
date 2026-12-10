"""The billing code crosswalk (t_0095): an old HCPCS or CPT code replaced by a new one from
a date of service.

A row says: for a date of service from `effective_from` (to `effective_to`, when given) the
old code is billed as the new one. It is read only by the "code changed for this date"
warning: the code lookups, prices and claims are unchanged. The warning names two cases:

- the old code on a date of service the row covers: the new code is to be billed;
- the new code on a date of service before the row starts: the old code is still the one.

Business reference text; no patient data.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

CrosswalkSource = Literal["person", "legacy", "file"]
CROSSWALK_SOURCES: tuple[CrosswalkSource, ...] = get_args(CrosswalkSource)
MAX_NOTE = 500
_CODE = re.compile(r"^[A-Z0-9]{5}$")


@dataclass(frozen=True, slots=True)
class CodeChange:
    id: UUID
    tenant_id: UUID
    old_code: str
    new_code: str
    effective_from: date
    created_at: datetime
    updated_at: datetime
    effective_to: date | None = None
    note: str = ""
    source: CrosswalkSource = "person"
    active: bool = True
    created_by: UUID | None = None
    updated_by: UUID | None = None

    def covers(self, day: date) -> bool:
        return (
            self.active
            and self.effective_from <= day
            and (self.effective_to is None or day <= self.effective_to)
        )


def clean_crosswalk_code(value: str, what: str) -> str:
    code = "".join(value.split()).upper()
    if not _CODE.match(code):
        raise ValidationError(f"{what} is a five-character HCPCS or CPT code")
    return code


def clean_change(change: CodeChange) -> CodeChange:
    old = clean_crosswalk_code(change.old_code, "the old code")
    new = clean_crosswalk_code(change.new_code, "the new code")
    if old == new:
        raise ValidationError("the old and the new code are different codes")
    if change.effective_to is not None and change.effective_to < change.effective_from:
        raise ValidationError("a change ends on or after the day it starts")
    note = " ".join(change.note.split())
    if len(note) > MAX_NOTE:
        raise ValidationError(f"a note is at most {MAX_NOTE} characters")
    if change.source not in CROSSWALK_SOURCES:
        raise ValidationError("a source is person, legacy or file")
    return replace(change, old_code=old, new_code=new, note=note)


def check_overlap(change: CodeChange, others: Iterable[CodeChange]) -> None:
    """An old code is replaced by one code at a time: two active rows for the same old code
    whose dates overlap are refused."""
    end = change.effective_to or date.max
    for other in others:
        if other.id == change.id or not other.active or not change.active:
            continue
        if other.old_code != change.old_code:
            continue
        if other.effective_from <= end and change.effective_from <= (
            other.effective_to or date.max
        ):
            raise ValidationError(
                f"{change.old_code} already has a change for some of these dates"
                f" (to {other.new_code} from {other.effective_from})"
            )


WarningKind = Literal["replaced", "not_yet"]


@dataclass(frozen=True, slots=True)
class CodeWarning:
    kind: WarningKind
    code: str
    """The code asked about."""
    use_code: str
    """The code to bill on that date of service."""
    effective_from: date
    effective_to: date | None
    words: str
    change_id: UUID


def code_warnings(code: str, day: date, changes: Iterable[CodeChange]) -> list[CodeWarning]:
    """The "code changed for this date" warnings for a code billed on a date of service."""
    asked = "".join(code.split()).upper()
    found: list[CodeWarning] = []
    for change in changes:
        if not change.active:
            continue
        if change.old_code == asked and change.covers(day):
            found.append(
                CodeWarning(
                    "replaced",
                    asked,
                    change.new_code,
                    change.effective_from,
                    change.effective_to,
                    f"{asked} was replaced by {change.new_code} for dates of service from"
                    f" {change.effective_from}: bill {change.new_code} for {day}",
                    change.id,
                )
            )
        elif change.new_code == asked and day < change.effective_from:
            found.append(
                CodeWarning(
                    "not_yet",
                    asked,
                    change.old_code,
                    change.effective_from,
                    change.effective_to,
                    f"{asked} replaces {change.old_code} only from {change.effective_from}:"
                    f" bill {change.old_code} for {day}",
                    change.id,
                )
            )
    return found


def code_on(code: str, day: date, changes: Iterable[CodeChange]) -> str:
    """The code to bill on a date of service, following the crosswalk once."""
    asked = "".join(code.split()).upper()
    for change in changes:
        if change.old_code == asked and change.covers(day):
            return change.new_code
    return asked
