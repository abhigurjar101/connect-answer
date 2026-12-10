"""The organization's settings for the eligibility provider's payers
(`coverage_eligibility_payer_settings`, t_0086)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.coverage.domain.eligibility_payers import EligibilityPayerSetting
from connect.modules.coverage.infrastructure.models import CoverageEligibilityPayerSettingRow

_Row = CoverageEligibilityPayerSettingRow


def _setting(row: _Row) -> EligibilityPayerSetting:
    return EligibilityPayerSetting(
        payer_id=row.payer_id,
        updated_at=row.updated_at,
        name=row.name,
        payer_type=row.payer_type,
        patient_search=row.patient_search,
        provider_search=row.provider_search,
        own=row.own,
        active=row.active,
        updated_by=row.updated_by,
    )


class SqlEligibilityPayerStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def settings(self, tenant_id: UUID) -> list[EligibilityPayerSetting]:
        rows = await self._session.scalars(
            select(_Row)
            .where(_Row.tenant_id == tenant_id)
            .order_by(_Row.own.desc(), func.lower(_Row.name), _Row.payer_id)
        )
        return [_setting(row) for row in rows]

    async def setting(self, tenant_id: UUID, payer_id: str) -> EligibilityPayerSetting | None:
        row = await self._session.scalar(
            select(_Row).where(_Row.tenant_id == tenant_id, _Row.payer_id == payer_id)
        )
        return _setting(row) if row is not None else None

    async def save(self, tenant_id: UUID, setting: EligibilityPayerSetting) -> None:
        values = {
            "name": setting.name,
            "payer_type": setting.payer_type,
            "patient_search": setting.patient_search,
            "provider_search": setting.provider_search,
            "own": setting.own,
            "active": setting.active,
            "updated_at": setting.updated_at,
            "updated_by": setting.updated_by,
        }
        await self._session.execute(
            insert(_Row)
            .values(tenant_id=tenant_id, payer_id=setting.payer_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "payer_id"], set_=values)
        )
