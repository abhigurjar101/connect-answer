"""Preferences in the organization's own database (t_0077)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class SqlPreferenceStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def person(self, user_id: UUID) -> dict[str, str]:
        rows = await self._session.execute(
            text("SELECT key, value FROM identity_person_preferences WHERE user_id = :user"),
            {"user": user_id},
        )
        return {str(key): str(value) for key, value in rows.all()}

    async def organization(self) -> dict[str, str]:
        rows = await self._session.execute(
            text("SELECT key, value FROM identity_organization_preferences")
        )
        return {str(key): str(value) for key, value in rows.all()}

    async def set_person(
        self, user_id: UUID, key: str, value: str | None, *, now: datetime
    ) -> None:
        if value is None:
            await self._session.execute(
                text(
                    "DELETE FROM identity_person_preferences WHERE user_id = :user AND key = :key"
                ),
                {"user": user_id, "key": key},
            )
            return
        await self._session.execute(
            text(
                "INSERT INTO identity_person_preferences (user_id, key, value, updated_at)"
                " VALUES (:user, :key, :value, :now)"
                " ON CONFLICT (user_id, key) DO UPDATE"
                " SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at"
            ),
            {"user": user_id, "key": key, "value": value, "now": now},
        )

    async def set_organization(
        self, key: str, value: str | None, *, by: UUID, now: datetime
    ) -> None:
        if value is None:
            await self._session.execute(
                text("DELETE FROM identity_organization_preferences WHERE key = :key"),
                {"key": key},
            )
            return
        await self._session.execute(
            text(
                "INSERT INTO identity_organization_preferences (key, value, updated_at, updated_by)"
                " VALUES (:key, :value, :now, :by)"
                " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,"
                " updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by"
            ),
            {"key": key, "value": value, "now": now, "by": by},
        )
