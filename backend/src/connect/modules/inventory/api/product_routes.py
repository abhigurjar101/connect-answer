"""The product master over HTTP (t_0107): product families, which family an item is in,
relationships between products and codes, the starter draft, and one item's master view.

Looking needs `inventory.see`; changing needs `inventory.settings.change`. Every route names
the organization; a record of another organization is not found.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.inventory.api.permissions import SEE, SETTINGS
from connect.modules.inventory.application.products import ItemMaster, ProductMasterService
from connect.modules.inventory.domain.products import (
    RELATION_LABEL,
    FamilyDraft,
    FamilyMember,
    ProductFamily,
    Relationship,
)
from connect.modules.inventory.infrastructure.products import SqlProductStore
from connect.modules.inventory.infrastructure.repository import SqlInventoryStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/inventory/product-master", tags=["inventory"])


@dataclass(frozen=True, slots=True)
class ProductsClient:
    tenant_id: UUID
    user_id: UUID
    products: ProductMasterService


async def get_products(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[ProductsClient]:
    """For an organization's own people; the tenant in the path must be one the signed-in
    person belongs to."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use inventory")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield ProductsClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                products=ProductMasterService(SqlProductStore(session), SqlInventoryStore(session)),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[ProductsClient, Depends(get_products)]
Text = Annotated[str, Field(max_length=120)]


class ProductFamilyModel(BaseModel):
    id: UUID
    code: str
    name: str
    hcpcs: list[str]
    required_documents: list[str]
    needs_review: bool
    active: bool
    note: str
    updated_at: datetime

    @classmethod
    def of(cls, f: ProductFamily) -> ProductFamilyModel:
        return cls(
            id=f.id,
            code=f.code,
            name=f.name,
            hcpcs=list(f.hcpcs),
            required_documents=list(f.required_documents),
            needs_review=f.needs_review,
            active=f.active,
            note=f.note,
            updated_at=f.updated_at,
        )


class ProductFamiliesResponse(BaseModel):
    families: list[ProductFamilyModel]


class ProductFamilyBody(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    hcpcs: list[Annotated[str, Field(max_length=10)]] = Field(
        default_factory=list[str], max_length=100
    )
    required_documents: list[Text] = Field(default_factory=list[str], max_length=30)
    active: bool = True
    note: str = Field(default="", max_length=1000)

    def draft(self) -> FamilyDraft:
        return FamilyDraft(
            code=self.code,
            name=self.name,
            hcpcs=self.hcpcs,
            required_documents=self.required_documents,
            active=self.active,
            note=self.note,
        )


class ProductRelationshipModel(BaseModel):
    id: UUID
    source_kind: str
    source: str
    kind: str
    kind_label: str
    target_kind: str
    target: str
    note: str
    needs_review: bool

    @classmethod
    def of(cls, r: Relationship) -> ProductRelationshipModel:
        return cls(
            id=r.id,
            source_kind=r.source.kind,
            source=r.source.ref,
            kind=r.kind,
            kind_label=RELATION_LABEL.get(r.kind, r.kind),
            target_kind=r.target.kind,
            target=r.target.ref,
            note=r.note,
            needs_review=r.needs_review,
        )


class ProductRelationshipsResponse(BaseModel):
    relationships: list[ProductRelationshipModel]


class ProductRelationshipBody(BaseModel):
    source_kind: str = Field(max_length=10)
    source: str = Field(min_length=1, max_length=60)
    kind: str = Field(max_length=20)
    target_kind: str = Field(max_length=10)
    target: str = Field(min_length=1, max_length=60)
    note: str = Field(default="", max_length=500)


class ProductMemberBody(BaseModel):
    family_id: UUID | None = None
    """None takes the item out of its family."""
    required_documents: list[Text] = Field(default_factory=list[str], max_length=30)


class ProductMemberModel(BaseModel):
    item_id: UUID
    family_id: UUID
    required_documents: list[str]

    @classmethod
    def of(cls, m: FamilyMember) -> ProductMemberModel:
        return cls(
            item_id=m.item_id,
            family_id=m.family_id,
            required_documents=list(m.required_documents),
        )


class ItemMasterModel(BaseModel):
    item_id: UUID
    item_code: str
    item_name: str
    family: ProductFamilyModel | None
    member: ProductMemberModel | None
    codes: list[str]
    relationships: list[ProductRelationshipModel]
    required_documents: list[str]

    @classmethod
    def of(cls, m: ItemMaster) -> ItemMasterModel:
        return cls(
            item_id=m.item.id,
            item_code=m.item.code,
            item_name=m.item.name,
            family=ProductFamilyModel.of(m.family) if m.family else None,
            member=ProductMemberModel.of(m.member) if m.member else None,
            codes=list(m.codes),
            relationships=[ProductRelationshipModel.of(r) for r in m.relationships],
            required_documents=list(m.required_documents),
        )


class ProductStarterResponse(BaseModel):
    families_added: int
    relationships_added: int


@router.get("/families", **SEE)
async def list_product_families(client: Client) -> ProductFamiliesResponse:
    found = await client.products.families(client.tenant_id)
    return ProductFamiliesResponse(families=[ProductFamilyModel.of(f) for f in found])


@router.post("/families", **SETTINGS)
async def add_product_family(body: ProductFamilyBody, client: Client) -> ProductFamilyModel:
    family = await client.products.add_family(client.tenant_id, client.user_id, body.draft())
    return ProductFamilyModel.of(family)


@router.put("/families/{family_id}", **SETTINGS)
async def change_product_family(
    family_id: UUID, body: ProductFamilyBody, client: Client
) -> ProductFamilyModel:
    """A person's change confirms a starter family: it no longer needs review."""
    family = await client.products.change_family(
        client.tenant_id, client.user_id, family_id, body.draft()
    )
    return ProductFamilyModel.of(family)


@router.post("/families/{family_id}/confirm", **SETTINGS)
async def confirm_product_family(family_id: UUID, client: Client) -> ProductFamilyModel:
    """A person reviewed a starter family and keeps it as it is."""
    family = await client.products.confirm_family(client.tenant_id, client.user_id, family_id)
    return ProductFamilyModel.of(family)


@router.post("/starter", **SETTINGS)
async def add_product_starter(client: Client) -> ProductStarterResponse:
    """Add the starter families and relationships not yet kept, each needing review."""
    families, relationships = await client.products.add_starter(client.tenant_id, client.user_id)
    return ProductStarterResponse(families_added=families, relationships_added=relationships)


@router.get("/relationships", **SEE)
async def list_product_relationships(client: Client) -> ProductRelationshipsResponse:
    found = await client.products.relationships(client.tenant_id)
    return ProductRelationshipsResponse(
        relationships=[ProductRelationshipModel.of(r) for r in found]
    )


@router.post("/relationships", **SETTINGS)
async def add_product_relationship(
    body: ProductRelationshipBody, client: Client
) -> ProductRelationshipModel:
    found = await client.products.relate(
        client.tenant_id,
        client.user_id,
        source_kind=body.source_kind,
        source=body.source,
        kind=body.kind,
        target_kind=body.target_kind,
        target=body.target,
        note=body.note,
    )
    return ProductRelationshipModel.of(found)


@router.delete("/relationships/{relationship_id}", status_code=204, **SETTINGS)
async def remove_product_relationship(relationship_id: UUID, client: Client) -> None:
    await client.products.unrelate(client.tenant_id, relationship_id)


@router.get("/items/{item_id}", **SEE)
async def get_item_product_master(item_id: UUID, client: Client) -> ItemMasterModel:
    """The item's family, codes, relationships and the documents an order of it needs."""
    return ItemMasterModel.of(await client.products.item_master(client.tenant_id, item_id))


@router.put("/items/{item_id}", **SETTINGS)
async def set_item_product_family(
    item_id: UUID, body: ProductMemberBody, client: Client
) -> ItemMasterModel:
    await client.products.set_family(
        client.tenant_id, client.user_id, item_id, body.family_id, body.required_documents
    )
    return ItemMasterModel.of(await client.products.item_master(client.tenant_id, item_id))
