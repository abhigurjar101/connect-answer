"""Teams, as other modules ask about them.

`identity` keeps the organization's teams and their managers. CRM asks whose accounts a rep
sees (C9), and the work queue asks which teams a person is in and whether a team can take a
task. Neither imports identity; the host wires its `TeamDirectory` on the tenant's session.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.application.administration import TeamDirectory
from connect.modules.identity.infrastructure.administration import SqlTeamStore


def team_directory(session: AsyncSession) -> TeamDirectory:
    return TeamDirectory(SqlTeamStore(session))
