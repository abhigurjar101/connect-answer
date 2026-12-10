"""Reading the integration log, its keep-days setting and the routine that removes old
rows. An organization sees only its own calls; staff see every organization's."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from connect.modules.integrations.domain.call_log import (
    DEFAULT_KEEP_DAYS,
    CallFilter,
    LoggedCall,
    LogSettings,
    clean_filter,
    clean_keep_days,
)
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class CallPage:
    rows: list[LoggedCall]
    total: int
    vendors: list[str]
    """Every vendor in the rows that match the organization (for the filter)."""


class CallLogStore(Protocol):
    async def page(
        self,
        tenant_id: UUID | None,
        found: CallFilter,
        *,
        offset: int,
        limit: int,
        every_tenant: bool = False,
    ) -> tuple[list[LoggedCall], int]: ...

    async def vendors(self, tenant_id: UUID | None, *, every_tenant: bool = False) -> list[str]: ...

    async def settings(self, tenant_id: UUID) -> LogSettings | None: ...

    async def save_settings(self, settings: LogSettings) -> None: ...

    async def remove_older(self, now: datetime, default_days: int) -> int:
        """Remove each organization's rows older than its keep days (the default for an
        organization with no setting and for calls made for none)."""
        ...


class CallLogService:
    def __init__(self, store: CallLogStore, *, now: Callable[[], datetime] = utcnow) -> None:
        self._store = store
        self._now = now

    async def page(
        self, tenant_id: UUID, found: CallFilter, *, offset: int, limit: int
    ) -> CallPage:
        rows, total = await self._store.page(
            tenant_id, clean_filter(found), offset=offset, limit=limit
        )
        return CallPage(rows, total, await self._store.vendors(tenant_id))

    async def every_page(
        self, tenant_id: UUID | None, found: CallFilter, *, offset: int, limit: int
    ) -> CallPage:
        """For staff: every organization's calls, or one organization's."""
        every = tenant_id is None
        rows, total = await self._store.page(
            tenant_id, clean_filter(found), offset=offset, limit=limit, every_tenant=every
        )
        return CallPage(rows, total, await self._store.vendors(tenant_id, every_tenant=every))

    async def settings(self, tenant_id: UUID) -> LogSettings:
        return await self._store.settings(tenant_id) or LogSettings(tenant_id)

    async def save_settings(self, tenant_id: UUID, keep_days: int, *, by: UUID) -> LogSettings:
        saved = LogSettings(tenant_id, clean_keep_days(keep_days), self._now(), by)
        await self._store.save_settings(saved)
        return saved

    async def prune(self) -> int:
        return await self._store.remove_older(self._now(), DEFAULT_KEEP_DAYS)


def cutoff(now: datetime, days: int) -> datetime:
    return now - timedelta(days=days)
