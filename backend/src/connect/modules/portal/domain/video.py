"""Video visits: a staff member starts one from a patient's record or an appointment, and the
patient joins from a secure link. Pure rules; no framework."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

VisitStatus = Literal["open", "ended"]

VIDEO_PURPOSE = "portal.video"
VIDEO_RECORD = "portal_video_visit"
LINK_DAYS = 1
"""The patient's link works for a day, and only while the visit is open."""
PASS_MINUTES = 120
MAX_PEOPLE = 4


def room_name(visit_id: UUID) -> str:
    """The room's name at the video vendor: no patient detail, only the visit's id."""
    return f"visit-{visit_id.hex}"


@dataclass(frozen=True, slots=True)
class VideoVisit:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    appointment_id: UUID | None
    room_name: str
    room_id: str
    link_id: UUID | None
    status: VisitStatus
    created_at: datetime
    created_by: UUID
    joined_at: datetime | None = None
    """When the patient first joined."""
    ended_at: datetime | None = None
    ended_by: UUID | None = None

    @property
    def open(self) -> bool:
        return self.status == "open"
