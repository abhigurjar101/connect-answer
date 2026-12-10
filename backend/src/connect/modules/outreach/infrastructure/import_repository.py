"""SQL storage for living lists (t_0064): organizations, blocked domains, import batches,
where each detail came from, saved column mappings and the daily address check. Every
query names the tenant; the database is the organization's own (ADR-002)."""

from __future__ import annotations

import builtins
from datetime import date, datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, desc, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.outreach.domain.imports import (
    IMPORTED_DETAILS,
    BatchOrigin,
    BatchState,
    Change,
    DiffItem,
    DiffKind,
    FieldSource,
    ImportBatch,
    MappingProfile,
)
from connect.modules.outreach.domain.lead import Lead
from connect.modules.outreach.domain.orgs import Org, OrgKey, person_key
from connect.modules.outreach.infrastructure.models import (
    SalesDomainBlockRow,
    SalesDomainCheckRow,
    SalesImportBatchRow,
    SalesLeadRow,
    SalesLeadSourceRow,
    SalesMappingProfileRow,
    SalesOrgRow,
)
from connect.modules.outreach.infrastructure.repository import lead_of
from connect.platform.common.ids import new_id


def _org(row: SalesOrgRow, people: int = 0) -> Org:
    return Org(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        name_key=row.name_key,
        domain=row.domain,
        do_not_contact=row.do_not_contact,
        created_at=row.created_at,
        updated_at=row.updated_at,
        people=people,
    )


def _key_of(org: Org) -> str:
    return OrgKey(domain=org.domain, name_key=org.name_key, name=org.name).key


class SqlOrgStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find(self, tenant_id: UUID, keys: builtins.list[OrgKey]) -> dict[str, Org]:
        domains = sorted({key.domain for key in keys if key.domain})
        names = sorted({key.name_key for key in keys if not key.domain and key.name_key})
        if not domains and not names:
            return {}
        rows = await self._session.scalars(
            select(SalesOrgRow)
            .where(
                SalesOrgRow.tenant_id == tenant_id,
                or_(
                    SalesOrgRow.domain.in_(domains),
                    (SalesOrgRow.domain == "") & SalesOrgRow.name_key.in_(names),
                ),
            )
            .execution_options(populate_existing=True)
        )
        found = [_org(row) for row in rows]
        return {_key_of(org): org for org in found}

    async def add(self, orgs: builtins.list[Org]) -> None:
        for org in orgs:
            # Two imports at once must not fail either: the first one wins.
            await self._session.execute(
                insert(SalesOrgRow)
                .values(
                    id=org.id,
                    tenant_id=org.tenant_id,
                    name=org.name[:160],
                    name_key=org.name_key,
                    domain=org.domain,
                    do_not_contact=org.do_not_contact,
                    created_at=org.created_at,
                    updated_at=org.updated_at,
                )
                .on_conflict_do_nothing()
            )

    async def get(self, tenant_id: UUID, org_id: UUID) -> Org | None:
        row = await self._session.scalar(
            select(SalesOrgRow)
            .where(SalesOrgRow.tenant_id == tenant_id, SalesOrgRow.id == org_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _org(row)

    async def by_ids(self, tenant_id: UUID, org_ids: builtins.list[UUID]) -> dict[UUID, Org]:
        if not org_ids:
            return {}
        rows = await self._session.scalars(
            select(SalesOrgRow)
            .where(SalesOrgRow.tenant_id == tenant_id, SalesOrgRow.id.in_(org_ids))
            .execution_options(populate_existing=True)
        )
        return {row.id: _org(row) for row in rows}

    @staticmethod
    def _matching(tenant_id: UUID, query: str) -> Any:
        filters: list[Any] = [SalesOrgRow.tenant_id == tenant_id]
        text = query.strip().lower()
        if text:
            pattern = f"%{text}%"
            filters.append(
                or_(func.lower(SalesOrgRow.name).like(pattern), SalesOrgRow.domain.like(pattern))
            )
        return filters

    async def list(
        self, tenant_id: UUID, *, query: str, limit: int, offset: int
    ) -> builtins.list[Org]:
        people = (
            select(func.count())
            .select_from(SalesLeadRow)
            .where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.org_id == SalesOrgRow.id)
            .scalar_subquery()
        )
        rows = await self._session.execute(
            select(SalesOrgRow, people)
            .where(*self._matching(tenant_id, query))
            .order_by(desc(people), SalesOrgRow.name)
            .limit(limit)
            .offset(offset)
        )
        return [_org(row, int(count)) for row, count in rows.all()]

    async def count(self, tenant_id: UUID, *, query: str) -> int:
        return int(
            await self._session.scalar(
                select(func.count())
                .select_from(SalesOrgRow)
                .where(*self._matching(tenant_id, query))
            )
            or 0
        )

    async def people(self, tenant_id: UUID, org_id: UUID, *, limit: int) -> builtins.list[Lead]:
        rows = await self._session.scalars(
            select(SalesLeadRow)
            .where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.org_id == org_id)
            .order_by(SalesLeadRow.last_name, SalesLeadRow.first_name, SalesLeadRow.email)
            .limit(limit)
        )
        return [lead_of(row) for row in rows]

    async def set_do_not_contact(
        self, tenant_id: UUID, org_id: UUID, stop: bool, *, now: datetime
    ) -> None:
        await self._session.execute(
            update(SalesOrgRow)
            .where(SalesOrgRow.tenant_id == tenant_id, SalesOrgRow.id == org_id)
            .values(do_not_contact=stop, updated_at=now)
        )

    async def blocked_domains(self, tenant_id: UUID) -> set[str]:
        rows = await self._session.scalars(
            select(SalesDomainBlockRow.domain).where(SalesDomainBlockRow.tenant_id == tenant_id)
        )
        return set(rows)

    async def block_domain(
        self, tenant_id: UUID, domain: str, *, by: UUID | None, now: datetime
    ) -> None:
        await self._session.execute(
            insert(SalesDomainBlockRow)
            .values(tenant_id=tenant_id, domain=domain, created_by=by, created_at=now)
            .on_conflict_do_nothing()
        )

    async def unblock_domain(self, tenant_id: UUID, domain: str) -> None:
        await self._session.execute(
            delete(SalesDomainBlockRow).where(
                SalesDomainBlockRow.tenant_id == tenant_id, SalesDomainBlockRow.domain == domain
            )
        )

    async def link(self, tenant_id: UUID, links: dict[UUID, UUID], *, now: datetime) -> None:
        by_org: dict[UUID, list[UUID]] = {}
        for lead_id, org_id in links.items():
            by_org.setdefault(org_id, []).append(lead_id)
        for org_id, lead_ids in by_org.items():
            await self._session.execute(
                update(SalesLeadRow)
                .where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.id.in_(lead_ids))
                .values(org_id=org_id, updated_at=now)
            )


# Batches


def _item_json(item: DiffItem) -> dict[str, Any]:
    return {
        "key": item.key,
        "kind": item.kind,
        "email": item.email,
        "name": item.name,
        "org": item.org,
        "reason": item.reason,
        "can_apply": item.can_apply,
        "lead_id": str(item.lead_id) if item.lead_id else None,
        "row": item.row,
        "changes": [[change.field, change.before, change.after] for change in item.changes],
        "moved": item.moved,
        "values": item.values,
        "release": [str(value) for value in item.release],
        "applied": item.applied,
    }


def _item(data: dict[str, Any]) -> DiffItem:
    lead = data.get("lead_id")
    return DiffItem(
        key=str(data["key"]),
        kind=cast(DiffKind, data["kind"]),
        email=str(data.get("email", "")),
        name=str(data.get("name", "")),
        org=str(data.get("org", "")),
        reason=str(data.get("reason", "")),
        can_apply=bool(data.get("can_apply", False)),
        lead_id=UUID(lead) if lead else None,
        row=int(data.get("row", 0)),
        changes=tuple(
            Change(field=str(a), before=str(b), after=str(c)) for a, b, c in data.get("changes", [])
        ),
        moved=str(data.get("moved", "")),
        values={str(k): str(v) for k, v in dict(data.get("values", {})).items()},
        release=tuple(UUID(value) for value in data.get("release", [])),
        applied=bool(data.get("applied", False)),
    )


def _batch(row: SalesImportBatchRow, *, with_diff: bool) -> ImportBatch:
    return ImportBatch(
        id=row.id,
        tenant_id=row.tenant_id,
        origin=cast(BatchOrigin, row.origin),
        filename=row.filename,
        state=cast(BatchState, row.state),
        created_at=row.created_at,
        created_by=row.created_by,
        counts={str(k): int(v) for k, v in dict(row.counts).items()},
        source_name=row.source_name,
        signature=row.signature,
        profile_id=row.profile_id,
        campaign_id=row.campaign_id,
        headers=tuple(str(item) for item in row.headers),
        mapping=tuple(str(item) for item in row.mapping),
        structure_note=row.structure_note,
        diff=tuple(_item(item) for item in row.diff) if with_diff else (),
        applied_by=row.applied_by,
        applied_at=row.applied_at,
    )


def _batch_values(batch: ImportBatch) -> dict[str, Any]:
    return {
        "origin": batch.origin,
        "filename": batch.filename[:255],
        "source_name": batch.source_name[:120],
        "signature": batch.signature,
        "profile_id": batch.profile_id,
        "campaign_id": batch.campaign_id,
        "state": batch.state,
        "counts": batch.counts,
        "headers": list(batch.headers),
        "mapping": list(batch.mapping),
        "structure_note": batch.structure_note,
        "diff": [_item_json(item) for item in batch.diff],
        "created_by": batch.created_by,
        "created_at": batch.created_at,
        "applied_by": batch.applied_by,
        "applied_at": batch.applied_at,
    }


def _profile(row: SalesMappingProfileRow) -> MappingProfile:
    return MappingProfile(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        signature=row.signature,
        headers=tuple(str(item) for item in row.headers),
        mapping=tuple(str(item) for item in row.mapping),
        created_at=row.created_at,
        updated_at=row.updated_at,
        approved_by=row.approved_by,
    )


_FIRST = func.regexp_replace(func.lower(SalesLeadRow.first_name), "[^a-z]+", "", "g")
_LAST = func.regexp_replace(func.lower(SalesLeadRow.last_name), "[^a-z]+", "", "g")


class SqlImportStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_batch(self, batch: ImportBatch) -> None:
        await self._session.execute(
            insert(SalesImportBatchRow).values(
                id=batch.id, tenant_id=batch.tenant_id, **_batch_values(batch)
            )
        )

    async def save_batch(self, batch: ImportBatch) -> None:
        await self._session.execute(
            update(SalesImportBatchRow)
            .where(
                SalesImportBatchRow.tenant_id == batch.tenant_id,
                SalesImportBatchRow.id == batch.id,
            )
            .values(**_batch_values(batch))
        )

    async def batch(self, tenant_id: UUID, batch_id: UUID) -> ImportBatch | None:
        row = await self._session.scalar(
            select(SalesImportBatchRow)
            .where(SalesImportBatchRow.tenant_id == tenant_id, SalesImportBatchRow.id == batch_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _batch(row, with_diff=True)

    async def batches(
        self, tenant_id: UUID, *, limit: int, offset: int = 0
    ) -> builtins.list[ImportBatch]:
        rows = await self._session.scalars(
            select(SalesImportBatchRow)
            .where(SalesImportBatchRow.tenant_id == tenant_id)
            .order_by(desc(SalesImportBatchRow.created_at))
            .limit(limit)
            .offset(offset)
        )
        return [_batch(row, with_diff=False) for row in rows]

    async def previous(
        self, tenant_id: UUID, *, source_name: str, signature: str
    ) -> ImportBatch | None:
        statement = select(SalesImportBatchRow).where(
            SalesImportBatchRow.tenant_id == tenant_id, SalesImportBatchRow.state == "applied"
        )
        if source_name:
            statement = statement.where(SalesImportBatchRow.source_name == source_name)
        elif signature:
            statement = statement.where(SalesImportBatchRow.signature == signature)
        else:
            return None
        row = await self._session.scalar(
            statement.order_by(desc(SalesImportBatchRow.applied_at)).limit(1)
        )
        return None if row is None else _batch(row, with_diff=False)

    async def leads_of(self, tenant_id: UUID, batch_id: UUID) -> builtins.list[Lead]:
        rows = await self._session.scalars(
            select(SalesLeadRow)
            .where(
                SalesLeadRow.tenant_id == tenant_id,
                select(SalesLeadSourceRow.id)
                .where(
                    SalesLeadSourceRow.batch_id == batch_id,
                    SalesLeadSourceRow.lead_id == SalesLeadRow.id,
                )
                .exists(),
            )
            .execution_options(populate_existing=True)
        )
        return [lead_of(row) for row in rows]

    async def add_sources(
        self, tenant_id: UUID, sources: builtins.list[FieldSource], *, now: datetime
    ) -> None:
        values = [
            {
                "id": new_id(),
                "tenant_id": tenant_id,
                "lead_id": item.lead_id,
                "batch_id": item.batch_id,
                "field": item.field,
                "source_value": item.source_value,
                "normalised_value": item.normalised_value,
                "certainty": item.certainty,
                "created_at": now,
            }
            for item in sources
        ]
        for start in range(0, len(values), 1000):
            await self._session.execute(
                insert(SalesLeadSourceRow)
                .values(values[start : start + 1000])
                .on_conflict_do_nothing(constraint="sales_lead_sources_once")
            )

    async def sources(self, tenant_id: UUID, lead_id: UUID) -> builtins.list[FieldSource]:
        rows = await self._session.scalars(
            select(SalesLeadSourceRow)
            .where(SalesLeadSourceRow.tenant_id == tenant_id, SalesLeadSourceRow.lead_id == lead_id)
            .order_by(SalesLeadSourceRow.created_at, SalesLeadSourceRow.field)
        )
        return [
            FieldSource(
                lead_id=row.lead_id,
                batch_id=row.batch_id,
                field=row.field,
                source_value=row.source_value,
                normalised_value=row.normalised_value,
                certainty=row.certainty,
            )
            for row in rows
        ]

    async def profile(self, tenant_id: UUID, name: str) -> MappingProfile | None:
        row = await self._session.scalar(
            select(SalesMappingProfileRow).where(
                SalesMappingProfileRow.tenant_id == tenant_id, SalesMappingProfileRow.name == name
            )
        )
        return None if row is None else _profile(row)

    async def profile_by_signature(self, tenant_id: UUID, signature: str) -> MappingProfile | None:
        row = await self._session.scalar(
            select(SalesMappingProfileRow)
            .where(
                SalesMappingProfileRow.tenant_id == tenant_id,
                SalesMappingProfileRow.signature == signature,
            )
            .order_by(desc(SalesMappingProfileRow.updated_at))
            .limit(1)
        )
        return None if row is None else _profile(row)

    async def profiles(self, tenant_id: UUID) -> builtins.list[MappingProfile]:
        rows = await self._session.scalars(
            select(SalesMappingProfileRow)
            .where(SalesMappingProfileRow.tenant_id == tenant_id)
            .order_by(SalesMappingProfileRow.name)
        )
        return [_profile(row) for row in rows]

    async def save_profile(self, profile: MappingProfile) -> MappingProfile:
        statement = insert(SalesMappingProfileRow).values(
            id=profile.id,
            tenant_id=profile.tenant_id,
            name=profile.name[:120],
            signature=profile.signature,
            headers=list(profile.headers),
            mapping=list(profile.mapping),
            approved_by=profile.approved_by,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
        )
        statement = statement.on_conflict_do_update(
            constraint="sales_mapping_profiles_once",
            set_={
                "signature": statement.excluded.signature,
                "headers": statement.excluded.headers,
                "mapping": statement.excluded.mapping,
                "approved_by": statement.excluded.approved_by,
                "updated_at": statement.excluded.updated_at,
            },
        )
        await self._session.execute(statement)
        saved = await self.profile(profile.tenant_id, profile.name[:120])
        assert saved is not None
        return saved

    async def leads_by_name(
        self, tenant_id: UUID, keys: builtins.list[str]
    ) -> dict[str, builtins.list[Lead]]:
        found: dict[str, builtins.list[Lead]] = {}
        wanted = sorted({key for key in keys if key})
        for start in range(0, len(wanted), 1000):
            rows = await self._session.scalars(
                select(SalesLeadRow)
                .where(
                    SalesLeadRow.tenant_id == tenant_id,
                    (_FIRST + " " + _LAST).in_(wanted[start : start + 1000]),
                )
                .execution_options(populate_existing=True)
            )
            for row in rows:
                lead = lead_of(row)
                found.setdefault(person_key(lead.first_name, lead.last_name), []).append(lead)
        return found

    async def update_lead(
        self, tenant_id: UUID, lead_id: UUID, changes: dict[str, str], *, now: datetime
    ) -> None:
        values: dict[str, Any] = {
            name: value for name, value in changes.items() if name in IMPORTED_DETAILS
        }
        if not values:
            return
        await self._session.execute(
            update(SalesLeadRow)
            .where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.id == lead_id)
            .values(**values, updated_at=now)
        )


class SqlDomainCheckStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID, domain: str, day: date) -> bool | None:
        return await self._session.scalar(
            select(SalesDomainCheckRow.accepts).where(
                SalesDomainCheckRow.tenant_id == tenant_id,
                SalesDomainCheckRow.domain == domain,
                SalesDomainCheckRow.checked_on == day,
            )
        )

    async def save(self, tenant_id: UUID, domain: str, day: date, accepts: bool) -> None:
        await self._session.execute(
            insert(SalesDomainCheckRow)
            .values(tenant_id=tenant_id, domain=domain, checked_on=day, accepts=accepts)
            .on_conflict_do_nothing()
        )
