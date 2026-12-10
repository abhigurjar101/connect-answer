"""Packages and the Medicare fee schedule in the tenant's database. A Medicare period's
rates and rural ZIP codes are a public file's rows, replaced whole when a person loads the
file again; they hold no one's records."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.pricing_extras import (
    FeePackage,
    MedicarePart,
    MedicarePeriod,
    MedicareRate,
    PackageItem,
)
from connect.modules.billing.infrastructure.medicare_zips_repository import SqlMedicareZipStore
from connect.modules.billing.infrastructure.models import (
    FeePackageRow,
    MedicarePeriodRow,
    MedicareRateRow,
    MedicareZipRow,
)

_CHUNK = 2000


def _package(row: FeePackageRow) -> FeePackage:
    items = tuple(
        PackageItem(
            code=str(i.get("code") or ""),
            quantity=int(i.get("quantity") or 1),
            price_type=str(i.get("price_type") or ""),
            modifiers=tuple(str(m) for m in cast(list[Any], i.get("modifiers") or [])),
        )
        for i in row.items
    )
    return FeePackage(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        items=items,
        created_at=row.created_at,
        updated_at=row.updated_at,
        order_type=row.order_type,
        price_cents=row.price_cents,
        active=row.active,
        note=row.note,
        created_by=row.created_by,
        updated_by=row.updated_by,
    )


def _period(row: MedicarePeriodRow) -> MedicarePeriod:
    return MedicarePeriod(
        id=row.id,
        tenant_id=row.tenant_id,
        starts_on=row.starts_on,
        created_at=row.created_at,
        name=row.name,
        rates=row.rates,
        rural_zips=row.rural_zips,
        rates_file=row.rates_file,
        zips_file=row.zips_file,
        created_by=row.created_by,
        updated_at=row.updated_at,
    )


class SqlPricingExtrasStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def packages(self, tenant_id: UUID, *, active_only: bool) -> builtins.list[FeePackage]:
        query = select(FeePackageRow).where(FeePackageRow.tenant_id == tenant_id)
        if active_only:
            query = query.where(FeePackageRow.active)
        rows = await self._session.scalars(query.order_by(FeePackageRow.name, FeePackageRow.id))
        return [_package(row) for row in rows]

    async def package(self, tenant_id: UUID, package_id: UUID) -> FeePackage | None:
        row = await self._session.scalar(
            select(FeePackageRow).where(
                FeePackageRow.tenant_id == tenant_id, FeePackageRow.id == package_id
            )
        )
        return _package(row) if row else None

    async def name_taken(self, tenant_id: UUID, name: str, but: UUID | None) -> bool:
        query = select(func.count()).where(
            FeePackageRow.tenant_id == tenant_id,
            func.lower(FeePackageRow.name) == name.lower(),
        )
        if but is not None:
            query = query.where(FeePackageRow.id != but)
        return bool(await self._session.scalar(query))

    async def save_package(self, package: FeePackage) -> None:
        items = [
            {
                "code": i.code,
                "quantity": i.quantity,
                "price_type": i.price_type,
                "modifiers": list(i.modifiers),
            }
            for i in package.items
        ]
        row = await self._session.get(FeePackageRow, package.id)
        if row is None:
            self._session.add(
                FeePackageRow(
                    id=package.id,
                    tenant_id=package.tenant_id,
                    name=package.name,
                    order_type=package.order_type,
                    price_cents=package.price_cents,
                    active=package.active,
                    note=package.note,
                    items=items,
                    created_at=package.created_at,
                    updated_at=package.updated_at,
                    created_by=package.created_by,
                    updated_by=package.updated_by,
                )
            )
        elif row.tenant_id == package.tenant_id:
            row.name = package.name
            row.order_type = package.order_type
            row.price_cents = package.price_cents
            row.active = package.active
            row.note = package.note
            row.items = items
            row.updated_at = package.updated_at
            row.updated_by = package.updated_by
        await self._session.flush()

    async def periods(self, tenant_id: UUID) -> builtins.list[MedicarePeriod]:
        rows = await self._session.scalars(
            select(MedicarePeriodRow)
            .where(MedicarePeriodRow.tenant_id == tenant_id)
            .order_by(MedicarePeriodRow.starts_on.desc())
        )
        return [_period(row) for row in rows]

    async def save_period(
        self,
        period: MedicarePeriod,
        part: MedicarePart,
        rates: Sequence[MedicareRate],
        zips: Sequence[str],
    ) -> None:
        row = await self._session.get(MedicarePeriodRow, period.id)
        if row is None:
            self._session.add(
                MedicarePeriodRow(
                    id=period.id,
                    tenant_id=period.tenant_id,
                    starts_on=period.starts_on,
                    name=period.name,
                    rates=period.rates,
                    rural_zips=period.rural_zips,
                    rates_file=period.rates_file,
                    zips_file=period.zips_file,
                    created_at=period.created_at,
                    created_by=period.created_by,
                    updated_at=period.updated_at,
                )
            )
        elif row.tenant_id == period.tenant_id:
            row.name = period.name
            row.rates = period.rates
            row.rural_zips = period.rural_zips
            row.rates_file = period.rates_file
            row.zips_file = period.zips_file
            row.updated_at = period.updated_at
        else:
            return
        await self._session.flush()
        if part == "rates":
            await self._session.execute(
                delete(MedicareRateRow).where(MedicareRateRow.period_id == period.id)
            )
            values = [
                {
                    "period_id": period.id,
                    "tenant_id": period.tenant_id,
                    "code": r.code,
                    "modifiers": r.modifiers,
                    "state": r.state,
                    "rural": r.rural,
                    "cents": r.cents,
                }
                for r in rates
            ]
            for start in range(0, len(values), _CHUNK):
                await self._session.execute(insert(MedicareRateRow), values[start : start + _CHUNK])
        else:
            await self._session.execute(
                delete(MedicareZipRow).where(MedicareZipRow.period_id == period.id)
            )
            values = [
                {"period_id": period.id, "tenant_id": period.tenant_id, "zip": z} for z in zips
            ]
            for start in range(0, len(values), _CHUNK):
                await self._session.execute(insert(MedicareZipRow), values[start : start + _CHUNK])

    async def medicare_rate(
        self, tenant_id: UUID, period_id: UUID, code: str, modifiers: str, state: str, rural: bool
    ) -> int | None:
        return await self._session.scalar(
            select(MedicareRateRow.cents).where(
                MedicareRateRow.tenant_id == tenant_id,
                MedicareRateRow.period_id == period_id,
                MedicareRateRow.code == code,
                MedicareRateRow.modifiers == modifiers,
                MedicareRateRow.state == state,
                MedicareRateRow.rural == rural,
            )
        )

    async def rural(self, tenant_id: UUID, period_id: UUID, zip5: str) -> bool:
        """The organization's own Medicare ZIP code row wins; else the public rural ZIP
        file of the period."""
        own = await SqlMedicareZipStore(self._session).rural(tenant_id, zip5)
        if own is not None:
            return own
        found = await self._session.scalar(
            select(func.count()).where(
                MedicareZipRow.tenant_id == tenant_id,
                MedicareZipRow.period_id == period_id,
                MedicareZipRow.zip == zip5,
            )
        )
        return bool(found)
