"""The approval switch, contract precedence and fee import column maps in the tenant's
database (t_0107)."""

from __future__ import annotations

import builtins
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.fee_governance import (
    ImportMap,
    PricingSettings,
    precedence_of,
)
from connect.modules.billing.infrastructure.models import FeeImportMapRow, PricingSettingsRow
from connect.platform.common.errors import ConflictError


def _map(row: FeeImportMapRow) -> ImportMap:
    return ImportMap(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        columns={str(k): str(v) for k, v in (row.columns or {}).items()},
        created_at=row.created_at,
        created_by=row.created_by,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


class SqlGovernanceStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def settings(self, tenant_id: UUID) -> PricingSettings | None:
        row = await self._session.get(PricingSettingsRow, tenant_id)
        if row is None:
            return None
        return PricingSettings(
            tenant_id=row.tenant_id,
            versions_need_approval=row.versions_need_approval,
            contract_precedence=precedence_of(row.contract_precedence),
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, settings: PricingSettings) -> None:
        row = await self._session.get(PricingSettingsRow, settings.tenant_id)
        if row is None:
            row = PricingSettingsRow(tenant_id=settings.tenant_id)
            self._session.add(row)
        row.versions_need_approval = settings.versions_need_approval
        row.contract_precedence = settings.contract_precedence
        row.updated_at = settings.updated_at  # type: ignore[assignment]
        row.updated_by = settings.updated_by
        await self._session.flush()

    async def maps(self, tenant_id: UUID) -> builtins.list[ImportMap]:
        rows = await self._session.scalars(
            select(FeeImportMapRow).where(FeeImportMapRow.tenant_id == tenant_id)
        )
        return [_map(row) for row in rows]

    async def map(self, tenant_id: UUID, map_id: UUID) -> ImportMap | None:
        row = await self._session.get(FeeImportMapRow, map_id)
        return _map(row) if row is not None and row.tenant_id == tenant_id else None

    async def save_map(self, found: ImportMap) -> None:
        row = await self._session.get(FeeImportMapRow, found.id)
        try:
            async with self._session.begin_nested():
                if row is None:
                    row = FeeImportMapRow(
                        id=found.id,
                        tenant_id=found.tenant_id,
                        created_at=found.created_at,
                        created_by=found.created_by,
                    )
                    self._session.add(row)
                row.name = found.name
                row.columns = dict(found.columns)
                row.updated_at = found.updated_at  # type: ignore[assignment]
                row.updated_by = found.updated_by
                await self._session.flush()
        except IntegrityError as error:
            raise ConflictError("another column map has this name") from error
