"""The product master (C0324, C0359) in memory: families on items and HCPCS codes,
relationships, required documents and the starter draft that needs review. Invented data."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.inventory.application.products import ProductMasterService
from connect.modules.inventory.domain.products import (
    STARTER_FAMILIES,
    FamilyDraft,
    FamilyMember,
    ProductFamily,
    ProductRef,
    Relationship,
)
from connect.modules.inventory.domain.stock import Item
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER_TENANT = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 7, 9, tzinfo=UTC)
ITEM = Item(
    id=UUID("77777777-7777-4777-8777-777777777771"),
    tenant_id=TENANT,
    code="CPAP-1",
    name="Sample CPAP",
    created_at=NOW,
    updated_at=NOW,
    billing_code="E0601",
)
MASK = Item(
    id=UUID("77777777-7777-4777-8777-777777777772"),
    tenant_id=TENANT,
    code="MASK-1",
    name="Sample mask",
    created_at=NOW,
    updated_at=NOW,
    billing_code="A7034",
)


class MemoryProducts:
    def __init__(self) -> None:
        self.fams: dict[UUID, ProductFamily] = {}
        self.mems: dict[tuple[UUID, UUID], FamilyMember] = {}
        self.rels: list[Relationship] = []

    async def families(self, tenant_id: UUID) -> list[ProductFamily]:
        return [f for f in self.fams.values() if f.tenant_id == tenant_id]

    async def family(self, tenant_id: UUID, family_id: UUID) -> ProductFamily | None:
        found = self.fams.get(family_id)
        return found if found and found.tenant_id == tenant_id else None

    async def family_by_code(self, tenant_id: UUID, code: str) -> ProductFamily | None:
        return next(
            (f for f in self.fams.values() if f.tenant_id == tenant_id and f.code == code), None
        )

    async def save_family(self, family: ProductFamily) -> None:
        self.fams[family.id] = family

    async def member(self, tenant_id: UUID, item_id: UUID) -> FamilyMember | None:
        return self.mems.get((tenant_id, item_id))

    async def members(self, tenant_id: UUID, family_id: UUID) -> list[FamilyMember]:
        return [m for m in self.mems.values() if m.family_id == family_id]

    async def save_member(self, member: FamilyMember) -> None:
        self.mems[(member.tenant_id, member.item_id)] = member

    async def remove_member(self, tenant_id: UUID, item_id: UUID) -> None:
        self.mems.pop((tenant_id, item_id), None)

    async def relationships(
        self, tenant_id: UUID, refs: Sequence[ProductRef] = ()
    ) -> list[Relationship]:
        mine = [r for r in self.rels if r.tenant_id == tenant_id]
        if not refs:
            return mine
        return [r for r in mine if r.source in refs or r.target in refs]

    async def add_relationship(self, relationship: Relationship) -> bool:
        same = (relationship.tenant_id, relationship.source, relationship.kind, relationship.target)
        if any((r.tenant_id, r.source, r.kind, r.target) == same for r in self.rels):
            return False
        self.rels.append(relationship)
        return True

    async def remove_relationship(self, tenant_id: UUID, relationship_id: UUID) -> bool:
        before = len(self.rels)
        self.rels = [r for r in self.rels if r.id != relationship_id]
        return len(self.rels) < before


class Items:
    async def get_item(self, tenant_id: UUID, item_id: UUID) -> Item | None:
        found = {ITEM.id: ITEM, MASK.id: MASK}.get(item_id)
        return found if found and found.tenant_id == tenant_id else None


def _service() -> ProductMasterService:
    return ProductMasterService(MemoryProducts(), Items(), now=lambda: NOW, new_id=uuid4)


async def test_an_items_master_joins_its_family_codes_relationships_and_documents() -> None:
    products = _service()
    family = await products.add_family(
        TENANT,
        USER,
        FamilyDraft(
            code="cpap",
            name="CPAP devices",
            hcpcs=["e0601", "E0601", "E0470"],
            required_documents=["Written order", "written order", "Sleep study"],
        ),
    )
    assert family.code == "CPAP" and family.hcpcs == ("E0601", "E0470")
    assert family.required_documents == ("Written order", "Sleep study")
    assert not family.needs_review
    await products.set_family(TENANT, USER, ITEM.id, family.id, ["Delivery ticket"])
    await products.relate(
        TENANT,
        USER,
        source_kind="item",
        source=str(MASK.id),
        kind="accessory_of",
        target_kind="hcpcs",
        target="e0601",
    )
    master = await products.item_master(TENANT, ITEM.id)
    assert master.family is not None and master.family.code == "CPAP"
    assert master.codes == ("E0601", "E0470")
    assert master.required_documents == ("Written order", "Sleep study", "Delivery ticket")
    assert [r.kind for r in master.relationships] == ["accessory_of"]

    await products.set_family(TENANT, USER, ITEM.id, None)
    assert (await products.item_master(TENANT, ITEM.id)).family is None


async def test_the_product_master_refuses_what_is_not_the_organizations() -> None:
    products = _service()
    with pytest.raises(NotFoundError):
        await products.item_master(OTHER_TENANT, ITEM.id)
    with pytest.raises(ValidationError):
        await products.add_family(TENANT, USER, FamilyDraft(code="X", name="X", hcpcs=["123"]))
    with pytest.raises(ValidationError):
        await products.relate(
            TENANT,
            USER,
            source_kind="family",
            source="NOPE",
            kind="requires",
            target_kind="hcpcs",
            target="E0601",
        )
    with pytest.raises(ValidationError):
        await products.relate(
            TENANT,
            USER,
            source_kind="hcpcs",
            source="E0601",
            kind="likes",
            target_kind="hcpcs",
            target="E0470",
        )
    await products.add_family(TENANT, USER, FamilyDraft(code="A", name="A"))
    with pytest.raises(ConflictError):
        await products.add_family(TENANT, USER, FamilyDraft(code="a", name="Again"))


async def test_the_starter_draft_needs_review_until_a_person_confirms_it() -> None:
    products = _service()
    families, relationships = await products.add_starter(TENANT, USER)
    assert families == len(STARTER_FAMILIES) and relationships == 2
    kept = await products.families(TENANT)
    assert all(f.needs_review for f in kept)
    assert all(r.needs_review for r in await products.relationships(TENANT))
    assert await products.add_starter(TENANT, USER) == (0, 0)
    confirmed = await products.confirm_family(TENANT, USER, kept[0].id)
    assert not confirmed.needs_review
