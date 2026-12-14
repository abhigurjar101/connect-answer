"""Who an intake order can be assigned to: the organization's members whose permissions let
them change intake orders (`intake.orders` at write). Read from the organization's own
database, where its members, their roles and their grants are kept (D30)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.infrastructure.people import SqlPeopleDirectory
from connect.modules.intake.application.ports import Worker
from connect.modules.tenants.infrastructure.setup_repository import SqlMemberStore
from connect.platform.auth.permissions import granted_levels
from connect.platform.security.catalog import INTAKE_ORDERS, Level


class IntakeWorkers:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def who(self, tenant_id: UUID) -> list[Worker]:
        members = await SqlMemberStore(self._session).list(tenant_id)
        # Every member's grant in one query, not one query for each member.
        levels = await granted_levels(
            self._session, [member.user_id for member in members], INTAKE_ORDERS
        )
        allowed = [
            member.user_id
            for member in members
            if levels.get(member.user_id, Level.DENY) >= Level.WRITE
        ]
        names = await SqlPeopleDirectory(self._session).describe(allowed)
        return [
            Worker(
                user_id,
                (names[user_id].full_name or names[user_id].email) if user_id in names else "",
            )
            for user_id in allowed
        ]
