"""Branding and short links for one organization (final parity).

Branding is in the organization's own database. A short link's code is claimed in the
platform's shared registry (code to organization only), so `/p/go/<code>` can be opened
without knowing the organization; the link itself (where it goes, who made it, how often
it was followed) stays in the organization's database.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from connect.modules.tenants.domain.branding import (
    MAX_LINK_DAYS,
    MAX_LINKS,
    Branding,
    ShortLink,
    check_branding,
    check_code,
    check_target,
    new_code,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

CLAIM_TRIES = 5


class BrandingStore(Protocol):
    async def branding(self, tenant_id: UUID) -> Branding | None: ...

    async def save_branding(
        self, tenant_id: UUID, branding: Branding, *, by: UUID, now: datetime
    ) -> None: ...

    async def links(self, tenant_id: UUID) -> list[ShortLink]: ...

    async def link(self, tenant_id: UUID, code: str) -> ShortLink | None: ...

    async def add_link(self, link: ShortLink) -> None: ...

    async def save_link(self, link: ShortLink) -> None: ...


class LinkRegistry(Protocol):
    """The platform-wide map of a short code to its organization."""

    async def claim(self, code: str, tenant_id: UUID, now: datetime) -> bool:
        """False when the code is taken."""
        ...

    async def owner(self, code: str) -> UUID | None: ...


class OrganizationLook:
    def __init__(
        self,
        store: BrandingStore,
        *,
        now: Callable[[], datetime] = utcnow,
        code: Callable[[], str] = new_code,
    ) -> None:
        self._store = store
        self._now = now
        self._code = code

    async def branding(self, tenant_id: UUID) -> Branding:
        return await self._store.branding(tenant_id) or Branding()

    async def save_branding(self, tenant_id: UUID, by: UUID, branding: Branding) -> Branding:
        cleaned = check_branding(branding)
        await self._store.save_branding(tenant_id, cleaned, by=by, now=self._now())
        return cleaned

    async def links(self, tenant_id: UUID) -> list[ShortLink]:
        return await self._store.links(tenant_id)

    async def add_link(
        self,
        tenant_id: UUID,
        by: UUID,
        registry: LinkRegistry,
        *,
        target: str,
        label: str,
        days: int | None = None,
    ) -> ShortLink:
        if len(await self._store.links(tenant_id)) >= MAX_LINKS:
            raise ValidationError(f"an organization keeps at most {MAX_LINKS} short links")
        if days is not None and not 1 <= days <= MAX_LINK_DAYS:
            raise ValidationError(f"a short link lasts 1 to {MAX_LINK_DAYS} days")
        now = self._now()
        for _ in range(CLAIM_TRIES):
            code = self._code()
            if await registry.claim(code, tenant_id, now):
                break
        else:
            raise ConflictError("no free short code; try again")
        link = ShortLink(
            tenant_id=tenant_id,
            code=code,
            target=check_target(target),
            label=" ".join(label.split())[:120],
            created_by=by,
            created_at=now,
            expires_at=now + timedelta(days=days) if days else None,
        )
        await self._store.add_link(link)
        return link

    async def switch_link(self, tenant_id: UUID, code: str, *, on: bool) -> ShortLink:
        found = await self._store.link(tenant_id, check_code(code))
        if found is None:
            raise NotFoundError("short link not found")
        changed = replace(found, disabled=not on)
        await self._store.save_link(changed)
        return changed

    async def follow(self, tenant_id: UUID, code: str) -> str | None:
        """Where a working link goes, counting the visit; None when it does not work."""
        found = await self._store.link(tenant_id, check_code(code))
        if found is None or not found.works(self._now()):
            return None
        await self._store.save_link(replace(found, uses=found.uses + 1))
        return found.target
