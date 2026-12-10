"""The HCPCS and ICD-10 code tables with the organization's own fields
(`reference_hcpcs_codes`, `reference_icd_codes`; their own fields from t_0086)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.reference.application.code_tables import CodeSearch
from connect.modules.reference.domain.code_tables import HcpcsEntry, IcdEntry
from connect.modules.reference.domain.icd import bare
from connect.modules.reference.infrastructure.icd_repository import ReferenceIcdRow
from connect.modules.reference.infrastructure.models import ReferenceHcpcsRow
from connect.platform.common.time import utcnow


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _hcpcs(row: ReferenceHcpcsRow) -> HcpcsEntry:
    return HcpcsEntry(
        code=row.code,
        short_description=row.short_description,
        long_description=row.long_description,
        penalty=row.penalty,
        category=row.category,
        kind=row.kind,
        legacy_code=row.legacy_code,
        active=row.active,
        by_hand=row.by_hand,
        pricing_indicator=row.pricing_indicator,
        terminated_on=row.terminated_on,
        created_at=row.created_at or row.loaded_at,
        created_by=row.created_by,
    )


def _icd(row: ReferenceIcdRow) -> IcdEntry:
    return IcdEntry(
        code=row.code,
        description=row.description,
        billable=row.billable,
        category=row.category,
        user_description=row.user_description,
        starts_on=row.starts_on,
        ends_on=row.ends_on,
        active=row.active,
        by_hand=row.by_hand,
        created_at=row.created_at or row.loaded_at,
        created_by=row.created_by,
    )


class SqlCodeTableStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- HCPCS -------------------------------------------------------------------------

    async def hcpcs(self, tenant_id: UUID, search: CodeSearch) -> tuple[list[HcpcsEntry], int]:
        where: list[ColumnElement[bool]] = [ReferenceHcpcsRow.tenant_id == tenant_id]
        if search.code:
            where.append(ReferenceHcpcsRow.code.like(_like(search.code)[1:], escape="\\"))
        if search.text:
            like = _like(search.text)
            where.append(
                or_(
                    ReferenceHcpcsRow.short_description.ilike(like, escape="\\"),
                    ReferenceHcpcsRow.long_description.ilike(like, escape="\\"),
                    ReferenceHcpcsRow.code.ilike(like, escape="\\"),
                )
            )
        if search.status:
            where.append(ReferenceHcpcsRow.active.is_(search.status == "active"))
        if search.penalty is not None:
            where.append(ReferenceHcpcsRow.penalty.is_(search.penalty))
        total = await self._session.scalar(
            select(func.count()).select_from(ReferenceHcpcsRow).where(*where)
        )
        rows = await self._session.scalars(
            select(ReferenceHcpcsRow)
            .where(*where)
            .order_by(ReferenceHcpcsRow.code)
            .limit(search.limit)
            .offset(search.offset)
        )
        return [_hcpcs(row) for row in rows], int(total or 0)

    async def hcpcs_entry(self, tenant_id: UUID, code: str) -> HcpcsEntry | None:
        row = await self._session.scalar(
            select(ReferenceHcpcsRow).where(
                ReferenceHcpcsRow.tenant_id == tenant_id, ReferenceHcpcsRow.code == code
            )
        )
        return _hcpcs(row) if row is not None else None

    async def save_hcpcs(self, tenant_id: UUID, entry: HcpcsEntry) -> None:
        now = utcnow()
        values: dict[str, Any] = {
            "short_description": entry.short_description,
            "long_description": entry.long_description,
            "penalty": entry.penalty,
            "category": entry.category,
            "kind": entry.kind,
            "legacy_code": entry.legacy_code,
            "active": entry.active,
        }
        await self._session.execute(
            insert(ReferenceHcpcsRow)
            .values(
                tenant_id=tenant_id,
                code=entry.code,
                pricing_indicator="",
                file_effective=now.date(),
                source="person",
                loaded_at=now,
                by_hand=True,
                created_at=entry.created_at or now,
                created_by=entry.created_by,
                **values,
            )
            .on_conflict_do_update(index_elements=["tenant_id", "code"], set_=values)
        )

    # ---- ICD-10 ------------------------------------------------------------------------

    async def icd(self, tenant_id: UUID, search: CodeSearch) -> tuple[list[IcdEntry], int]:
        where: list[ColumnElement[bool]] = [ReferenceIcdRow.tenant_id == tenant_id]
        if search.code:
            key = bare(search.code)
            where.append(
                func.replace(ReferenceIcdRow.code, ".", "").like(_like(key)[1:], escape="\\")
            )
        if search.text:
            like = _like(search.text)
            where.append(
                or_(
                    ReferenceIcdRow.description.ilike(like, escape="\\"),
                    ReferenceIcdRow.user_description.ilike(like, escape="\\"),
                )
            )
        if search.status:
            where.append(ReferenceIcdRow.active.is_(search.status == "active"))
        total = await self._session.scalar(
            select(func.count()).select_from(ReferenceIcdRow).where(*where)
        )
        rows = await self._session.scalars(
            select(ReferenceIcdRow)
            .where(*where)
            .order_by(func.length(ReferenceIcdRow.code), ReferenceIcdRow.code)
            .limit(search.limit)
            .offset(search.offset)
        )
        return [_icd(row) for row in rows], int(total or 0)

    async def icd_entry(self, tenant_id: UUID, code: str) -> IcdEntry | None:
        row = await self._session.scalar(
            select(ReferenceIcdRow).where(
                ReferenceIcdRow.tenant_id == tenant_id, ReferenceIcdRow.code == code
            )
        )
        return _icd(row) if row is not None else None

    async def save_icd(self, tenant_id: UUID, entry: IcdEntry) -> None:
        now = utcnow()
        values: dict[str, Any] = {
            "description": entry.description,
            "billable": entry.billable,
            "category": entry.category,
            "user_description": entry.user_description,
            "starts_on": entry.starts_on,
            "ends_on": entry.ends_on,
            "active": entry.active,
        }
        await self._session.execute(
            insert(ReferenceIcdRow)
            .values(
                tenant_id=tenant_id,
                code=entry.code,
                source="person",
                loaded_at=now,
                by_hand=True,
                created_at=entry.created_at or now,
                created_by=entry.created_by,
                **values,
            )
            .on_conflict_do_update(index_elements=["tenant_id", "code"], set_=values)
        )
