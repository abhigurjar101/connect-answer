"""Every saved wording of a template, and its approval (t_0107).

Each save of a client's wording (a doctor request, a patient message, any module's template)
keeps a version: its words, who saved it and when. A person with the approve permission
records an approval of a version; it is never the person who saved it.

The organization's switch "new wording is used only once approved" is off for every
organization. Off, a save is used at once, as it always was, and is kept as a version in
use. On, a save waits: the wording in use stays until a person approves the waiting version,
which then goes into use. The switch never stops a message: a template whose wording waits
keeps sending the wording it used before.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ConflictError, PermissionDeniedError

VersionState = Literal["in_use", "waiting", "replaced"]
STATE_LABEL: dict[str, str] = {
    "in_use": "In use",
    "waiting": "Waiting for approval",
    "replaced": "Replaced",
}
MAX_NOTE = 500


@dataclass(frozen=True, slots=True)
class TemplateVersion:
    tenant_id: UUID
    owner: str
    key: str
    channel: str
    version: int
    body: str
    """Empty means the built-in wording."""
    state: VersionState
    saved_at: datetime
    saved_by: UUID | None = None
    approved_at: datetime | None = None
    approved_by: UUID | None = None
    approval_note: str = ""

    @property
    def approved(self) -> bool:
        return self.approved_at is not None


@dataclass(frozen=True, slots=True)
class ApprovalSetting:
    tenant_id: UUID
    approved_only: bool = False
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def approve(version: TemplateVersion, *, by: UUID, at: datetime, note: str) -> TemplateVersion:
    if version.approved:
        raise ConflictError("this version is already approved")
    if version.state == "replaced":
        raise ConflictError("a replaced version is not approved; approve the one in use")
    if version.saved_by is not None and version.saved_by == by:
        raise PermissionDeniedError("another person approves the wording you saved")
    return replace(
        version,
        approved_at=at,
        approved_by=by,
        approval_note=" ".join(note.split())[:MAX_NOTE],
    )
