"""Facility groups and the links between doctors and facilities.

A group gathers places that belong together, such as the facilities of one hospital
system or the nursing homes one rep covers. A place may be in any number of groups. A
group is never deleted: deactivating it keeps its members and stops offering it.

A link says a doctor works at a place. A doctor may work at many places and a place has
many doctors; one of a doctor's links may be marked as the main one. Removing a link only
says they no longer work there: both entries stay.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID

from connect.modules.directory.domain.details import GroupDetails, clean_group_details
from connect.platform.common.errors import ValidationError

MAX_GROUP_NAME = 120
MAX_NOTE = 500


@dataclass(frozen=True, slots=True)
class PlaceGroup:
    id: UUID
    tenant_id: UUID
    name: str
    created_at: datetime
    updated_at: datetime
    notes: str = ""
    active: bool = True
    created_by: UUID | None = None
    updated_by: UUID | None = None
    place_count: int = 0
    """How many places are in it, as read; not stored."""
    details: GroupDetails = field(default_factory=GroupDetails)
    """The group's code, phone, fax and email."""


def clean_group(group: PlaceGroup) -> PlaceGroup:
    name = " ".join(group.name.split())
    if not name:
        raise ValidationError("a group needs a name")
    if len(name) > MAX_GROUP_NAME:
        raise ValidationError(f"a group's name is at most {MAX_GROUP_NAME} characters")
    return replace(
        group,
        name=name,
        notes=group.notes.strip()[:2000],
        details=clean_group_details(group.details),
    )


def group_duplicate(group: PlaceGroup, others: list[PlaceGroup]) -> None:
    """Two groups do not share a name (case aside)."""
    for other in others:
        if other.id != group.id and other.name.casefold() == group.name.casefold():
            raise ValidationError(f"there is already a group called {other.name}")


@dataclass(frozen=True, slots=True)
class PlaceLink:
    """A doctor works at a place."""

    tenant_id: UUID
    person_id: UUID
    place_id: UUID
    created_at: datetime
    main: bool = False
    """The doctor's main place. At most one per doctor."""
    note: str = ""
    """What they do there, such as "Tuesdays only"."""
    created_by: UUID | None = None


def clean_link(link: PlaceLink) -> PlaceLink:
    note = " ".join(link.note.split())
    if len(note) > MAX_NOTE:
        raise ValidationError(f"a note on a link is at most {MAX_NOTE} characters")
    return replace(link, note=note)
