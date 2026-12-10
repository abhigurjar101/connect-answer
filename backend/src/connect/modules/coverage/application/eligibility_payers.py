"""The organization's own settings for the eligibility provider's payers, and the payers it
adds (see `domain/eligibility_payers.py`)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.coverage.domain.eligibility_payers import (
    EligibilityPayerSetting,
    clean_setting,
)
from connect.platform.common.errors import ConflictError
from connect.platform.common.time import utcnow


class EligibilityPayerStore(Protocol):
    async def settings(self, tenant_id: UUID) -> list[EligibilityPayerSetting]: ...

    async def setting(self, tenant_id: UUID, payer_id: str) -> EligibilityPayerSetting | None: ...

    async def save(self, tenant_id: UUID, setting: EligibilityPayerSetting) -> None: ...


class EligibilityPayerSettings:
    def __init__(self, store: EligibilityPayerStore, now: Callable[[], datetime] = utcnow) -> None:
        self._store = store
        self._now = now

    async def settings(self, tenant_id: UUID) -> list[EligibilityPayerSetting]:
        return await self._store.settings(tenant_id)

    async def add(
        self, tenant_id: UUID, by: UUID, setting: EligibilityPayerSetting
    ) -> EligibilityPayerSetting:
        """A payer the organization adds; an id it already has is refused."""
        added = clean_setting(
            replace(setting, own=True, active=True, updated_at=self._now(), updated_by=by)
        )
        if await self._store.setting(tenant_id, added.payer_id) is not None:
            raise ConflictError(f"payer ID {added.payer_id} is already in the list")
        await self._store.save(tenant_id, added)
        return added

    async def save(
        self, tenant_id: UUID, by: UUID, setting: EligibilityPayerSetting
    ) -> EligibilityPayerSetting:
        """The organization's settings for one payer; whether it added the payer stays as
        it was."""
        before = await self._store.setting(tenant_id, setting.payer_id.strip())
        saved = clean_setting(
            replace(
                setting,
                own=before.own if before else False,
                name=setting.name if before is not None and before.own else "",
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._store.save(tenant_id, saved)
        return saved
