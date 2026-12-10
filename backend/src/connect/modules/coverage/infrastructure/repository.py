"""A client's payers in the tenant's database. Moved from Intake's store in wave 1, step 4."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Text, cast, delete, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.coverage.domain.payers import ROUTE_KINDS, EligibilityIdentity, Payer, words
from connect.modules.coverage.infrastructure.models import CoveragePayerRow
from connect.platform.persistence.change_trail import note_change


def _contains(text: str) -> str:
    """A LIKE pattern for text anywhere, with the pattern characters taken literally."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _payer(row: CoveragePayerRow) -> Payer:
    return Payer(
        row.payer_id,
        row.name,
        tuple(row.aliases),
        row.route,
        row.medicare,
        phone=row.phone,
        fax=row.fax,
        claims_address=row.claims_address,
        website=row.website,
        notes=row.notes,
        active=row.active,
        auth_fax=row.auth_fax,
        appeal_days=row.appeal_days,
        source=row.source,
        legacy_id=row.legacy_id,
        eligibility_payer_id=row.eligibility_payer_id,
        states=tuple(row.states or ()),
        member_prefixes=tuple(row.member_prefixes or ()),
        branch_ids=tuple(UUID(str(value)) for value in (row.branch_ids or ())),
        route_ids=tuple(
            (route, str((row.route_ids or {}).get(route, "")))
            for route in ROUTE_KINDS
            if (row.route_ids or {}).get(route)
        ),
        eligibility_identity=EligibilityIdentity(
            npi=str((row.eligibility_identity or {}).get("npi", "")),
            name=str((row.eligibility_identity or {}).get("name", "")),
            tax_id=str((row.eligibility_identity or {}).get("tax_id", "")),
        ),
        member_id_formats=tuple(row.member_id_formats or ()),
        details=dict(row.details or {}),
        end_date=row.end_date,
        payer_class=row.payer_class or "",
    )


def _values(payer: Payer) -> dict[str, Any]:
    return {
        "name": payer.name,
        "aliases": list(payer.aliases),
        "route": payer.route,
        "medicare": payer.medicare,
        "phone": payer.phone,
        "fax": payer.fax,
        "claims_address": payer.claims_address,
        "website": payer.website,
        "notes": payer.notes,
        "active": payer.active,
        "auth_fax": payer.auth_fax,
        "appeal_days": payer.appeal_days,
        "source": payer.source,
        "legacy_id": payer.legacy_id,
        "eligibility_payer_id": payer.eligibility_payer_id,
        "states": list(payer.states),
        "member_prefixes": list(payer.member_prefixes),
        "branch_ids": [str(value) for value in payer.branch_ids],
        "route_ids": dict(payer.route_ids),
        "eligibility_identity": {
            key: value
            for key, value in (
                ("npi", payer.eligibility_identity.npi),
                ("name", payer.eligibility_identity.name),
                ("tax_id", payer.eligibility_identity.tax_id),
            )
            if value
        },
        "member_id_formats": list(payer.member_id_formats),
        "details": dict(payer.details),
        "end_date": payer.end_date,
        "payer_class": payer.payer_class,
    }


PAYER_RECORD = "coverage_payers"
"""The payer's record type in the change trail; the record id is `tenant:payer_id`, as the
trail keys a row it sees itself."""


class SqlPayerStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def all(self, tenant_id: UUID) -> builtins.list[Payer]:
        rows = await self._session.scalars(
            select(CoveragePayerRow)
            .where(CoveragePayerRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return [_payer(row) for row in rows]

    async def page(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
        branch_id: UUID | None = None,
    ) -> tuple[builtins.list[Payer], int]:
        where: list[ColumnElement[bool]] = [CoveragePayerRow.tenant_id == tenant_id]
        if not include_inactive:
            where.append(CoveragePayerRow.active.is_(True))
        if branch_id is not None:
            where.append(
                or_(
                    func.jsonb_array_length(CoveragePayerRow.branch_ids) == 0,
                    CoveragePayerRow.branch_ids.contains([str(branch_id)]),
                )
            )

        for part in words(query).split():
            pattern = _contains(part)
            where.append(
                or_(
                    CoveragePayerRow.payer_id.ilike(pattern, escape="\\"),
                    CoveragePayerRow.name.ilike(pattern, escape="\\"),
                    cast(CoveragePayerRow.aliases, Text).ilike(pattern, escape="\\"),
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(CoveragePayerRow).where(*where)
        )
        rows = await self._session.scalars(
            select(CoveragePayerRow)
            .where(*where)
            .order_by(func.lower(CoveragePayerRow.name), CoveragePayerRow.payer_id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_payer(row) for row in rows], int(total or 0)

    async def get(self, tenant_id: UUID, payer_id: str) -> Payer | None:
        row = await self._session.scalar(
            select(CoveragePayerRow)
            .where(CoveragePayerRow.tenant_id == tenant_id, CoveragePayerRow.payer_id == payer_id)
            .execution_options(populate_existing=True)
        )
        return _payer(row) if row else None

    async def add(self, tenant_id: UUID, payer: Payer) -> None:
        await self._session.execute(
            insert(CoveragePayerRow).values(
                tenant_id=tenant_id, payer_id=payer.payer_id, **_values(payer)
            )
        )
        await note_change(
            self._session,
            record_type=PAYER_RECORD,
            record_id=f"{tenant_id}:{payer.payer_id}",
            action="added",
        )

    async def save(self, tenant_id: UUID, payer: Payer) -> None:
        before = await self.get(tenant_id, payer.payer_id)
        if before is not None:
            old, new = _values(before), _values(payer)
            changed = sorted(key for key in new if old.get(key) != new[key])
            if not changed:
                return
            await note_change(
                self._session,
                record_type=PAYER_RECORD,
                record_id=f"{tenant_id}:{payer.payer_id}",
                action="changed",
                fields=changed,
            )
        await self._session.execute(
            update(CoveragePayerRow)
            .where(
                CoveragePayerRow.tenant_id == tenant_id,
                CoveragePayerRow.payer_id == payer.payer_id,
            )
            .values(**_values(payer))
        )

    async def replace_all(self, tenant_id: UUID, payers: Sequence[Payer]) -> None:
        await self._session.execute(
            delete(CoveragePayerRow).where(CoveragePayerRow.tenant_id == tenant_id)
        )
        if payers:
            await self._session.execute(
                insert(CoveragePayerRow),
                [
                    {"tenant_id": tenant_id, "payer_id": payer.payer_id, **_values(payer)}
                    for payer in payers
                ],
            )
