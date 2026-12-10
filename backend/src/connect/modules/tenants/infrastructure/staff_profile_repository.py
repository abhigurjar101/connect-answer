"""People's work profiles, by email, in the organization's own database (t_0086)."""

from __future__ import annotations

import json
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.domain.staff_profile import (
    StaffProfile,
    staff_profile_of,
    stored_staff_profile,
)


class SqlStaffProfileStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID, email: str) -> StaffProfile | None:
        value = await self._session.scalar(
            text(
                "SELECT details FROM tenant_staff_profiles"
                " WHERE tenant_id = :tenant AND email = :email"
            ),
            {"tenant": tenant_id, "email": email},
        )
        return None if value is None else staff_profile_of(value)

    async def save(
        self, tenant_id: UUID, email: str, profile: StaffProfile, *, by: UUID, now: datetime
    ) -> None:
        await self._session.execute(
            text(
                "INSERT INTO tenant_staff_profiles (tenant_id, email, details, updated_at,"
                " updated_by) VALUES (:tenant, :email, CAST(:details AS jsonb), :now, :by)"
                " ON CONFLICT (tenant_id, email) DO UPDATE SET details = EXCLUDED.details,"
                " updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by"
            ),
            {
                "tenant": tenant_id,
                "email": email,
                "details": json.dumps(stored_staff_profile(profile)),
                "now": now,
                "by": by,
            },
        )
