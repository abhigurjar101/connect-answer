"""The HCPCS and ICD-10 code tables as an organization keeps them (the old Billing Setup's
"HCPCS / CPT Code" and "ICD-10 Code" pages).

The codes come from CMS's files (`hcpcs.py`, `icd.py`); the organization adds its own
fields to a code (a HCPCS code's category, type, legacy id and whether it is a penalty
code; an ICD-10 code's category, its own wording and the days it may be used), switches a
code off, or adds a code the file does not hold yet. A load of a new file changes CMS's
wording of a code and never the organization's fields; a code added by hand stays when a
file without it is loaded. Business reference text; no patient data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from connect.modules.reference.domain.hcpcs import MAX_LONG
from connect.modules.reference.domain.icd import MAX_DESCRIPTION, dotted, is_code
from connect.platform.common.errors import ValidationError

MAX_FIELD = 120
MAX_SHORT_DESCRIPTION = 400
_HCPCS = re.compile(r"^[A-Z0-9]{5}$")
"""A HCPCS Level II code (a letter and four digits) or a CPT code (five characters)."""


@dataclass(frozen=True, slots=True)
class HcpcsEntry:
    code: str
    short_description: str
    long_description: str = ""
    penalty: bool = False
    """Used as a penalty code (billing's penalty charges name it)."""
    category: str = ""
    """A code of the reference `hcpcs_category` list."""
    kind: str = ""
    """A code of the reference `hcpcs_type` list."""
    legacy_code: str = ""
    active: bool = True
    by_hand: bool = False
    """Added by a person, not by a load of CMS's file."""
    pricing_indicator: str = ""
    terminated_on: date | None = None
    created_at: datetime | None = None
    created_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class IcdEntry:
    code: str
    """With its dot, such as `G47.33`."""
    description: str
    """The system description (CMS's wording)."""
    billable: bool = True
    category: str = ""
    """A code of the reference `icd_category` list."""
    user_description: str = ""
    """The organization's own wording, shown beside CMS's."""
    starts_on: date | None = None
    ends_on: date | None = None
    active: bool = True
    by_hand: bool = False
    created_at: datetime | None = None
    created_by: UUID | None = None


def _text(value: str, what: str, most: int = MAX_FIELD) -> str:
    text = " ".join(value.split())
    if len(text) > most:
        raise ValidationError(f"the {what} is at most {most} characters")
    return text


def clean_hcpcs_code(value: str) -> str:
    code = "".join(value.split()).upper()
    if not _HCPCS.match(code):
        raise ValidationError("a HCPCS or CPT code is five letters and digits, such as E0601")
    return code


def clean_hcpcs(entry: HcpcsEntry) -> HcpcsEntry:
    short = _text(entry.short_description, "description", MAX_SHORT_DESCRIPTION)
    if not short:
        raise ValidationError("say what the code is")
    return HcpcsEntry(
        code=clean_hcpcs_code(entry.code),
        short_description=short,
        long_description=entry.long_description.strip()[:MAX_LONG],
        penalty=entry.penalty,
        category=_text(entry.category, "category"),
        kind=_text(entry.kind, "type"),
        legacy_code=_text(entry.legacy_code, "legacy id"),
        active=entry.active,
        by_hand=entry.by_hand,
        pricing_indicator=entry.pricing_indicator,
        terminated_on=entry.terminated_on,
        created_at=entry.created_at,
        created_by=entry.created_by,
    )


def clean_icd_code(value: str) -> str:
    if not is_code(value):
        raise ValidationError(
            "an ICD-10 code is a letter, a digit and up to five more, such as G47.33"
        )
    return dotted(value)


def clean_icd(entry: IcdEntry) -> IcdEntry:
    description = _text(entry.description, "system description", MAX_DESCRIPTION)
    if not description:
        raise ValidationError("give the system description")
    if entry.starts_on and entry.ends_on and entry.ends_on < entry.starts_on:
        raise ValidationError("the end date is before the start date")
    return IcdEntry(
        code=clean_icd_code(entry.code),
        description=description,
        billable=entry.billable,
        category=_text(entry.category, "category"),
        user_description=_text(entry.user_description, "user description", MAX_DESCRIPTION),
        starts_on=entry.starts_on,
        ends_on=entry.ends_on,
        active=entry.active,
        by_hand=entry.by_hand,
        created_at=entry.created_at,
        created_by=entry.created_by,
    )
