"""Order entry over HTTP (wave 3, builder H1): the organization's order entry switches with
their preview, an order's clinical reviews and supplier disclosures, and the payer
contract linked to an order.

Looking needs `orders.see`. The switches change existing behavior: previewing and saving
them needs `rules.approve` (the organization's rule approver), and switching one on is
saved only after its preview; every change is audited. A disclosure, a withdrawal and the
contract need `orders.change`; a clinical review needs `orders.medical.change`. Every route
names the organization in the path, the signed-in person must belong to it, and an order
of another organization is answered as not found.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.orders.api.dependencies import OrdersClient, get_orders
from connect.modules.orders.api.permissions import CHANGE, MEDICAL_CHANGE, SEE
from connect.modules.orders.api.routes import StoredOrderModel
from connect.modules.orders.application.entry import OrderEntryService
from connect.modules.orders.domain.entry import (
    Attestation,
    EntrySwitches,
    SwitchPreview,
)
from connect.platform.auth.permissions import needs
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.security.catalog import RULES_APPROVE, Level

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["orders"])

Client = Annotated[OrdersClient, Depends(get_orders)]
APPROVE = needs(RULES_APPROVE, Level.WRITE)


def _entry(client: OrdersClient) -> OrderEntryService:
    if client.entry is None:
        raise ServiceUnavailableError("order entry is not configured")
    return client.entry


class OrderEntrySwitchesModel(BaseModel):
    intake_validation: bool
    """Orders Intake (or another employee) makes are validated as a person's are."""
    value_approval: bool
    """An order at or above `approval_cents` waits for a manager's approval."""
    approval_cents: int | None
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, switches: EntrySwitches) -> OrderEntrySwitchesModel:
        return cls(
            intake_validation=switches.intake_validation,
            value_approval=switches.value_approval,
            approval_cents=switches.approval_cents,
            updated_at=switches.updated_at,
            updated_by=switches.updated_by,
        )


class OrderEntrySwitchesBody(BaseModel):
    intake_validation: bool = False
    value_approval: bool = False
    approval_cents: int | None = Field(default=None, ge=1, le=100_000_000)

    def switches(self, tenant_id: UUID) -> EntrySwitches:
        return EntrySwitches(
            tenant_id=tenant_id,
            intake_validation=self.intake_validation,
            value_approval=self.value_approval,
            approval_cents=self.approval_cents,
        )


class OrderEntrySwitchesSaveBody(OrderEntrySwitchesBody):
    previewed: int | None = Field(default=None, ge=0)
    """How many orders the preview showed. Needed to switch one on."""


class OrderEntryPreviewModel(BaseModel):
    intake_refused: list[str]
    """Numbers of open orders an employee made that would have been refused."""
    value_pending: list[str]
    """Numbers of open orders at or above the amount with no approval."""
    scanned: int
    notes: list[str]
    affected: int

    @classmethod
    def of(cls, preview: SwitchPreview) -> OrderEntryPreviewModel:
        return cls(
            intake_refused=list(preview.intake_refused),
            value_pending=list(preview.value_pending),
            scanned=preview.scanned,
            notes=list(preview.notes),
            affected=len(preview.intake_refused) + len(preview.value_pending),
        )


@router.get("/order-entry/switches", **SEE)
async def get_order_entry_switches(client: Client) -> OrderEntrySwitchesModel:
    """The organization's order entry switches: every one off until switched on."""
    return OrderEntrySwitchesModel.of(await _entry(client).switches(client.tenant_id))


@router.post("/order-entry/switches/preview", **APPROVE)
async def preview_order_entry_switches(
    body: OrderEntrySwitchesBody, client: Client
) -> OrderEntryPreviewModel:
    """What switching on would change, read from the open orders. Nothing is changed."""
    preview = await _entry(client).preview(client.tenant_id, body.switches(client.tenant_id))
    return OrderEntryPreviewModel.of(preview)


@router.put("/order-entry/switches", **APPROVE)
async def save_order_entry_switches(
    body: OrderEntrySwitchesSaveBody, client: Client
) -> OrderEntrySwitchesModel:
    """Save the switches; switching one on needs its preview first. Audited."""
    saved = await _entry(client).save(
        client.tenant_id,
        client.user_id,
        body.switches(client.tenant_id),
        previewed=body.previewed,
    )
    return OrderEntrySwitchesModel.of(saved)


class OrderAttestationModel(BaseModel):
    id: UUID
    kind: str
    """clinical_review or disclosure."""
    code: str
    """For a disclosure its code; for a clinical review first or second."""
    by: UUID
    at: datetime
    note: str
    withdrawn_at: datetime | None
    withdrawn_by: UUID | None

    @classmethod
    def of(cls, a: Attestation) -> OrderAttestationModel:
        return cls(
            id=a.id,
            kind=a.kind,
            code=a.code,
            by=a.by,
            at=a.at,
            note=a.note,
            withdrawn_at=a.withdrawn_at,
            withdrawn_by=a.withdrawn_by,
        )


class OrderDisclosureOptionModel(BaseModel):
    code: str
    label: str


class OrderAttestationsModel(BaseModel):
    order_id: UUID
    attestations: list[OrderAttestationModel]
    disclosures: list[OrderDisclosureOptionModel]
    """The starter disclosures: a draft until the organization reviews them."""
    needs_review: bool

    @classmethod
    def of(
        cls, order_id: UUID, found: list[Attestation], entry: OrderEntryService
    ) -> OrderAttestationsModel:
        return cls(
            order_id=order_id,
            attestations=[OrderAttestationModel.of(a) for a in found],
            disclosures=[
                OrderDisclosureOptionModel(code=c, label=label)
                for c, label in entry.disclosures().items()
            ],
            needs_review=not entry.starter_reviewed(),
        )


class OrderClinicalReviewBody(BaseModel):
    note: str = Field(default="", max_length=500)


class OrderDisclosureBody(BaseModel):
    code: str = Field(min_length=2, max_length=40)
    note: str = Field(default="", max_length=500)


@router.get("/orders/{order_id}/attestations", **SEE)
async def list_order_attestations(order_id: UUID, client: Client) -> OrderAttestationsModel:
    """The order's clinical reviews and disclosures, withdrawn ones included."""
    entry = _entry(client)
    found = await entry.attestations(client.tenant_id, order_id)
    return OrderAttestationsModel.of(order_id, found, entry)


@router.post("/orders/{order_id}/clinical-reviews", **MEDICAL_CHANGE)
async def add_order_clinical_review(
    order_id: UUID, body: OrderClinicalReviewBody, client: Client
) -> OrderAttestationsModel:
    """Record a clinical review: the first, or the second by another person."""
    entry = _entry(client)
    await entry.attest(
        client.tenant_id, order_id, client.user_id, "clinical_review", note=body.note
    )
    return OrderAttestationsModel.of(
        order_id, await entry.attestations(client.tenant_id, order_id), entry
    )


@router.post("/orders/{order_id}/disclosures", **CHANGE)
async def add_order_disclosure(
    order_id: UUID, body: OrderDisclosureBody, client: Client
) -> OrderAttestationsModel:
    """Record a supplier disclosure as given to the patient."""
    entry = _entry(client)
    await entry.attest(
        client.tenant_id, order_id, client.user_id, "disclosure", code=body.code, note=body.note
    )
    return OrderAttestationsModel.of(
        order_id, await entry.attestations(client.tenant_id, order_id), entry
    )


@router.post("/orders/{order_id}/attestations/{attestation_id}/withdraw", **CHANGE)
async def withdraw_order_attestation(
    order_id: UUID, attestation_id: UUID, client: Client
) -> OrderAttestationsModel:
    """Take back a review or disclosure recorded by mistake. It stays, marked withdrawn."""
    entry = _entry(client)
    found = await entry.withdraw(client.tenant_id, order_id, attestation_id, client.user_id)
    return OrderAttestationsModel.of(order_id, found, entry)


class OrderContractModel(BaseModel):
    order_id: UUID
    contract_id: UUID | None
    """The contract linked to the order."""
    candidate_id: UUID | None
    candidate_name: str
    """The contract with the order's primary payer in force today, when one is."""


class OrderContractBody(BaseModel):
    contract_id: UUID | None = None
    """None unlinks."""


@router.get("/orders/{order_id}/contract", **SEE)
async def get_order_contract(order_id: UUID, client: Client) -> OrderContractModel:
    """The contract linked to the order and the one in force it could be linked to."""
    entry = _entry(client)
    order = await client.orders.existing(client.tenant_id, order_id)
    found = await entry.contract_candidate(client.tenant_id, order_id)
    return OrderContractModel(
        order_id=order_id,
        contract_id=order.contract_id,
        candidate_id=found[0] if found else None,
        candidate_name=found[1] if found else "",
    )


@router.put("/orders/{order_id}/contract", **CHANGE)
async def link_order_contract(
    order_id: UUID, body: OrderContractBody, client: Client
) -> StoredOrderModel:
    """Link the payer's contract in force to the order (a claim made afterwards carries
    it), or unlink it."""
    saved = await _entry(client).link_contract(
        client.tenant_id, order_id, client.user_id, body.contract_id
    )
    return StoredOrderModel.of(saved)
