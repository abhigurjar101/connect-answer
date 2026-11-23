"""Names and addresses of account holders, for other modules to show."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.infrastructure.models import UserRow
from connect.platform.tenancy.directory import PersonSummary


class SqlPeopleDirectory:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def describe(self, user_ids: list[UUID]) -> dict[UUID, PersonSummary]:
        if not user_ids:
            return {}
        rows = await self._session.scalars(select(UserRow).where(UserRow.id.in_(user_ids)))
        return {
            row.id: PersonSummary(user_id=row.id, email=row.email, full_name=row.full_name)
            for row in rows
        }

    async def find_by_email(self, email: str) -> PersonSummary | None:
        row = await self._session.scalar(
            select(UserRow).where(UserRow.email == email.strip().lower())
        )
        if row is None:
            return None
        return PersonSummary(user_id=row.id, email=row.email, full_name=row.full_name)
