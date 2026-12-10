"""The product master's use cases: families, which family an item is in, relationships, the
starter draft, and one item's master view (its family, codes, relationships and the
documents an order of it needs).

Looking needs `inventory.see`; changing needs `inventory.settings.change`; the route
decides.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.modules.inventory.domain.products import (
    STARTER_FAMILIES,
    STARTER_RELATIONSHIPS,
    FamilyDraft,
    FamilyMember,
    ProductFamily,
    ProductRef,
    Relationship,
    clean_documents,
    clean_family,
    clean_family_code,
    clean_hcpcs,
    documents_for,
    ref_kind,
    relation_kind,
)
from connect.modules.inventory.domain.stock import Item
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow


class ProductStore(Protocol):
    async def families(self, tenant_id: UUID) -> builtins.list[ProductFamily]: ...

    async def family(self, tenant_id: UUID, family_id: UUID) -> ProductFamily | None: ...

    async def family_by_code(self, tenant_id: UUID, code: str) -> ProductFamily | None: ...

    async def save_family(self, family: ProductFamily) -> None:
        """Add the family or replace the one with its id."""
        ...

    async def member(self, tenant_id: UUID, item_id: UUID) -> FamilyMember | None: ...

    async def members(self, tenant_id: UUID, family_id: UUID) -> builtins.list[FamilyMember]: ...

    async def save_member(self, member: FamilyMember) -> None: ...

    async def remove_member(self, tenant_id: UUID, item_id: UUID) -> None: ...

    async def relationships(
        self, tenant_id: UUID, refs: Sequence[ProductRef] = ()
    ) -> builtins.list[Relationship]:
        """Every relationship, or those with one of these refs on either side."""
        ...

    async def add_relationship(self, relationship: Relationship) -> bool:
        """False when the same relationship is already kept."""
        ...

    async def remove_relationship(self, tenant_id: UUID, relationship_id: UUID) -> bool: ...


class ItemReader(Protocol):
    async def get_item(self, tenant_id: UUID, item_id: UUID) -> Item | None: ...


@dataclass(frozen=True, slots=True)
class ItemMaster:
    item: Item
    family: ProductFamily | None
    member: FamilyMember | None
    codes: tuple[str, ...]
    relationships: tuple[Relationship, ...]
    required_documents: tuple[str, ...]


class ProductMasterService:
    def __init__(
        self,
        store: ProductStore,
        items: ItemReader,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._items = items
        self._now = now
        self._new_id = new_id

    async def families(self, tenant_id: UUID) -> list[ProductFamily]:
        return sorted(await self._store.families(tenant_id), key=lambda f: f.code)

    async def family(self, tenant_id: UUID, family_id: UUID) -> ProductFamily:
        found = await self._store.family(tenant_id, family_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that product family is not in your catalogue")
        return found

    async def add_family(self, tenant_id: UUID, by: UUID, draft: FamilyDraft) -> ProductFamily:
        cleaned = clean_family(draft)
        if await self._store.family_by_code(tenant_id, cleaned.code) is not None:
            raise ConflictError("a family already has that code")
        now = self._now()
        family = ProductFamily(
            id=self._new_id(),
            tenant_id=tenant_id,
            code=cleaned.code,
            name=cleaned.name,
            hcpcs=tuple(cleaned.hcpcs),
            required_documents=tuple(cleaned.required_documents),
            active=cleaned.active,
            note=cleaned.note,
            created_at=now,
            created_by=by,
            updated_at=now,
            updated_by=by,
        )
        await self._store.save_family(family)
        return family

    async def change_family(
        self, tenant_id: UUID, by: UUID, family_id: UUID, draft: FamilyDraft
    ) -> ProductFamily:
        """A person's change confirms the family: it no longer needs review."""
        found = await self.family(tenant_id, family_id)
        cleaned = clean_family(draft)
        if cleaned.code != found.code:
            other = await self._store.family_by_code(tenant_id, cleaned.code)
            if other is not None and other.id != found.id:
                raise ConflictError("a family already has that code")
        updated = replace(
            found,
            code=cleaned.code,
            name=cleaned.name,
            hcpcs=tuple(cleaned.hcpcs),
            required_documents=tuple(cleaned.required_documents),
            active=cleaned.active,
            note=cleaned.note,
            needs_review=False,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_family(updated)
        return updated

    async def confirm_family(self, tenant_id: UUID, by: UUID, family_id: UUID) -> ProductFamily:
        found = await self.family(tenant_id, family_id)
        updated = replace(found, needs_review=False, updated_at=self._now(), updated_by=by)
        await self._store.save_family(updated)
        return updated

    async def add_starter(self, tenant_id: UUID, by: UUID) -> tuple[int, int]:
        """Add the starter families and relationships the organization does not have yet,
        each marked "needs your review". Returns how many of each were added."""
        now = self._now()
        families = 0
        for starter in STARTER_FAMILIES:
            if await self._store.family_by_code(tenant_id, starter.code) is not None:
                continue
            await self._store.save_family(
                ProductFamily(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    code=starter.code,
                    name=starter.name,
                    hcpcs=starter.hcpcs,
                    required_documents=starter.documents,
                    needs_review=True,
                    note="Starter draft from Connect Answer: needs your review.",
                    created_at=now,
                    created_by=by,
                    updated_at=now,
                    updated_by=by,
                )
            )
            families += 1
        relationships = 0
        for source, kind, target in STARTER_RELATIONSHIPS:
            added = await self._store.add_relationship(
                Relationship(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    source=source,
                    kind=kind,
                    target=target,
                    note="Starter draft: needs your review.",
                    needs_review=True,
                    created_at=now,
                    created_by=by,
                )
            )
            relationships += 1 if added else 0
        return families, relationships

    async def _item(self, tenant_id: UUID, item_id: UUID) -> Item:
        found = await self._items.get_item(tenant_id, item_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that item is not in your inventory")
        return found

    async def set_family(
        self,
        tenant_id: UUID,
        by: UUID,
        item_id: UUID,
        family_id: UUID | None,
        required_documents: Sequence[str] = (),
    ) -> FamilyMember | None:
        """Put an item in a family (with documents of its own), or take it out (None)."""
        await self._item(tenant_id, item_id)
        if family_id is None:
            await self._store.remove_member(tenant_id, item_id)
            return None
        await self.family(tenant_id, family_id)
        member = FamilyMember(
            tenant_id=tenant_id,
            item_id=item_id,
            family_id=family_id,
            required_documents=clean_documents(required_documents),
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_member(member)
        return member

    async def _ref(self, tenant_id: UUID, kind: str, ref: str) -> ProductRef:
        checked = ref_kind(kind)
        if checked == "hcpcs":
            return ProductRef("hcpcs", clean_hcpcs(ref))
        if checked == "family":
            code = clean_family_code(ref)
            if await self._store.family_by_code(tenant_id, code) is None:
                raise ValidationError(f"there is no family {code}")
            return ProductRef("family", code)
        try:
            item_id = UUID(ref.strip())
        except ValueError as error:
            raise ValidationError("name the item by its id") from error
        await self._item(tenant_id, item_id)
        return ProductRef("item", str(item_id))

    async def relationships(self, tenant_id: UUID) -> list[Relationship]:
        return await self._store.relationships(tenant_id)

    async def relate(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        source_kind: str,
        source: str,
        kind: str,
        target_kind: str,
        target: str,
        note: str = "",
    ) -> Relationship:
        left = await self._ref(tenant_id, source_kind, source)
        right = await self._ref(tenant_id, target_kind, target)
        if left == right:
            raise ValidationError("a product is not related to itself")
        relationship = Relationship(
            id=self._new_id(),
            tenant_id=tenant_id,
            source=left,
            kind=relation_kind(kind),
            target=right,
            note=" ".join(note.split())[:500],
            created_at=self._now(),
            created_by=by,
        )
        if not await self._store.add_relationship(relationship):
            raise ConflictError("that relationship is already kept")
        return relationship

    async def unrelate(self, tenant_id: UUID, relationship_id: UUID) -> None:
        if not await self._store.remove_relationship(tenant_id, relationship_id):
            raise NotFoundError("that relationship is not kept")

    async def item_master(self, tenant_id: UUID, item_id: UUID) -> ItemMaster:
        """One item in the product master: its family, its codes (its billing code and its
        family's), every relationship of the item, its codes or its family, and the
        documents an order of it needs."""
        item = await self._item(tenant_id, item_id)
        member = await self._store.member(tenant_id, item_id)
        family = await self._store.family(tenant_id, member.family_id) if member else None
        codes = tuple(
            dict.fromkeys(
                c
                for c in (item.billing_code.strip().upper(), *(family.hcpcs if family else ()))
                if c
            )
        )
        refs = [ProductRef("item", str(item.id)), *(ProductRef("hcpcs", c) for c in codes)]
        if family is not None:
            refs.append(ProductRef("family", family.code))
        return ItemMaster(
            item=item,
            family=family,
            member=member,
            codes=codes,
            relationships=tuple(await self._store.relationships(tenant_id, refs)),
            required_documents=documents_for(family, member),
        )
