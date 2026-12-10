"""Teams of an organization's people, and whose work a person sees through them.

A team has a name, members and an optional manager, who is one of the organization's
people (not necessarily a member of the team). A person may be in several teams. A team is
never deleted: an inactive team keeps its members for the records that name it, but it no
longer widens anyone's view and cannot be given new work.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_TEAMS = 200
MAX_MEMBERS = 500
NAME_MAX = 80
DESCRIPTION_MAX = 500


@dataclass(frozen=True, slots=True)
class Team:
    id: UUID
    tenant_id: UUID
    name: str
    description: str
    manager_user_id: UUID | None
    active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class TeamMember:
    team_id: UUID
    user_id: UUID
    added_at: datetime
    added_by: UUID | None


def clean_team_name(raw: str) -> str:
    cleaned = " ".join(raw.split())
    if not cleaned:
        raise ValidationError("enter a name for the team")
    if len(cleaned) > NAME_MAX:
        raise ValidationError(f"a team name is at most {NAME_MAX} characters")
    return cleaned


def clean_team_description(raw: str) -> str:
    cleaned = " ".join(raw.split())
    if len(cleaned) > DESCRIPTION_MAX:
        raise ValidationError(f"a description is at most {DESCRIPTION_MAX} characters")
    return cleaned


def people_in_view(
    user_id: UUID,
    *,
    teams: Iterable[Team],
    members: Iterable[TeamMember],
) -> frozenset[UUID]:
    """Whose work this person sees through teams: themselves, everyone in an active team
    they are in, and everyone in an active team they manage."""
    active = {team.id: team for team in teams if team.active}
    by_team: dict[UUID, set[UUID]] = {}
    for member in members:
        if member.team_id in active:
            by_team.setdefault(member.team_id, set()).add(member.user_id)
    seen: set[UUID] = {user_id}
    for team_id, team in active.items():
        people = by_team.get(team_id, set())
        if user_id in people or team.manager_user_id == user_id:
            seen |= people
            if team.manager_user_id is not None:
                seen.add(team.manager_user_id)
    return frozenset(seen)
