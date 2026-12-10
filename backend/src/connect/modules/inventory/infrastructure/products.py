"""The product master in the organization's database (t_0107)."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.inventory.domain.products import (
    FamilyMember,
    ProductFamily,
    ProductRef,
    Relationship,
    ref_kind,
    relation_kind,
)

_FAMILY = (
    "id, tenant_id, code, name, hcpcs, required_documents, needs_review, active, note,"
    " created_at, created_by, updated_at, updated_by"
)
_RELATION = (
    "id, tenant_id, from_kind, from_ref, kind, to_kind, to_ref, note, needs_review,"
    " created_at, created_by"
)


def _family(row: Any) -> ProductFamily:
    return ProductFamily(
        id=row.id,
        tenant_id=row.tenant_id,
        code=row.code,
        name=row.name,
        hcpcs=tuple(row.hcpcs or ()),
        required_documents=tuple(row.required_documents or ()),
        needs_review=bool(row.needs_review),
        active=bool(row.active),
        note=row.note or "",
        created_at=row.created_at,
        created_by=row.created_by,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _member(row: Any) -> FamilyMember:
    return FamilyMember(
        tenant_id=row.tenant_id,
        item_id=row.item_id,
        family_id=row.family_id,
        required_documents=tuple(row.required_documents or ()),
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _relation(row: Any) -> Relationship:
    return Relationship(
        id=row.id,
        tenant_id=row.tenant_id,
        source=ProductRef(ref_kind(row.from_kind), row.from_ref),
        kind=relation_kind(row.kind),
        target=ProductRef(ref_kind(row.to_kind), row.to_ref),
        note=row.note or "",
        needs_review=bool(row.needs_review),
        created_at=row.created_at,
        created_by=row.created_by,
    )


class SqlProductStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def families(self, tenant_id: UUID) -> builtins.list[ProductFamily]:
        rows = await self._session.execute(
            text(
                f"SELECT {_FAMILY} FROM public.inventory_product_families"
                " WHERE tenant_id = :t ORDER BY code"
            ),
            {"t": tenant_id},
        )
        return [_family(r) for r in rows]

    async def family(self, tenant_id: UUID, family_id: UUID) -> ProductFamily | None:
        row = (
            await self._session.execute(
                text(
                    f"SELECT {_FAMILY} FROM public.inventory_product_families"
                    " WHERE tenant_id = :t AND id = :id"
                ),
                {"t": tenant_id, "id": family_id},
            )
        ).first()
        return _family(row) if row is not None else None

    async def family_by_code(self, tenant_id: UUID, code: str) -> ProductFamily | None:
        row = (
            await self._session.execute(
                text(
                    f"SELECT {_FAMILY} FROM public.inventory_product_families"
                    " WHERE tenant_id = :t AND code = :code"
                ),
                {"t": tenant_id, "code": code},
            )
        ).first()
        return _family(row) if row is not None else None

    async def save_family(self, family: ProductFamily) -> None:
        await self._session.execute(
            text(
                f"INSERT INTO public.inventory_product_families ({_FAMILY}) VALUES"
                " (:id, :t, :code, :name, :hcpcs, :docs, :review, :active, :note,"
                " :created_at, :created_by, :updated_at, :updated_by)"
                " ON CONFLICT (id) DO UPDATE SET code = EXCLUDED.code, name = EXCLUDED.name,"
                " hcpcs = EXCLUDED.hcpcs, required_documents = EXCLUDED.required_documents,"
                " needs_review = EXCLUDED.needs_review, active = EXCLUDED.active,"
                " note = EXCLUDED.note, updated_at = EXCLUDED.updated_at,"
                " updated_by = EXCLUDED.updated_by"
            ),
            {
                "id": family.id,
                "t": family.tenant_id,
                "code": family.code,
                "name": family.name,
                "hcpcs": list(family.hcpcs),
                "docs": list(family.required_documents),
                "review": family.needs_review,
                "active": family.active,
                "note": family.note,
                "created_at": family.created_at,
                "created_by": family.created_by,
                "updated_at": family.updated_at,
                "updated_by": family.updated_by,
            },
        )

    async def member(self, tenant_id: UUID, item_id: UUID) -> FamilyMember | None:
        row = (
            await self._session.execute(
                text(
                    "SELECT * FROM public.inventory_product_members"
                    " WHERE tenant_id = :t AND item_id = :i"
                ),
                {"t": tenant_id, "i": item_id},
            )
        ).first()
        return _member(row) if row is not None else None

    async def members(self, tenant_id: UUID, family_id: UUID) -> builtins.list[FamilyMember]:
        rows = await self._session.execute(
            text(
                "SELECT * FROM public.inventory_product_members"
                " WHERE tenant_id = :t AND family_id = :f"
            ),
            {"t": tenant_id, "f": family_id},
        )
        return [_member(r) for r in rows]

    async def save_member(self, member: FamilyMember) -> None:
        await self._session.execute(
            text(
                "INSERT INTO public.inventory_product_members"
                " (tenant_id, item_id, family_id, required_documents, updated_at, updated_by)"
                " VALUES (:t, :i, :f, :docs, :at, :by)"
                " ON CONFLICT (tenant_id, item_id) DO UPDATE SET family_id = EXCLUDED.family_id,"
                " required_documents = EXCLUDED.required_documents,"
                " updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by"
            ),
            {
                "t": member.tenant_id,
                "i": member.item_id,
                "f": member.family_id,
                "docs": list(member.required_documents),
                "at": member.updated_at,
                "by": member.updated_by,
            },
        )

    async def remove_member(self, tenant_id: UUID, item_id: UUID) -> None:
        await self._session.execute(
            text(
                "DELETE FROM public.inventory_product_members WHERE tenant_id = :t AND item_id = :i"
            ),
            {"t": tenant_id, "i": item_id},
        )

    async def relationships(
        self, tenant_id: UUID, refs: Sequence[ProductRef] = ()
    ) -> builtins.list[Relationship]:
        if not refs:
            rows = await self._session.execute(
                text(
                    f"SELECT {_RELATION} FROM public.inventory_product_relationships"
                    " WHERE tenant_id = :t ORDER BY created_at, id LIMIT 2000"
                ),
                {"t": tenant_id},
            )
            return [_relation(r) for r in rows]
        keys = [f"{r.kind}:{r.ref}" for r in refs]
        rows = await self._session.execute(
            text(
                f"SELECT {_RELATION} FROM public.inventory_product_relationships"
                " WHERE tenant_id = :t AND (from_kind || ':' || from_ref = ANY(:keys)"
                " OR to_kind || ':' || to_ref = ANY(:keys)) ORDER BY created_at, id"
            ),
            {"t": tenant_id, "keys": keys},
        )
        return [_relation(r) for r in rows]

    async def add_relationship(self, relationship: Relationship) -> bool:
        result = await self._session.execute(
            text(
                f"INSERT INTO public.inventory_product_relationships ({_RELATION}) VALUES"
                " (:id, :t, :fk, :fr, :kind, :tk, :tr, :note, :review, :at, :by)"
                " ON CONFLICT ON CONSTRAINT inventory_product_relationships_unique DO NOTHING"
                " RETURNING id"
            ),
            {
                "id": relationship.id,
                "t": relationship.tenant_id,
                "fk": relationship.source.kind,
                "fr": relationship.source.ref,
                "kind": relationship.kind,
                "tk": relationship.target.kind,
                "tr": relationship.target.ref,
                "note": relationship.note,
                "review": relationship.needs_review,
                "at": relationship.created_at,
                "by": relationship.created_by,
            },
        )
        return result.first() is not None

    async def remove_relationship(self, tenant_id: UUID, relationship_id: UUID) -> bool:
        result = await self._session.execute(
            text(
                "DELETE FROM public.inventory_product_relationships"
                " WHERE tenant_id = :t AND id = :id RETURNING id"
            ),
            {"t": tenant_id, "id": relationship_id},
        )
        return result.first() is not None
