"""The organization's own Medicare ZIP codes (the old "Medicare State Zip Code" table).

Each row names a ZIP code's state, the Medicare region, the competitive bidding area (CBA)
and its name, and whether the ZIP is rural. A row may belong to one fee schedule or, with
none, to every Medicare schedule. The rural answer of an active row wins over the public
rural ZIP file when the Medicare allowed amount is looked up. Rows are switched off, never
deleted. Business reference data; no patient data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_TEXT = 120
_STATE = re.compile(r"^[A-Z]{2}$")
_ZIP = re.compile(r"^[0-9]{5}(-[0-9]{4})?$")


@dataclass(frozen=True, slots=True)
class MedicareZip:
    id: UUID
    tenant_id: UUID
    state: str
    zip: str
    """Five digits, or ZIP+4 as 12345-6789."""
    created_at: datetime
    updated_at: datetime
    region: str = ""
    cba: str = ""
    cba_name: str = ""
    rural: bool = False
    schedule_id: UUID | None = None
    """The fee schedule the row is for. None: every Medicare schedule."""
    active: bool = True
    created_by: UUID | None = None
    updated_by: UUID | None = None

    @property
    def zip5(self) -> str:
        return self.zip[:5]


def clean_state(value: str) -> str:
    state = value.strip().upper()
    if not _STATE.match(state):
        raise ValidationError("the state is two letters, such as KY")
    return state


def clean_zip(value: str) -> str:
    text = "".join(value.split())
    if len(text) == 9 and text.isdigit():
        text = f"{text[:5]}-{text[5:]}"
    if not _ZIP.match(text):
        raise ValidationError("the ZIP code is five digits, or ZIP+4 as 12345-6789")
    return text


def _text(value: str, what: str) -> str:
    text = " ".join(value.split())
    if len(text) > MAX_TEXT:
        raise ValidationError(f"the {what} is at most {MAX_TEXT} characters")
    return text


def clean_medicare_zip(row: MedicareZip) -> MedicareZip:
    return MedicareZip(
        id=row.id,
        tenant_id=row.tenant_id,
        state=clean_state(row.state),
        zip=clean_zip(row.zip),
        created_at=row.created_at,
        updated_at=row.updated_at,
        region=_text(row.region, "region"),
        cba=_text(row.cba, "CBA").upper(),
        cba_name=_text(row.cba_name, "CBA name"),
        rural=row.rural,
        schedule_id=row.schedule_id,
        active=row.active,
        created_by=row.created_by,
        updated_by=row.updated_by,
    )
