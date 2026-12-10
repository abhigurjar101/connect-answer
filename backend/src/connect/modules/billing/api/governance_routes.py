"""Governing fee schedules and contracts over HTTP (t_0107): the approval switch and its
preview, versions waiting for a second person, reverting to an earlier version, contract
precedence and which contract governs, and saved column maps for the fee import.

Looking needs `billing.see`. Switching approval and setting the precedence need
`billing.settings.change` and are written to the audit log. Deciding a version, reverting
and keeping a column map need `billing.pricing.change`; the person who saved a version may
not approve it.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.depth_routes import BillingContractModel
from connect.modules.billing.api.permissions import PRICING, SEE, SETTINGS
from connect.modules.billing.api.pricing_routes import (
    BillingFeeLineModel,
    BillingFeeVersionModel,
    BillingFeeVersionResponse,
)
from connect.modules.billing.domain.fee_governance import (
    PRECEDENCE_LABEL,
    PRECEDENCES,
    ApprovalPreview,
    ImportMap,
    PricingSettings,
)
from connect.modules.billing.domain.pricing_extras import LINE_COLUMNS

router = APIRouter(
    prefix="/tenants/{tenant_id}/billing/pricing-governance", tags=["billing-pricing"]
)

Client = Annotated[BillingClient, Depends(get_billing)]
PrecedenceName = Literal["warn", "latest_effective", "priority"]


class BillingPrecedenceOptionModel(BaseModel):
    value: str
    label: str


class BillingPricingSettingsModel(BaseModel):
    versions_need_approval: bool
    """Off for every organization until switched on: new versions apply when saved."""
    contract_precedence: str
    """warn (the default: overlapping contracts only warn), latest_effective or priority."""
    precedence_options: list[BillingPrecedenceOptionModel]
    import_columns: list[str]
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, found: PricingSettings) -> BillingPricingSettingsModel:
        return cls(
            versions_need_approval=found.versions_need_approval,
            contract_precedence=found.contract_precedence,
            precedence_options=[
                BillingPrecedenceOptionModel(value=p, label=PRECEDENCE_LABEL[p])
                for p in PRECEDENCES
            ],
            import_columns=list(LINE_COLUMNS),
            updated_at=found.updated_at,
            updated_by=found.updated_by,
        )


@router.get("/settings", **SEE)
async def get_billing_pricing_governance(client: Client) -> BillingPricingSettingsModel:
    return BillingPricingSettingsModel.of(await client.governance.settings(client.tenant_id))


class BillingApprovalSwitchBody(BaseModel):
    on: bool
    previewed: int | None = Field(default=None, ge=0)
    """The preview's count of recent versions. Needed to switch approval on."""


class BillingWaitingSourceModel(BaseModel):
    source: str
    versions: int


class BillingApprovalPreviewModel(BaseModel):
    turning_on: bool
    schedules: int
    recent_versions: int
    days: int
    by_source: list[BillingWaitingSourceModel]
    waiting_now: int
    notes: list[str]

    @classmethod
    def of(cls, found: ApprovalPreview) -> BillingApprovalPreviewModel:
        return cls(
            turning_on=found.turning_on,
            schedules=found.schedules,
            recent_versions=found.recent_versions,
            days=found.days,
            by_source=[
                BillingWaitingSourceModel(source=s.source, versions=s.versions)
                for s in found.by_source
            ],
            waiting_now=found.waiting_now,
            notes=list(found.notes),
        )


@router.post("/approval/preview", **SETTINGS)
async def preview_billing_fee_approval(
    body: BillingApprovalSwitchBody, client: Client
) -> BillingApprovalPreviewModel:
    found = await client.governance.approval_preview(client.tenant_id, on=body.on)
    return BillingApprovalPreviewModel.of(found)


@router.put("/approval", **SETTINGS)
async def set_billing_fee_approval(
    body: BillingApprovalSwitchBody, client: Client
) -> BillingPricingSettingsModel:
    saved = await client.governance.set_approval(
        client.tenant_id, client.user_id, on=body.on, previewed=body.previewed
    )
    return BillingPricingSettingsModel.of(saved)


class BillingWaitingVersionModel(BaseModel):
    schedule_id: UUID
    schedule_name: str
    payer_id: str
    version: BillingFeeVersionModel


class BillingWaitingVersionsResponse(BaseModel):
    versions: list[BillingWaitingVersionModel]


@router.get("/waiting", **SEE)
async def list_billing_waiting_fee_versions(client: Client) -> BillingWaitingVersionsResponse:
    found = await client.governance.waiting(client.tenant_id)
    return BillingWaitingVersionsResponse(
        versions=[
            BillingWaitingVersionModel(
                schedule_id=w.schedule.id,
                schedule_name=w.schedule.name,
                payer_id=w.schedule.payer_id,
                version=BillingFeeVersionModel.of(w.version),
            )
            for w in found
        ]
    )


class BillingFeeDecisionBody(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=500)
    """Needed to reject."""


@router.post("/schedules/{schedule_id}/versions/{number}/decision", **PRICING)
async def decide_billing_fee_version(
    schedule_id: UUID, number: int, body: BillingFeeDecisionBody, client: Client
) -> BillingFeeVersionModel:
    found = await client.governance.decide(
        client.tenant_id,
        client.user_id,
        schedule_id,
        number,
        approve=body.approve,
        note=body.note,
    )
    return BillingFeeVersionModel.of(found)


class BillingFeeRevertBody(BaseModel):
    effective_from: date | None = None
    note: str = Field(default="", max_length=500)


@router.post("/schedules/{schedule_id}/versions/{number}/revert", **PRICING)
async def revert_billing_fee_version(
    schedule_id: UUID, number: int, body: BillingFeeRevertBody, client: Client
) -> BillingFeeVersionResponse:
    """The earlier version's lines saved as the next version. Nothing is removed."""
    version, lines = await client.pricing.revert_to(
        client.tenant_id,
        client.user_id,
        schedule_id,
        number,
        effective_from=body.effective_from,
        note=body.note,
    )
    return BillingFeeVersionResponse(
        version=BillingFeeVersionModel.of(version),
        lines=[BillingFeeLineModel.of(line) for line in lines],
    )


# ---- contract precedence ----------------------------------------------------------------------


class BillingPrecedenceBody(BaseModel):
    contract_precedence: PrecedenceName


@router.put("/contract-precedence", **SETTINGS)
async def set_billing_contract_precedence(
    body: BillingPrecedenceBody, client: Client
) -> BillingPricingSettingsModel:
    saved = await client.governance.set_precedence(
        client.tenant_id, client.user_id, body.contract_precedence
    )
    return BillingPricingSettingsModel.of(saved)


class BillingGoverningResponse(BaseModel):
    day: date
    precedence: str
    in_force: list[BillingContractModel]
    governing: BillingContractModel | None
    conflict: bool
    """Two or more are in force and the precedence names none: shown as a warning."""
    why: str


@router.get("/governing-contract", **SEE)
async def billing_governing_contract(
    client: Client,
    payer_id: Annotated[str, Query(min_length=1, max_length=40)],
    day: date | None = None,
    plan_id: Annotated[str, Query(max_length=45)] = "",
    billing_entity_id: Annotated[str, Query(max_length=45)] = "",
    branch_id: UUID | None = None,
) -> BillingGoverningResponse:
    on = day or client.contracts.today()
    found = await client.governance.governing(
        client.tenant_id,
        payer_id=payer_id,
        day=on,
        plan_id=plan_id,
        billing_entity_id=billing_entity_id,
        branch_id=branch_id,
        sees_rates=await client.sees_rates(),
    )
    return BillingGoverningResponse(
        day=found.day,
        precedence=found.precedence,
        in_force=[BillingContractModel.of(c, on) for c in found.in_force],
        governing=BillingContractModel.of(found.governing, on) if found.governing else None,
        conflict=found.conflict,
        why=found.why,
    )


# ---- column maps -------------------------------------------------------------------------------


class BillingImportMapModel(BaseModel):
    id: UUID
    name: str
    columns: dict[str, str]
    """The file's column name -> the import column it fills (empty: left out)."""
    updated_at: datetime | None

    @classmethod
    def of(cls, found: ImportMap) -> BillingImportMapModel:
        return cls(
            id=found.id, name=found.name, columns=dict(found.columns), updated_at=found.updated_at
        )


class BillingImportMapsResponse(BaseModel):
    maps: list[BillingImportMapModel]
    import_columns: list[str]


class BillingImportMapBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    columns: dict[str, str] = Field(max_length=60)


@router.get("/import-maps", **SEE)
async def list_billing_import_maps(client: Client) -> BillingImportMapsResponse:
    found = await client.governance.maps(client.tenant_id)
    return BillingImportMapsResponse(
        maps=[BillingImportMapModel.of(m) for m in found], import_columns=list(LINE_COLUMNS)
    )


@router.post("/import-maps", status_code=201, **PRICING)
async def add_billing_import_map(
    body: BillingImportMapBody, client: Client
) -> BillingImportMapModel:
    saved = await client.governance.save_map(
        client.tenant_id, client.user_id, map_id=None, name=body.name, columns=body.columns
    )
    return BillingImportMapModel.of(saved)


@router.put("/import-maps/{map_id}", **PRICING)
async def change_billing_import_map(
    map_id: UUID, body: BillingImportMapBody, client: Client
) -> BillingImportMapModel:
    saved = await client.governance.save_map(
        client.tenant_id, client.user_id, map_id=map_id, name=body.name, columns=body.columns
    )
    return BillingImportMapModel.of(saved)
