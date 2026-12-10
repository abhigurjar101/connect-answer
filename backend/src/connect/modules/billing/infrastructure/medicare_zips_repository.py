"""The organization's own Medicare ZIP codes in the tenant's database
(`billing_medicare_zip_codes`, t_0086)."""

from __future__ import annotations

import builtins
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.application.medicare_zips import ZipSearch
from connect.modules.billing.domain.medicare_zips import MedicareZip
from connect.modules.billing.infrastructure.models import MedicareZipCodeRow


def _zip(row: MedicareZipCodeRow) -> MedicareZip:
    return MedicareZip(
        id=row.id,
        tenant_id=row.tenant_id,
        state=row.state,
        zip=row.zip,
        created_at=row.created_at,
        updated_at=row.updated_at,
        region=row.region,
        cba=row.cba,
        cba_name=row.cba_name,
        rural=row.rural,
        schedule_id=row.schedule_id,
        active=row.active,
        created_by=row.created_by,
        updated_by=row.updated_by,
    )


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class SqlMedicareZipStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def search(
        self, tenant_id: UUID, search: ZipSearch
    ) -> tuple[builtins.list[MedicareZip], int]:
        where = [MedicareZipCodeRow.tenant_id == tenant_id]
        if search.state:
            where.append(MedicareZipCodeRow.state == search.state)
        if search.schedule_id is not None:
            where.append(
                or_(
                    MedicareZipCodeRow.schedule_id == search.schedule_id,
                    MedicareZipCodeRow.schedule_id.is_(None),
                )
            )
        if not search.include_inactive:
            where.append(MedicareZipCodeRow.active.is_(True))
        if search.text:
            like = _like(search.text)
            where.append(
                or_(
                    MedicareZipCodeRow.zip.ilike(like, escape="\\"),
                    MedicareZipCodeRow.region.ilike(like, escape="\\"),
                    MedicareZipCodeRow.cba.ilike(like, escape="\\"),
                    MedicareZipCodeRow.cba_name.ilike(like, escape="\\"),
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(MedicareZipCodeRow).where(*where)
        )
        rows = await self._session.scalars(
            select(MedicareZipCodeRow)
            .where(*where)
            .order_by(MedicareZipCodeRow.state, MedicareZipCodeRow.zip, MedicareZipCodeRow.id)
            .limit(search.limit)
            .offset(search.offset)
        )
        return [_zip(row) for row in rows], int(total or 0)

    async def get(self, tenant_id: UUID, zip_id: UUID) -> MedicareZip | None:
        row = await self._session.scalar(
            select(MedicareZipCodeRow).where(
                MedicareZipCodeRow.tenant_id == tenant_id, MedicareZipCodeRow.id == zip_id
            )
        )
        return _zip(row) if row is not None else None

    async def same(self, tenant_id: UUID, row: MedicareZip) -> MedicareZip | None:
        schedule = (
            MedicareZipCodeRow.schedule_id.is_(None)
            if row.schedule_id is None
            else MedicareZipCodeRow.schedule_id == row.schedule_id
        )
        found = await self._session.scalar(
            select(MedicareZipCodeRow)
            .where(
                MedicareZipCodeRow.tenant_id == tenant_id,
                MedicareZipCodeRow.zip == row.zip,
                MedicareZipCodeRow.active,
                MedicareZipCodeRow.id != row.id,
                schedule,
            )
            .limit(1)
        )
        return _zip(found) if found is not None else None

    async def save(self, row: MedicareZip) -> None:
        values = {
            "schedule_id": row.schedule_id,
            "state": row.state,
            "zip": row.zip,
            "region": row.region,
            "cba": row.cba,
            "cba_name": row.cba_name,
            "rural": row.rural,
            "active": row.active,
            "updated_at": row.updated_at,
            "updated_by": row.updated_by,
        }
        await self._session.execute(
            insert(MedicareZipCodeRow)
            .values(
                id=row.id,
                tenant_id=row.tenant_id,
                created_at=row.created_at,
                created_by=row.created_by,
                **values,
            )
            .on_conflict_do_update(index_elements=["id"], set_=values)
        )

    async def rural(self, tenant_id: UUID, zip5: str) -> bool | None:
        """The rural answer of the organization's own active row for the ZIP, or None
        when it has none."""
        found = await self._session.scalar(
            select(MedicareZipCodeRow.rural)
            .where(
                MedicareZipCodeRow.tenant_id == tenant_id,
                MedicareZipCodeRow.active,
                func.left(MedicareZipCodeRow.zip, 5) == zip5,
            )
            .order_by(MedicareZipCodeRow.updated_at.desc())
            .limit(1)
        )
        return None if found is None else bool(found)
