"""A type's profile, the legacy status list and loaded type drafts in the tenant's
database (t_0095)."""

from __future__ import annotations

import builtins
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.domain.order_types import (
    ImportState,
    LegacyStatus,
    TypeImport,
    TypeProfile,
    claim_route_of,
    import_kind_of,
    import_state_of,
    legacy_target_of,
    service_kind_of,
    urgency_of,
)
from connect.modules.orders.infrastructure.type_models import (
    LegacyStatusRow,
    OrderTypeRow,
    TypeImportRow,
)
from connect.platform.common.time import utcnow


def _day(value: object) -> date | None:
    return date.fromisoformat(str(value)) if value else None


def _profile(data: dict[str, Any]) -> TypeProfile:
    updated = data.get("updated_at")
    by = data.get("updated_by")
    return TypeProfile(
        urgency=urgency_of(data.get("urgency") or ""),
        service_kind=service_kind_of(data.get("service_kind") or ""),
        effective_from=_day(data.get("effective_from")),
        effective_to=_day(data.get("effective_to")),
        claim_route=claim_route_of(data.get("claim_route") or ""),
        updated_at=datetime.fromisoformat(str(updated)) if updated else None,
        updated_by=UUID(str(by)) if by else None,
    )


def _profile_data(profile: TypeProfile) -> dict[str, Any]:
    return {
        "urgency": profile.urgency,
        "service_kind": profile.service_kind,
        "effective_from": profile.effective_from.isoformat() if profile.effective_from else None,
        "effective_to": profile.effective_to.isoformat() if profile.effective_to else None,
        "claim_route": profile.claim_route,
        "updated_at": profile.updated_at.isoformat() if profile.updated_at else None,
        "updated_by": str(profile.updated_by) if profile.updated_by else None,
    }


def _status(row: LegacyStatusRow) -> LegacyStatus:
    return LegacyStatus(
        legacy_status=row.legacy_status,
        order_status=legacy_target_of(row.order_status),
        note=row.note,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _import(row: TypeImportRow) -> TypeImport:
    return TypeImport(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=import_kind_of(row.kind),
        legacy_id=row.legacy_id,
        created_at=row.created_at,
        code=row.code,
        name=row.name,
        data=dict(row.data or {}),
        source=row.source,
        provenance=dict(row.provenance or {}),
        state=import_state_of(row.state),
        result=row.result,
        decided_at=row.decided_at,
        decided_by=row.decided_by,
    )


class SqlTypeProfileStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def profile(self, tenant_id: UUID, code: str) -> TypeProfile | None:
        row = await self._session.get(OrderTypeRow, (tenant_id, code))
        return _profile(row.profile) if row is not None and row.profile is not None else None

    async def profiles(self, tenant_id: UUID) -> dict[str, TypeProfile]:
        rows = await self._session.scalars(
            select(OrderTypeRow).where(
                OrderTypeRow.tenant_id == tenant_id, OrderTypeRow.profile.is_not(None)
            )
        )
        return {row.code: _profile(row.profile) for row in rows if row.profile is not None}

    async def save_profile(self, tenant_id: UUID, code: str, profile: TypeProfile) -> None:
        data = _profile_data(profile)
        await self._session.execute(
            insert(OrderTypeRow)
            .values(
                tenant_id=tenant_id,
                code=code,
                packages=[],
                profile=data,
                updated_at=profile.updated_at or utcnow(),
                updated_by=profile.updated_by,
            )
            .on_conflict_do_update(index_elements=["tenant_id", "code"], set_={"profile": data})
        )
        self._session.expire_all()

    async def legacy_statuses(self, tenant_id: UUID) -> builtins.list[LegacyStatus]:
        rows = await self._session.scalars(
            select(LegacyStatusRow).where(LegacyStatusRow.tenant_id == tenant_id)
        )
        return [_status(row) for row in rows]

    async def save_legacy_status(self, tenant_id: UUID, entry: LegacyStatus) -> None:
        values: dict[str, Any] = {
            "legacy_status": entry.legacy_status,
            "order_status": entry.order_status,
            "note": entry.note,
            "updated_at": entry.updated_at or utcnow(),
            "updated_by": entry.updated_by,
        }
        await self._session.execute(
            insert(LegacyStatusRow)
            .values(tenant_id=tenant_id, status_key=entry.key, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "status_key"], set_=values)
        )
        self._session.expire_all()


class SqlTypeImportStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _values(item: TypeImport) -> dict[str, Any]:
        return {
            "code": item.code,
            "name": item.name,
            "data": dict(item.data),
            "source": item.source,
            "provenance": dict(item.provenance),
            "state": item.state,
            "result": item.result,
            "decided_at": item.decided_at,
            "decided_by": item.decided_by,
        }

    async def add_import(self, item: TypeImport) -> None:
        self._session.add(
            TypeImportRow(
                id=item.id,
                tenant_id=item.tenant_id,
                kind=item.kind,
                legacy_id=item.legacy_id,
                created_at=item.created_at,
                **self._values(item),
            )
        )
        await self._session.flush()

    async def save_import(self, item: TypeImport) -> None:
        row = await self._session.get(TypeImportRow, item.id)
        if row is None or row.tenant_id != item.tenant_id:
            return
        for name, value in self._values(item).items():
            setattr(row, name, value)
        await self._session.flush()

    async def get_import(self, tenant_id: UUID, import_id: UUID) -> TypeImport | None:
        row = await self._session.get(TypeImportRow, import_id)
        return _import(row) if row is not None and row.tenant_id == tenant_id else None

    async def import_by_legacy(
        self, tenant_id: UUID, kind: str, legacy_id: str
    ) -> TypeImport | None:
        row = await self._session.scalar(
            select(TypeImportRow).where(
                TypeImportRow.tenant_id == tenant_id,
                TypeImportRow.kind == kind,
                TypeImportRow.legacy_id == legacy_id,
            )
        )
        return _import(row) if row is not None else None

    async def imports(
        self, tenant_id: UUID, *, state: ImportState | None, limit: int, offset: int
    ) -> tuple[builtins.list[TypeImport], int]:
        where = [TypeImportRow.tenant_id == tenant_id]
        if state is not None:
            where.append(TypeImportRow.state == state)
        total = await self._session.scalar(
            select(func.count()).select_from(TypeImportRow).where(*where)
        )
        rows = await self._session.scalars(
            select(TypeImportRow)
            .where(*where)
            .order_by(TypeImportRow.created_at.desc(), TypeImportRow.legacy_id)
            .limit(limit)
            .offset(offset)
        )
        return [_import(row) for row in rows], int(total or 0)
