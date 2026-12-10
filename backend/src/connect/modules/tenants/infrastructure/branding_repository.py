"""Branding and short links in the organization's database; short codes in the platform's
shared registry (code to organization only)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.domain.branding import Branding, ShortLink

_LINK_COLUMNS = "tenant_id, code, target, label, created_by, created_at, expires_at, disabled, uses"


def _link(row: Any) -> ShortLink:
    return ShortLink(
        tenant_id=row.tenant_id,
        code=row.code,
        target=row.target,
        label=row.label,
        created_by=row.created_by,
        created_at=row.created_at,
        expires_at=row.expires_at,
        disabled=row.disabled,
        uses=int(row.uses),
    )


class SqlBrandingStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def branding(self, tenant_id: UUID) -> Branding | None:
        row = (
            await self._session.execute(
                text(
                    "SELECT display_name, accent_color, support_email, support_phone, "
                    "portal_welcome FROM organization_branding WHERE tenant_id = :t"
                ),
                {"t": tenant_id},
            )
        ).first()
        if row is None:
            return None
        return Branding(
            display_name=row.display_name,
            accent_color=row.accent_color,
            support_email=row.support_email,
            support_phone=row.support_phone,
            portal_welcome=row.portal_welcome,
        )

    async def save_branding(
        self, tenant_id: UUID, branding: Branding, *, by: UUID, now: datetime
    ) -> None:
        await self._session.execute(
            text(
                "INSERT INTO organization_branding (tenant_id, display_name, accent_color, "
                "support_email, support_phone, portal_welcome, updated_at, updated_by) "
                "VALUES (:t, :n, :c, :e, :p, :w, :at, :by) ON CONFLICT (tenant_id) DO UPDATE SET "
                "display_name = :n, accent_color = :c, support_email = :e, support_phone = :p, "
                "portal_welcome = :w, updated_at = :at, updated_by = :by"
            ),
            {
                "t": tenant_id,
                "n": branding.display_name,
                "c": branding.accent_color,
                "e": branding.support_email,
                "p": branding.support_phone,
                "w": branding.portal_welcome,
                "at": now,
                "by": by,
            },
        )

    async def links(self, tenant_id: UUID) -> list[ShortLink]:
        found = await self._session.execute(
            text(
                f"SELECT {_LINK_COLUMNS} FROM organization_short_links WHERE tenant_id = :t "
                "ORDER BY created_at DESC"
            ),
            {"t": tenant_id},
        )
        return [_link(row) for row in found]

    async def link(self, tenant_id: UUID, code: str) -> ShortLink | None:
        row = (
            await self._session.execute(
                text(
                    f"SELECT {_LINK_COLUMNS} FROM organization_short_links "
                    "WHERE tenant_id = :t AND code = :c"
                ),
                {"t": tenant_id, "c": code},
            )
        ).first()
        return _link(row) if row is not None else None

    async def add_link(self, link: ShortLink) -> None:
        await self._session.execute(
            text(
                f"INSERT INTO organization_short_links ({_LINK_COLUMNS}) "
                "VALUES (:t, :c, :target, :label, :by, :at, :exp, :off, :uses)"
            ),
            {
                "t": link.tenant_id,
                "c": link.code,
                "target": link.target,
                "label": link.label,
                "by": link.created_by,
                "at": link.created_at,
                "exp": link.expires_at,
                "off": link.disabled,
                "uses": link.uses,
            },
        )

    async def save_link(self, link: ShortLink) -> None:
        await self._session.execute(
            text(
                "UPDATE organization_short_links SET disabled = :off, uses = :uses "
                "WHERE tenant_id = :t AND code = :c"
            ),
            {"t": link.tenant_id, "c": link.code, "off": link.disabled, "uses": link.uses},
        )


class SqlLinkRegistry:
    """`platform_short_codes` on the platform database."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def claim(self, code: str, tenant_id: UUID, now: datetime) -> bool:
        found = await self._session.execute(
            text(
                "INSERT INTO platform_short_codes (code, tenant_id, created_at) "
                "VALUES (:c, :t, :at) ON CONFLICT (code) DO NOTHING RETURNING code"
            ),
            {"c": code, "t": tenant_id, "at": now},
        )
        return found.first() is not None

    async def owner(self, code: str) -> UUID | None:
        return (
            await self._session.execute(
                text("SELECT tenant_id FROM platform_short_codes WHERE code = :c"), {"c": code}
            )
        ).scalar_one_or_none()
