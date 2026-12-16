"""Tenant route permission declarations for the Universal Import Engine (D35)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.platform.auth.permissions import granted_level, needs
from connect.platform.security.catalog import (
    IMPORTING_CHANGE,
    IMPORTING_CUSTOM_FIELDS,
    IMPORTING_ROLLBACK,
    IMPORTING_SEE,
    Level,
)

SEE = needs(IMPORTING_SEE, Level.READ)
CHANGE = needs(IMPORTING_CHANGE, Level.WRITE)
ROLLBACK = needs(IMPORTING_ROLLBACK, Level.WRITE)


async def can_manage_custom_fields(session: AsyncSession, user_id: UUID) -> bool:
    """Whether the caller holds `importing.custom_fields` at WRITE level."""
    return await granted_level(session, user_id, IMPORTING_CUSTOM_FIELDS) >= Level.WRITE
