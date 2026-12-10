"""A type's profile, the legacy status list and loaded order type drafts over HTTP (t_0095).

Looking needs `orders.see`; changing a profile or a status mapping and accepting or
dismissing a loaded draft need `orders.types.change`. A loaded draft never overwrites a
type or an AI config already there.

This router is included before the order routes, so its fixed paths are not read as an
order id.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.orders.api.permissions import SEE
from connect.modules.orders.api.type_dependencies import OrderTypesClient, get_order_types
from connect.modules.orders.domain.order_types import (
    CLAIM_ROUTES,
    SERVICE_KIND_LABEL,
    LegacyStatus,
    TypeImport,
    TypeProfile,
    claim_route_of,
    in_effect,
    legacy_target_of,
    service_kind_of,
    urgency_of,
)
from connect.platform.auth.permissions import needs
from connect.platform.security.catalog import ORDERS_TYPES_CHANGE, Level

TYPES_CHANGE = needs(ORDERS_TYPES_CHANGE, Level.WRITE)

router = APIRouter(prefix="/tenants/{tenant_id}/orders", tags=["orders"])

Client = Annotated[OrderTypesClient, Depends(get_order_types)]
StateName = Literal["", "draft", "accepted", "dismissed"]


class OrderTypeProfileBody(BaseModel):
    urgency: Literal["", "routine", "urgent", "stat"] = ""
    """How urgent the type's orders usually are. Empty: not set."""
    service_kind: Literal["", "equipment", "service"] = ""
    """Physical equipment, or a service or procedure. Empty: not set."""
    effective_from: date | None = None
    effective_to: date | None = None
    """The type's first and last day in use. Empty: always."""
    claim_route: str = Field(default="", max_length=40)
    """The claim route its claims usually take (a routing matrix route code). A link a
    person reads; billing never reads it."""

    def profile(self) -> TypeProfile:
        return TypeProfile(
            urgency=urgency_of(self.urgency),
            service_kind=service_kind_of(self.service_kind),
            effective_from=self.effective_from,
            effective_to=self.effective_to,
            claim_route=claim_route_of(self.claim_route),
        )


class OrderTypeProfileModel(OrderTypeProfileBody):
    code: str
    service_kind_label: str
    in_effect: bool
    """Whether the type is in use today. False: not started yet or expired."""
    claim_routes: list[str] = Field(default_factory=lambda: list(CLAIM_ROUTES))
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @classmethod
    def of(cls, code: str, profile: TypeProfile, today: date) -> OrderTypeProfileModel:
        return cls(
            code=code,
            urgency=profile.urgency,
            service_kind=profile.service_kind,
            service_kind_label=SERVICE_KIND_LABEL[profile.service_kind],
            effective_from=profile.effective_from,
            effective_to=profile.effective_to,
            claim_route=profile.claim_route,
            in_effect=in_effect(profile, today),
            updated_at=profile.updated_at,
            updated_by=profile.updated_by,
        )


class OrderTypeProfilesResponse(BaseModel):
    profiles: list[OrderTypeProfileModel]


@router.get("/type-profiles", **SEE)
async def list_order_type_profiles(client: Client) -> OrderTypeProfilesResponse:
    """Every saved type profile. A type without one has nothing set."""
    today = client.profiles.today()
    found = await client.profiles.profiles(client.tenant_id)
    return OrderTypeProfilesResponse(
        profiles=[OrderTypeProfileModel.of(c, p, today) for c, p in sorted(found.items())]
    )


@router.get("/types/{code}/profile", **SEE)
async def get_order_type_profile(code: str, client: Client) -> OrderTypeProfileModel:
    profile = await client.profiles.profile(client.tenant_id, code)
    return OrderTypeProfileModel.of(code, profile, client.profiles.today())


@router.put("/types/{code}/profile", **TYPES_CHANGE)
async def save_order_type_profile(
    code: str, body: OrderTypeProfileBody, client: Client
) -> OrderTypeProfileModel:
    saved = await client.profiles.save_profile(
        client.tenant_id, client.user_id, code, body.profile()
    )
    return OrderTypeProfileModel.of(code, saved, client.profiles.today())


# ---- the existing product's statuses -------------------------------------------------------


class OrderLegacyStatusBody(BaseModel):
    legacy_status: str = Field(min_length=1, max_length=80)
    """The status as the existing product wrote it."""
    order_status: Literal["", "open", "on_hold", "done", "cancelled"] = ""
    """The status it maps to. Empty: not mapped yet."""
    note: str = Field(default="", max_length=500)


class OrderLegacyStatusModel(OrderLegacyStatusBody):
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @classmethod
    def of(cls, entry: LegacyStatus) -> OrderLegacyStatusModel:
        return cls(
            legacy_status=entry.legacy_status,
            order_status=entry.order_status,
            note=entry.note,
            updated_at=entry.updated_at,
            updated_by=entry.updated_by,
        )


class OrderLegacyStatusesResponse(BaseModel):
    statuses: list[OrderLegacyStatusModel]


@router.get("/legacy-statuses", **SEE)
async def list_order_legacy_statuses(client: Client) -> OrderLegacyStatusesResponse:
    found = await client.profiles.legacy_statuses(client.tenant_id)
    return OrderLegacyStatusesResponse(statuses=[OrderLegacyStatusModel.of(e) for e in found])


@router.put("/legacy-statuses", **TYPES_CHANGE)
async def save_order_legacy_status(
    body: OrderLegacyStatusBody, client: Client
) -> OrderLegacyStatusModel:
    """One status mapped, or unmapped with an empty status. Never deleted."""
    saved = await client.profiles.save_legacy_status(
        client.tenant_id,
        client.user_id,
        LegacyStatus(
            legacy_status=body.legacy_status,
            order_status=legacy_target_of(body.order_status),
            note=body.note,
        ),
    )
    return OrderLegacyStatusModel.of(saved)


# ---- loaded drafts ---------------------------------------------------------------------------


class OrderTypeImportModel(BaseModel):
    id: UUID
    kind: str
    """`order_type` or `ai_config`."""
    legacy_id: str
    code: str
    """The order type's code (for an AI config: the type it is for)."""
    name: str
    data: dict[str, object]
    source: str
    provenance: dict[str, object]
    state: str
    """`draft`, `accepted` or `dismissed`."""
    result: str
    created_at: datetime
    decided_at: datetime | None = None
    decided_by: UUID | None = None

    @classmethod
    def of(cls, item: TypeImport) -> OrderTypeImportModel:
        return cls(
            id=item.id,
            kind=item.kind,
            legacy_id=item.legacy_id,
            code=item.code,
            name=item.name,
            data=dict(item.data),
            source=item.source,
            provenance=dict(item.provenance),
            state=item.state,
            result=item.result,
            created_at=item.created_at,
            decided_at=item.decided_at,
            decided_by=item.decided_by,
        )


class OrderTypeImportsResponse(BaseModel):
    imports: list[OrderTypeImportModel]
    total: int


class OrderTypeImportDismissBody(BaseModel):
    reason: str = Field(default="", max_length=500)


@router.get("/type-imports", **SEE)
async def list_order_type_imports(
    client: Client,
    state: Annotated[StateName, Query()] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
) -> OrderTypeImportsResponse:
    """Order types and AI configs loaded from the existing product, newest first."""
    found, total = await client.imports.list(
        client.tenant_id, state=state or None, limit=limit, offset=offset
    )
    return OrderTypeImportsResponse(
        imports=[OrderTypeImportModel.of(i) for i in found], total=total
    )


@router.post("/type-imports/{import_id}/accept", **TYPES_CHANGE)
async def accept_order_type_import(import_id: UUID, client: Client) -> OrderTypeImportModel:
    """The draft added as a new type or AI config; refused when one is already there."""
    return OrderTypeImportModel.of(
        await client.imports.accept(client.tenant_id, client.user_id, import_id)
    )


@router.post("/type-imports/{import_id}/dismiss", **TYPES_CHANGE)
async def dismiss_order_type_import(
    import_id: UUID, body: OrderTypeImportDismissBody, client: Client
) -> OrderTypeImportModel:
    return OrderTypeImportModel.of(
        await client.imports.dismiss(client.tenant_id, client.user_id, import_id, body.reason)
    )
