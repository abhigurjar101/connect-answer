"""Role and person permission levels in the organization's own database (D30, D35)."""

from collections.abc import Mapping
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.security.catalog import Level

# Only active functionalities, as the route check counts them.
_ROLE = text(
    "SELECT rp.functionality_code, rp.level FROM role_permission rp"
    " JOIN auth_functionality f ON f.code = rp.functionality_code AND f.is_active"
    " WHERE rp.role_code = :role"
)
_PERSON = text("SELECT functionality_code, level FROM user_permission WHERE user_id = :user")
_SET = text(
    "INSERT INTO user_permission (user_id, functionality_code, level, granted_by, created_at)"
    " VALUES (:user, :code, :level, :by, now())"
    " ON CONFLICT (user_id, functionality_code)"
    " DO UPDATE SET level = EXCLUDED.level, granted_by = EXCLUDED.granted_by,"
    " created_at = EXCLUDED.created_at"
)
_CLEAR = text("DELETE FROM user_permission WHERE user_id = :user AND functionality_code = :code")


class SqlPermissionStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def role_levels(self, role: str) -> Mapping[str, Level]:
        rows = await self._session.execute(_ROLE, {"role": role})
        return {code: Level(level) for code, level in rows}

    async def person_levels(self, user_id: UUID) -> Mapping[str, Level]:
        rows = await self._session.execute(_PERSON, {"user": user_id})
        return {code: Level(level) for code, level in rows}

    async def set_person_level(
        self, user_id: UUID, code: str, level: Level, *, granted_by: UUID
    ) -> None:
        await self._session.execute(
            _SET, {"user": user_id, "code": code, "level": int(level), "by": granted_by}
        )

    async def clear_person_level(self, user_id: UUID, code: str) -> None:
        await self._session.execute(_CLEAR, {"user": user_id, "code": code})
