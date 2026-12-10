"""Billing's safety switches (wave 3, t_0103): read them, preview what one would change,
and switch one. Switching one on needs the preview's count; every change is written to the
organization's audit log. Seeing them needs billing's own read permission; previewing and
switching need the billing settings permission, like billing's other options."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import SEE, SETTINGS
from connect.modules.billing.domain.switches import (
    SWITCH_LABEL,
    SWITCH_NAMES,
    BillingSwitches,
    SwitchName,
    SwitchPreview,
)

router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing-switches"])

Client = Annotated[BillingClient, Depends(get_billing)]


class BillingSwitchModel(BaseModel):
    name: SwitchName
    label: str
    on: bool


class BillingSwitchesModel(BaseModel):
    switches: list[BillingSwitchModel]
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, found: BillingSwitches) -> BillingSwitchesModel:
        return cls(
            switches=[
                BillingSwitchModel(name=name, label=SWITCH_LABEL[name], on=found.on(name))
                for name in SWITCH_NAMES
            ],
            updated_at=found.updated_at,
            updated_by=found.updated_by,
        )


class BillingSwitchAffectedModel(BaseModel):
    record_type: str
    record_id: UUID
    label: str
    reason: str


class BillingSwitchPreviewModel(BaseModel):
    name: SwitchName
    effect: str
    affected: list[BillingSwitchAffectedModel]
    count: int
    """What `previewed` must say to switch it on."""
    scanned: int
    limited: bool

    @classmethod
    def of(cls, found: SwitchPreview) -> BillingSwitchPreviewModel:
        return cls(
            name=found.name,
            effect=found.effect,
            affected=[
                BillingSwitchAffectedModel(
                    record_type=a.record_type, record_id=a.record_id, label=a.label, reason=a.reason
                )
                for a in found.affected
            ],
            count=len(found.affected),
            scanned=found.scanned,
            limited=found.limited,
        )


class BillingSwitchBody(BaseModel):
    on: bool
    previewed: int | None = Field(default=None, ge=0)
    """How many records the preview said would change. Needed to switch one on."""


@router.get("/switches", **SEE)
async def get_billing_switches(client: Client) -> BillingSwitchesModel:
    return BillingSwitchesModel.of(await client.switches.switches(client.tenant_id))


@router.post("/switches/{name}/preview", **SETTINGS)
async def preview_billing_switch(name: SwitchName, client: Client) -> BillingSwitchPreviewModel:
    """What switching it on would change now. Reads only."""
    return BillingSwitchPreviewModel.of(await client.switches.preview(client.tenant_id, name))


@router.put("/switches/{name}", **SETTINGS)
async def save_billing_switch(
    name: SwitchName, body: BillingSwitchBody, client: Client
) -> BillingSwitchesModel:
    """Switch it on (with the preview's count) or off; written to the audit log."""
    saved = await client.switches.set(
        client.tenant_id, client.user_id, name, body.on, previewed=body.previewed
    )
    return BillingSwitchesModel.of(saved)
