"""Charges, rentals and claims over HTTP.

Looking needs `billing.see`; making charges and claims, changing a draft line, the scrub,
status moves, voiding, correcting and secondary claims need `billing.claims.change`;
sending a claim needs `billing.claims.submit`; the billing settings need
`billing.settings.change`. A claim's diagnoses are not in any list: they are on their own
route, for the people who work claims. Every route names the organization in the path;
a record of another organization is answered as not found. `legacy_id` is never returned;
nothing is deleted.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import CLAIMS, SEE, SETTINGS, SUBMIT
from connect.modules.billing.application.claims import ChargeRun, ClaimView
from connect.modules.billing.domain.claims import (
    BillingSettings,
    Charge,
    ChargeStatus,
    Claim,
    ClaimLine,
    ClaimMove,
    ClaimStatus,
    LedgerRow,
    Rental,
    RentalStatus,
    ScrubFinding,
    SubmitHow,
)
from connect.modules.billing.domain.scrub import REGISTRY

router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing-claims"])

Client = Annotated[BillingClient, Depends(get_billing)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


# ---- charges ------------------------------------------------------------------------------


class BillingChargeModel(BaseModel):
    id: UUID
    order_id: UUID
    order_item_id: UUID
    contact_id: UUID
    code: str
    modifiers: list[str]
    price_type: str
    units: int
    rental_month: int | None
    service_from: date
    service_to: date
    amount_cents: int
    allowed_cents: int | None
    currency: str
    party: str
    """insurance, or patient for self pay."""
    status: str
    authorization_required: bool | None
    schedule_id: UUID | None
    price_reason: str
    void_reason: str
    created_at: datetime
    by_module: str
    source: str

    @classmethod
    def of(cls, charge: Charge) -> BillingChargeModel:
        return cls(
            id=charge.id,
            order_id=charge.order_id,
            order_item_id=charge.order_item_id,
            contact_id=charge.contact_id,
            code=charge.code,
            modifiers=list(charge.modifiers),
            price_type=charge.price_type,
            units=charge.units,
            rental_month=charge.rental_month,
            service_from=charge.service_from,
            service_to=charge.service_to,
            amount_cents=charge.amount_cents,
            allowed_cents=charge.allowed_cents,
            currency=charge.currency,
            party=charge.party,
            status=charge.status,
            authorization_required=charge.authorization_required,
            schedule_id=charge.schedule_id,
            price_reason=charge.price_reason,
            void_reason=charge.void_reason,
            created_at=charge.created_at,
            by_module=charge.by_module,
            source=charge.source,
        )


class BillingChargesResponse(BaseModel):
    charges: list[BillingChargeModel]
    total: int


class BillingSkippedModel(BaseModel):
    item_id: UUID
    code: str
    reason: str


class BillingChargeRunResponse(BaseModel):
    made: list[BillingChargeModel]
    skipped: list[BillingSkippedModel]

    @classmethod
    def of(cls, run: ChargeRun) -> BillingChargeRunResponse:
        return cls(
            made=[BillingChargeModel.of(c) for c in run.made],
            skipped=[
                BillingSkippedModel(item_id=s.item_id, code=s.code, reason=s.reason)
                for s in run.skipped
            ],
        )


class BillingReasonBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/charges/orders/{order_id}", **CLAIMS)
async def charge_billing_order(order_id: UUID, client: Client) -> BillingChargeRunResponse:
    run = await client.claims.charge_order(client.tenant_id, order_id, by=client.user_id)
    return BillingChargeRunResponse.of(run)


@router.get("/charges", **SEE)
async def list_billing_charges(
    client: Client,
    order_id: UUID | None = None,
    contact_id: UUID | None = None,
    status: ChargeStatus | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingChargesResponse:
    found, total = await client.claims.charges(
        client.tenant_id,
        order_id=order_id,
        contact_id=contact_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return BillingChargesResponse(charges=[BillingChargeModel.of(c) for c in found], total=total)


@router.post("/charges/{charge_id}/void", **CLAIMS)
async def void_billing_charge(
    charge_id: UUID, body: BillingReasonBody, client: Client
) -> BillingChargeModel:
    charge = await client.claims.void_charge(
        client.tenant_id, client.user_id, charge_id, body.reason
    )
    return BillingChargeModel.of(charge)


# ---- rentals ------------------------------------------------------------------------------


class BillingRentalModel(BaseModel):
    id: UUID
    order_id: UUID
    order_item_id: UUID
    contact_id: UUID
    code: str
    starts_on: date
    cap_months: int
    months_charged: int
    status: str
    ends_on: date | None
    end_reason: str

    @classmethod
    def of(cls, rental: Rental) -> BillingRentalModel:
        return cls(
            id=rental.id,
            order_id=rental.order_id,
            order_item_id=rental.order_item_id,
            contact_id=rental.contact_id,
            code=rental.code,
            starts_on=rental.starts_on,
            cap_months=rental.cap_months,
            months_charged=rental.months_charged,
            status=rental.status,
            ends_on=rental.ends_on,
            end_reason=rental.end_reason,
        )


class BillingRentalsResponse(BaseModel):
    rentals: list[BillingRentalModel]
    total: int


class BillingRentalEndBody(BaseModel):
    ends_on: date
    reason: str = Field(min_length=1, max_length=500)


@router.get("/rentals", **SEE)
async def list_billing_rentals(
    client: Client,
    order_id: UUID | None = None,
    status: RentalStatus | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingRentalsResponse:
    found, total = await client.claims.rentals(
        client.tenant_id, order_id=order_id, status=status, limit=limit, offset=offset
    )
    return BillingRentalsResponse(rentals=[BillingRentalModel.of(r) for r in found], total=total)


@router.post("/rentals/{rental_id}/end", **CLAIMS)
async def end_billing_rental(
    rental_id: UUID, body: BillingRentalEndBody, client: Client
) -> BillingRentalModel:
    rental = await client.claims.end_rental(
        client.tenant_id, client.user_id, rental_id, ends_on=body.ends_on, reason=body.reason
    )
    return BillingRentalModel.of(rental)


# ---- claims -------------------------------------------------------------------------------


class BillingFindingModel(BaseModel):
    key: str
    label: str
    severity: str
    detail: str
    line: int | None

    @classmethod
    def of(cls, finding: ScrubFinding) -> BillingFindingModel:
        return cls(
            key=finding.key,
            label=finding.label,
            severity=finding.severity,
            detail=finding.detail,
            line=finding.line,
        )


class BillingClaimModel(BaseModel):
    id: UUID
    number: str
    contact_id: UUID
    order_id: UUID
    status: str
    level: str
    """P primary, S secondary, T tertiary, W worker's comp."""
    payer_id: str
    policy_id: UUID | None
    frequency: str
    billing_branch_id: UUID | None
    billing_name: str
    billing_npi: str
    prescriber_name: str
    prescriber_npi: str
    total_cents: int
    currency: str
    original_claim_id: UUID | None
    primary_claim_id: UUID | None
    status_changed_at: datetime | None
    submitted_at: datetime | None
    submitted_how: str | None
    queued_at: datetime | None
    payer_claim_number: str
    scrubbed_at: datetime | None
    findings: list[BillingFindingModel]
    created_at: datetime
    by_module: str
    source: str
    updated_at: datetime | None = None
    created_by: UUID | None = None
    submitted_by: UUID | None = None
    referring_name: str = ""
    referring_npi: str = ""
    """The referring provider, copied from the order (wave 3)."""
    contract_id: UUID | None = None
    """The payer contract the order is under (wave 3)."""

    @classmethod
    def of(cls, claim: Claim) -> BillingClaimModel:
        return cls(
            id=claim.id,
            number=claim.number,
            contact_id=claim.contact_id,
            order_id=claim.order_id,
            status=claim.status,
            level=claim.level,
            payer_id=claim.payer_id,
            policy_id=claim.policy_id,
            frequency=claim.frequency,
            billing_branch_id=claim.billing_branch_id,
            billing_name=claim.billing_name,
            billing_npi=claim.billing_npi,
            prescriber_name=claim.prescriber_name,
            prescriber_npi=claim.prescriber_npi,
            total_cents=claim.total_cents,
            currency=claim.currency,
            original_claim_id=claim.original_claim_id,
            primary_claim_id=claim.primary_claim_id,
            status_changed_at=claim.status_changed_at,
            submitted_at=claim.submitted_at,
            submitted_how=claim.submitted_how,
            queued_at=claim.queued_at,
            payer_claim_number=claim.payer_claim_number,
            scrubbed_at=claim.scrubbed_at,
            findings=[BillingFindingModel.of(f) for f in claim.findings],
            created_at=claim.created_at,
            by_module=claim.by_module,
            source=claim.source,
            updated_at=claim.updated_at,
            created_by=claim.created_by,
            submitted_by=claim.submitted_by,
            referring_name=claim.referring_name,
            referring_npi=claim.referring_npi,
            contract_id=claim.contract_id,
        )


class BillingClaimLineModel(BaseModel):
    id: UUID
    number: int
    charge_id: UUID
    code: str
    modifiers: list[str]
    units: int
    service_from: date
    service_to: date
    rental_month: int | None
    amount_cents: int
    authorization_id: UUID | None
    authorization_number: str
    diagnosis_pointers: list[int]
    units_used: bool

    @classmethod
    def of(cls, line: ClaimLine) -> BillingClaimLineModel:
        return cls(
            id=line.id,
            number=line.number,
            charge_id=line.charge_id,
            code=line.code,
            modifiers=list(line.modifiers),
            units=line.units,
            service_from=line.service_from,
            service_to=line.service_to,
            rental_month=line.rental_month,
            amount_cents=line.amount_cents,
            authorization_id=line.authorization_id,
            authorization_number=line.authorization_number,
            diagnosis_pointers=list(line.diagnosis_pointers),
            units_used=line.units_used,
        )


class BillingClaimResponse(BaseModel):
    claim: BillingClaimModel
    lines: list[BillingClaimLineModel]
    balance_cents: int
    """What is still owed on the claim: the sum of its ledger rows."""

    @classmethod
    def of(cls, view: ClaimView) -> BillingClaimResponse:
        return cls(
            claim=BillingClaimModel.of(view.claim),
            lines=[BillingClaimLineModel.of(line) for line in view.lines],
            balance_cents=view.balance_cents,
        )


class BillingClaimsResponse(BaseModel):
    claims: list[BillingClaimModel]
    """Newest first."""
    total: int


class BillingClaimsMadeResponse(BaseModel):
    claims: list[BillingClaimModel]


class BillingClaimLineBody(BaseModel):
    modifiers: list[str] = Field(default_factory=list[str], max_length=4)
    diagnosis_pointers: list[int] = Field(default_factory=list[int], max_length=4)
    authorization_id: UUID | None = None
    authorization_number: str = Field(default="", max_length=50)


class BillingReadyResponse(BaseModel):
    moved: bool
    """False when an error stopped it: the findings say why."""
    findings: list[BillingFindingModel]
    claim: BillingClaimResponse


class BillingScrubResponse(BaseModel):
    findings: list[BillingFindingModel]


class BillingSubmitBody(BaseModel):
    how: SubmitHow


class BillingStatusBody(BaseModel):
    to: ClaimStatus
    reason: str = Field(default="", max_length=500)


class BillingVoidResponse(BaseModel):
    claim: BillingClaimResponse
    void_claim: BillingClaimResponse | None
    """The void claim to send, when the payer had the claim."""


class BillingClaimMoveModel(BaseModel):
    from_status: str | None
    to_status: str
    at: datetime
    by_user: UUID | None
    by_module: str
    reason: str

    @classmethod
    def of(cls, move: ClaimMove) -> BillingClaimMoveModel:
        return cls(
            from_status=move.from_status,
            to_status=move.to_status,
            at=move.at,
            by_user=move.by_user,
            by_module=move.by_module,
            reason=move.reason,
        )


class BillingClaimHistoryResponse(BaseModel):
    moves: list[BillingClaimMoveModel]
    """Oldest first."""


class BillingClaimMedicalResponse(BaseModel):
    diagnoses: list[str]
    """In the order the lines point to them (1 is the first)."""


class BillingLedgerRowModel(BaseModel):
    id: UUID
    posting_id: UUID
    at: datetime
    kind: str
    party: str
    charge_id: UUID | None
    """None for a patient's payment kept on account, or a refund."""
    claim_id: UUID | None
    claim_line_id: UUID | None
    amount_cents: int
    currency: str
    reverses_id: UUID | None
    group_code: str
    reason_code: str
    note: str
    remittance_id: UUID | None = None
    """The remittance (ERL or paper EOB) the payer's money or adjustment came on."""
    payment_id: UUID | None = None

    @classmethod
    def of(cls, row: LedgerRow) -> BillingLedgerRowModel:
        return cls(
            id=row.id,
            posting_id=row.posting_id,
            at=row.at,
            kind=row.kind,
            party=row.party,
            charge_id=row.charge_id,
            claim_id=row.claim_id,
            claim_line_id=row.claim_line_id,
            amount_cents=row.amount_cents,
            currency=row.currency,
            reverses_id=row.reverses_id,
            group_code=row.group_code,
            reason_code=row.reason_code,
            note=row.note,
            remittance_id=row.remittance_id,
            payment_id=row.payment_id,
        )


class BillingLedgerResponse(BaseModel):
    rows: list[BillingLedgerRowModel]
    """In the order written."""
    balance_cents: int


@router.post("/claims/orders/{order_id}", **CLAIMS)
async def create_billing_claims(order_id: UUID, client: Client) -> BillingClaimsMadeResponse:
    made = await client.claims.create_claims(client.tenant_id, order_id, by=client.user_id)
    return BillingClaimsMadeResponse(claims=[BillingClaimModel.of(c) for c in made])


@router.get("/claims", **SEE)
async def list_billing_claims(
    client: Client,
    status: ClaimStatus | None = None,
    contact_id: UUID | None = None,
    order_id: UUID | None = None,
    payer_id: Annotated[str | None, Query(max_length=40)] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> BillingClaimsResponse:
    found, total = await client.claims.claims(
        client.tenant_id,
        status=status,
        contact_id=contact_id,
        order_id=order_id,
        payer_id=payer_id,
        limit=limit,
        offset=offset,
    )
    return BillingClaimsResponse(claims=[BillingClaimModel.of(c) for c in found], total=total)


@router.get("/claims/{claim_id}", **SEE)
async def get_billing_claim(claim_id: UUID, client: Client) -> BillingClaimResponse:
    return BillingClaimResponse.of(await client.claims.view(client.tenant_id, claim_id))


@router.get("/claims/{claim_id}/medical", **CLAIMS)
async def get_billing_claim_medical(claim_id: UUID, client: Client) -> BillingClaimMedicalResponse:
    view = await client.claims.view(client.tenant_id, claim_id)
    return BillingClaimMedicalResponse(diagnoses=list(view.claim.diagnoses))


@router.get("/claims/{claim_id}/history", **SEE)
async def get_billing_claim_history(claim_id: UUID, client: Client) -> BillingClaimHistoryResponse:
    moves = await client.claims.history(client.tenant_id, claim_id)
    return BillingClaimHistoryResponse(moves=[BillingClaimMoveModel.of(m) for m in moves])


@router.get("/claims/{claim_id}/ledger", **SEE)
async def get_billing_claim_ledger(claim_id: UUID, client: Client) -> BillingLedgerResponse:
    view = await client.claims.view(client.tenant_id, claim_id)
    rows = await client.claims.ledger(client.tenant_id, claim_id=claim_id)
    return BillingLedgerResponse(
        rows=[BillingLedgerRowModel.of(r) for r in rows], balance_cents=view.balance_cents
    )


@router.put("/claims/{claim_id}/lines/{line_id}", **CLAIMS)
async def change_billing_claim_line(
    claim_id: UUID, line_id: UUID, body: BillingClaimLineBody, client: Client
) -> BillingClaimResponse:
    view = await client.claims.change_line(
        client.tenant_id,
        client.user_id,
        claim_id,
        line_id,
        modifiers=body.modifiers,
        diagnosis_pointers=body.diagnosis_pointers,
        authorization_id=body.authorization_id,
        authorization_number=body.authorization_number,
    )
    return BillingClaimResponse.of(view)


@router.post("/claims/{claim_id}/scrub", **CLAIMS)
async def scrub_billing_claim(claim_id: UUID, client: Client) -> BillingScrubResponse:
    findings = await client.claims.scrub(client.tenant_id, claim_id)
    return BillingScrubResponse(findings=[BillingFindingModel.of(f) for f in findings])


@router.post("/claims/{claim_id}/ready", **CLAIMS)
async def ready_billing_claim(claim_id: UUID, client: Client) -> BillingReadyResponse:
    result = await client.claims.mark_ready(client.tenant_id, client.user_id, claim_id)
    return BillingReadyResponse(
        moved=result.moved,
        findings=[BillingFindingModel.of(f) for f in result.findings],
        claim=BillingClaimResponse.of(result.view),
    )


@router.post("/claims/{claim_id}/submit", **SUBMIT)
async def submit_billing_claim(
    claim_id: UUID, body: BillingSubmitBody, client: Client
) -> BillingClaimResponse:
    view = await client.claims.submit(client.tenant_id, client.user_id, claim_id, how=body.how)
    return BillingClaimResponse.of(view)


@router.post("/claims/{claim_id}/status", **CLAIMS)
async def move_billing_claim(
    claim_id: UUID, body: BillingStatusBody, client: Client
) -> BillingClaimResponse:
    view = await client.claims.move(
        client.tenant_id, client.user_id, claim_id, body.to, reason=body.reason
    )
    return BillingClaimResponse.of(view)


@router.post("/claims/{claim_id}/void", **CLAIMS)
async def void_billing_claim(
    claim_id: UUID, body: BillingReasonBody, client: Client
) -> BillingVoidResponse:
    claim, notice = await client.claims.void(
        client.tenant_id, client.user_id, claim_id, reason=body.reason
    )
    return BillingVoidResponse(
        claim=BillingClaimResponse.of(claim),
        void_claim=BillingClaimResponse.of(notice) if notice else None,
    )


@router.post("/claims/{claim_id}/correct", **CLAIMS)
async def correct_billing_claim(
    claim_id: UUID, body: BillingReasonBody, client: Client
) -> BillingClaimResponse:
    view = await client.claims.correct(
        client.tenant_id, client.user_id, claim_id, reason=body.reason
    )
    return BillingClaimResponse.of(view)


@router.post("/claims/{claim_id}/secondary", **CLAIMS)
async def add_billing_secondary_claim(claim_id: UUID, client: Client) -> BillingClaimResponse:
    view = await client.claims.create_secondary(client.tenant_id, client.user_id, claim_id)
    return BillingClaimResponse.of(view)


# ---- settings and checks -----------------------------------------------------------------


class BillingSettingsModel(BaseModel):
    rental_cap_months: int = Field(ge=0, le=99)
    """0: no cap."""
    scrub_checks: dict[str, str] = Field(default_factory=dict[str, str])
    """Per check key: error, warning or off. A check left out keeps its own severity."""
    scrub_words: dict[str, str] | None = None
    """Per check key: the organization's own wording, shown on a finding. Left out (null)
    keeps the wording as it is; an empty wording goes back to the built-in label."""

    @classmethod
    def of(cls, settings: BillingSettings) -> BillingSettingsModel:
        return cls(
            rental_cap_months=settings.rental_cap_months,
            scrub_checks=dict(settings.scrub),
            scrub_words=dict(settings.scrub_words),
        )


class BillingCheckModel(BaseModel):
    key: str
    label: str
    severity: str


class BillingChecksResponse(BaseModel):
    checks: list[BillingCheckModel]


@router.get("/settings", **SEE)
async def get_billing_settings(client: Client) -> BillingSettingsModel:
    return BillingSettingsModel.of(await client.claims.settings(client.tenant_id))


@router.put("/settings", **SETTINGS)
async def save_billing_settings(body: BillingSettingsModel, client: Client) -> BillingSettingsModel:
    saved = await client.claims.save_settings(
        client.tenant_id,
        client.user_id,
        rental_cap_months=body.rental_cap_months,
        scrub_checks=body.scrub_checks,
        scrub_words=body.scrub_words,
    )
    return BillingSettingsModel.of(saved)


@router.get("/scrub-checks", **SEE)
async def list_billing_scrub_checks(client: Client) -> BillingChecksResponse:
    return BillingChecksResponse(
        checks=[BillingCheckModel(key=c.key, label=c.label, severity=c.severity) for c in REGISTRY]
    )
