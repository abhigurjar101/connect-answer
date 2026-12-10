"""Payer contracts, the billing readiness list and the claim routing matrix over HTTP
(t_0095).

Looking needs `billing.see`; a restricted contract's terms and document also need
`billing.contracts.rates`. Adding and changing contracts needs `billing.pricing.change`.
Importing or writing a draft of the routing matrix and the legacy label list need
`billing.settings.change`; a draft applies only once the organization's rule approver
approves it in the rule sets (`rules.approve`). The routing matrix is off until then.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import PRICING, SEE, SETTINGS
from connect.modules.billing.application.contracts import ContractView, Readiness
from connect.modules.billing.application.routing import MatrixVersion, RouteRecord, RouteSend
from connect.modules.billing.domain.contracts import ISSUE_LABEL, Contract
from connect.modules.billing.domain.routing import (
    OUTCOME_LABEL,
    ROUTE_LABEL,
    ROUTES,
    RouteDecision,
    RouteFacts,
    RouteLabel,
    RouteRow,
    RoutingPreview,
    clean_row,
    decide,
    route_of,
)
from connect.platform.common.time import utcnow

router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing-depth"])

Client = Annotated[BillingClient, Depends(get_billing)]
RouteName = Literal["clearinghouse", "portal", "paper_hcfa", "specialized_invoice", "manual_review"]


# ---- contracts --------------------------------------------------------------------------------


class BillingContractBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    payer_id: str = Field(min_length=1, max_length=40)
    """Ignored on a change or a new version: the payer stays."""
    effective_from: date
    effective_to: date | None = None
    plan_id: str = Field(default="", max_length=45)
    billing_entity_id: str = Field(default="", max_length=45)
    branch_id: UUID | None = None
    document_id: UUID | None = None
    fee_schedule_id: UUID | None = None
    restricted: bool = False
    terms: str = Field(default="", max_length=4000)
    notes: str = Field(default="", max_length=2000)
    active: bool = True
    priority: int | None = Field(default=None, ge=1, le=999)
    """Used only when the organization's contract precedence is `priority`: lowest wins."""

    def contract(self, tenant_id: UUID) -> Contract:
        now = utcnow()
        return Contract(
            id=UUID(int=0),
            tenant_id=tenant_id,
            family_id=UUID(int=0),
            version=1,
            payer_id=self.payer_id,
            name=self.name,
            effective_from=self.effective_from,
            created_at=now,
            updated_at=now,
            effective_to=self.effective_to,
            plan_id=self.plan_id,
            billing_entity_id=self.billing_entity_id,
            branch_id=self.branch_id,
            document_id=self.document_id,
            fee_schedule_id=self.fee_schedule_id,
            restricted=self.restricted,
            terms=self.terms,
            notes=self.notes,
            active=self.active,
            priority=self.priority,
        )


class BillingContractModel(BaseModel):
    id: UUID
    family_id: UUID
    version: int
    payer_id: str
    name: str
    effective_from: date
    effective_to: date | None
    state: str
    """upcoming, in_force, expired or inactive, today."""
    plan_id: str
    billing_entity_id: str
    branch_id: UUID | None
    document_id: UUID | None
    """Hidden (null) on a restricted contract for someone who may not see contract rates."""
    fee_schedule_id: UUID | None
    restricted: bool
    terms: str
    """Empty on a restricted contract for someone who may not see contract rates."""
    notes: str
    active: bool
    created_at: datetime
    updated_at: datetime
    priority: int | None = None

    @classmethod
    def of(cls, contract: Contract, today: date) -> BillingContractModel:
        return cls(
            id=contract.id,
            family_id=contract.family_id,
            version=contract.version,
            payer_id=contract.payer_id,
            name=contract.name,
            effective_from=contract.effective_from,
            effective_to=contract.effective_to,
            state=contract.state_on(today),
            plan_id=contract.plan_id,
            billing_entity_id=contract.billing_entity_id,
            branch_id=contract.branch_id,
            document_id=contract.document_id,
            fee_schedule_id=contract.fee_schedule_id,
            restricted=contract.restricted,
            terms=contract.terms,
            notes=contract.notes,
            active=contract.active,
            created_at=contract.created_at,
            updated_at=contract.updated_at,
            priority=contract.priority,
        )


class BillingContractsResponse(BaseModel):
    contracts: list[BillingContractModel]
    sees_rates: bool
    """Whether the person may see restricted contracts' terms and documents."""


class BillingContractResponse(BaseModel):
    contract: BillingContractModel
    overlaps: list[BillingContractModel] = Field(default_factory=list[BillingContractModel])
    """Other contracts for the same payer, plan, entity and branch whose dates overlap: a
    warning, never refused."""

    @classmethod
    def of(cls, view: ContractView, today: date) -> BillingContractResponse:
        return cls(
            contract=BillingContractModel.of(view.contract, today),
            overlaps=[BillingContractModel.of(c, today) for c in view.overlaps],
        )


@router.get("/contracts", **SEE)
async def list_billing_contracts(
    client: Client, payer_id: Annotated[str | None, Query(max_length=40)] = None
) -> BillingContractsResponse:
    sees = await client.sees_rates()
    found = await client.contracts.contracts(client.tenant_id, payer_id=payer_id, sees_rates=sees)
    today = client.contracts.today()
    return BillingContractsResponse(
        contracts=[BillingContractModel.of(c, today) for c in found], sees_rates=sees
    )


@router.post("/contracts", status_code=201, **PRICING)
async def add_billing_contract(
    body: BillingContractBody, client: Client
) -> BillingContractResponse:
    view = await client.contracts.add(
        client.tenant_id,
        client.user_id,
        body.contract(client.tenant_id),
        sees_rates=await client.sees_rates(),
    )
    return BillingContractResponse.of(view, client.contracts.today())


@router.get("/contracts/{contract_id}", **SEE)
async def get_billing_contract(contract_id: UUID, client: Client) -> BillingContractModel:
    found = await client.contracts.contract(
        client.tenant_id, contract_id, sees_rates=await client.sees_rates()
    )
    return BillingContractModel.of(found, client.contracts.today())


@router.put("/contracts/{contract_id}", **PRICING)
async def change_billing_contract(
    contract_id: UUID, body: BillingContractBody, client: Client
) -> BillingContractResponse:
    """A version's details corrected; its payer and number stay."""
    view = await client.contracts.change(
        client.tenant_id,
        client.user_id,
        contract_id,
        body.contract(client.tenant_id),
        sees_rates=await client.sees_rates(),
    )
    return BillingContractResponse.of(view, client.contracts.today())


@router.post("/contracts/{contract_id}/versions", status_code=201, **PRICING)
async def add_billing_contract_version(
    contract_id: UUID, body: BillingContractBody, client: Client
) -> BillingContractResponse:
    """A renegotiated contract: the next version of the same contract, with its own dates."""
    view = await client.contracts.new_version(
        client.tenant_id,
        client.user_id,
        contract_id,
        body.contract(client.tenant_id),
        sees_rates=await client.sees_rates(),
    )
    return BillingContractResponse.of(view, client.contracts.today())


# ---- readiness --------------------------------------------------------------------------------


class BillingReadinessIssueModel(BaseModel):
    kind: str
    """missing_contract, expired_contract, expiring_contract, unmapped_code,
    no_eligibility_route or no_claim_route."""
    label: str
    payer_id: str
    payer_name: str
    words: str
    severity: str
    code: str = ""
    contract_id: UUID | None = None
    blocker: bool = False
    """False: advice, nothing is stopped by it. True: a blocker backed by `source_ref`."""
    source_ref: str = ""
    """The record the issue is read from."""


class BillingReadinessResponse(BaseModel):
    day: date
    issues: list[BillingReadinessIssueModel]
    payers_checked: int
    orders_checked: int
    """How many open orders' codes were priced to find codes with no price."""
    kinds: dict[str, str] = Field(
        default_factory=lambda: {str(k): v for k, v in ISSUE_LABEL.items()}
    )

    @classmethod
    def of(cls, found: Readiness) -> BillingReadinessResponse:
        return cls(
            day=found.day,
            issues=[
                BillingReadinessIssueModel(
                    kind=i.kind,
                    label=i.label,
                    payer_id=i.payer_id,
                    payer_name=i.payer_name,
                    words=i.words,
                    severity=i.severity,
                    code=i.code,
                    contract_id=i.contract_id,
                    blocker=i.blocker,
                    source_ref=i.source_ref,
                )
                for i in found.issues
            ],
            payers_checked=found.payers_checked,
            orders_checked=found.orders_checked,
        )


@router.get("/readiness", **SEE)
async def get_billing_readiness(client: Client) -> BillingReadinessResponse:
    """Missing or expired contracts, codes ordered that no schedule prices, and payers with
    no eligibility route or no claim route. Read only: it never stops anything."""
    return BillingReadinessResponse.of(await client.contracts.readiness(client.tenant_id))


# ---- the routing matrix -----------------------------------------------------------------------


class BillingRouteRowModel(BaseModel):
    payer_id: str = Field(default="", max_length=80)
    plan: str = Field(default="", max_length=80)
    group: str = Field(default="", max_length=80)
    branch_id: str = Field(default="", max_length=80)
    order_type: str = Field(default="", max_length=80)
    effective_from: date | None = None
    effective_to: date | None = None
    route: RouteName
    status: Literal["active", "termed"] = "active"
    reason: str = Field(default="", max_length=500)
    destination: str = Field(default="", max_length=200)
    legacy_label: str = Field(default="", max_length=80)
    key: str = ""
    """The row's scope and first day (read only)."""

    def row(self) -> RouteRow:
        return clean_row(
            RouteRow(
                route=route_of(self.route),
                status=self.status,
                payer_id=self.payer_id,
                plan=self.plan,
                group=self.group,
                branch_id=self.branch_id,
                order_type=self.order_type,
                effective_from=self.effective_from,
                effective_to=self.effective_to,
                reason=self.reason,
                destination=self.destination,
                legacy_label=self.legacy_label,
            )
        )

    @classmethod
    def of(cls, row: RouteRow) -> BillingRouteRowModel:
        return cls(
            payer_id=row.payer_id,
            plan=row.plan,
            group=row.group,
            branch_id=row.branch_id,
            order_type=row.order_type,
            effective_from=row.effective_from,
            effective_to=row.effective_to,
            route=row.route,
            status=row.status,
            reason=row.reason,
            destination=row.destination,
            legacy_label=row.legacy_label,
            key=row.key,
        )


class BillingRoutingVersionModel(BaseModel):
    id: UUID
    """The rule set's id: approve a draft with the rule sets' approve route."""
    version: int
    state: str
    effective_from: date | None
    created_at: datetime
    approved_at: datetime | None
    note: str
    rows: list[BillingRouteRowModel]

    @classmethod
    def of(cls, found: MatrixVersion) -> BillingRoutingVersionModel:
        return cls(
            id=found.id,
            version=found.version,
            state=found.state,
            effective_from=found.effective_from,
            created_at=found.created_at,
            approved_at=found.approved_at,
            note=found.note,
            rows=[BillingRouteRowModel.of(r) for r in found.rows],
        )


class BillingRoutingResponse(BaseModel):
    on: bool
    """False while no approved version with rows is current: claims go as before."""
    current: BillingRoutingVersionModel | None
    versions: list[BillingRoutingVersionModel]
    """The newest versions first, drafts too (at most 20)."""
    routes: dict[str, str] = Field(
        default_factory=lambda: {str(k): v for k, v in ROUTE_LABEL.items()}
    )
    outcomes: dict[str, str] = Field(
        default_factory=lambda: {str(k): v for k, v in OUTCOME_LABEL.items()}
    )


@router.get("/routing", **SEE)
async def get_billing_routing(client: Client) -> BillingRoutingResponse:
    current = await client.routing.current(client.tenant_id)
    versions = (await client.routing.versions(client.tenant_id))[:20]
    return BillingRoutingResponse(
        on=bool(current is not None and current.rows),
        current=BillingRoutingVersionModel.of(current) if current is not None else None,
        versions=[BillingRoutingVersionModel.of(v) for v in versions],
    )


class BillingRoutingImportBody(BaseModel):
    text: str = Field(min_length=1, max_length=5_000_000)
    """The spreadsheet saved as CSV, with a header row (payer, plan, group, branch, order
    type, effective from, effective to, route, status, reason, destination, legacy label)."""
    merge: bool = True
    """True: rows replace or add to the newest draft's (else the current) rows. False: the
    file is the whole matrix."""
    effective_from: date | None = None
    note: str = Field(default="", max_length=500)


class BillingRoutingRowErrorModel(BaseModel):
    row: int
    problem: str


class BillingRoutingPreviewResponse(BaseModel):
    rows: list[BillingRouteRowModel]
    errors: list[BillingRoutingRowErrorModel]
    warnings: list[BillingRoutingRowErrorModel]
    """Rows that overlap with a different route: claims both fit will be held for review."""
    added: list[str]
    changed: list[str]
    removed: list[str]

    @classmethod
    def of(cls, found: RoutingPreview) -> BillingRoutingPreviewResponse:
        return cls(
            rows=[BillingRouteRowModel.of(r) for r in found.rows],
            errors=[
                BillingRoutingRowErrorModel(row=e.row, problem=e.problem) for e in found.errors
            ],
            warnings=[
                BillingRoutingRowErrorModel(row=e.row, problem=e.problem) for e in found.warnings
            ],
            added=list(found.added),
            changed=list(found.changed),
            removed=list(found.removed),
        )


@router.post("/routing/import-preview", **SETTINGS)
async def preview_billing_routing_import(
    body: BillingRoutingImportBody, client: Client
) -> BillingRoutingPreviewResponse:
    found = await client.routing.preview(client.tenant_id, body.text, merge=body.merge)
    return BillingRoutingPreviewResponse.of(found)


@router.post("/routing/import", status_code=201, **SETTINGS)
async def import_billing_routing(
    body: BillingRoutingImportBody, client: Client
) -> BillingRoutingVersionModel:
    """The spreadsheet saved as a new draft. It applies once the approver approves it."""
    found = await client.routing.import_rows(
        client.tenant_id,
        client.user_id,
        body.text,
        merge=body.merge,
        effective_from=body.effective_from,
        note=body.note,
    )
    return BillingRoutingVersionModel.of(found)


class BillingRoutingRowsBody(BaseModel):
    rows: list[BillingRouteRowModel] = Field(max_length=5000)
    effective_from: date | None = None
    note: str = Field(default="", max_length=500)


@router.put("/routing/rows", status_code=201, **SETTINGS)
async def save_billing_routing_rows(
    body: BillingRoutingRowsBody, client: Client
) -> BillingRoutingVersionModel:
    """Rows written on the screen saved as a new draft of the matrix."""
    found = await client.routing.save_rows(
        client.tenant_id,
        client.user_id,
        [r.row() for r in body.rows],
        effective_from=body.effective_from,
        note=body.note,
    )
    return BillingRoutingVersionModel.of(found)


class BillingRouteCheckBody(BaseModel):
    day: date
    """The date of service."""
    payer_id: str = Field(default="", max_length=80)
    plan: str = Field(default="", max_length=80)
    group: str = Field(default="", max_length=80)
    branch_id: str = Field(default="", max_length=80)
    order_type: str = Field(default="", max_length=80)
    version_id: UUID | None = None
    """A version to try (a draft, before approving it). None: the current one."""


class BillingRouteDecisionModel(BaseModel):
    outcome: str
    label: str
    route: str
    route_label: str
    needs_review: bool
    """Unknown, expired, conflicting or manual review: a claim like this is held for
    review once the matrix is on."""
    reason: str
    rows: list[BillingRouteRowModel]

    @classmethod
    def of(cls, found: RouteDecision) -> BillingRouteDecisionModel:
        return cls(
            outcome=found.outcome,
            label=found.label,
            route=found.route or "",
            route_label=ROUTE_LABEL[found.route] if found.route else "",
            needs_review=found.needs_review,
            reason=found.reason,
            rows=[BillingRouteRowModel.of(r) for r in found.rows],
        )


@router.post("/routing/check", **SEE)
async def check_billing_route(
    body: BillingRouteCheckBody, client: Client
) -> BillingRouteDecisionModel:
    """Which route a claim like this would take. Nothing is saved."""
    rows: tuple[RouteRow, ...] = ()
    if body.version_id is not None:
        found = next(
            (v for v in await client.routing.versions(client.tenant_id) if v.id == body.version_id),
            None,
        )
        rows = found.rows if found is not None else ()
    else:
        rows = await client.routing.current_rows(client.tenant_id, client.routing.today())
    facts = RouteFacts(
        day=body.day,
        payer_id=body.payer_id,
        plan=body.plan,
        group=body.group,
        branch_id=body.branch_id,
        order_type=body.order_type,
    )
    return BillingRouteDecisionModel.of(decide(rows, facts))


class BillingRouteLabelBody(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    """Ignored on a change: the label stays as written."""
    route: RouteName | None = None
    claim_status: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=500)
    confirmed: bool = False
    """A label maps to its route in an import only once confirmed."""

    def to_domain(self, tenant_id: UUID) -> RouteLabel:
        now = utcnow()
        return RouteLabel(
            id=UUID(int=0),
            tenant_id=tenant_id,
            label=self.label,
            created_at=now,
            updated_at=now,
            route=route_of(self.route) if self.route else None,
            claim_status=self.claim_status,
            note=self.note,
            confirmed=self.confirmed,
        )


class BillingRouteLabelModel(BaseModel):
    id: UUID | None
    """None for a starter label nobody has mapped yet."""
    label: str
    route: str
    claim_status: str
    note: str
    confirmed: bool
    confirmed_at: datetime | None
    confirmed_by: UUID | None

    @classmethod
    def of(cls, label: RouteLabel) -> BillingRouteLabelModel:
        return cls(
            id=label.id if label.id.int else None,
            label=label.label,
            route=label.route or "",
            claim_status=label.claim_status,
            note=label.note,
            confirmed=label.confirmed,
            confirmed_at=label.confirmed_at,
            confirmed_by=label.confirmed_by,
        )


class BillingRouteLabelsResponse(BaseModel):
    labels: list[BillingRouteLabelModel]
    routes: list[str] = Field(default_factory=lambda: list(ROUTES))


@router.get("/routing/labels", **SEE)
async def list_billing_route_labels(client: Client) -> BillingRouteLabelsResponse:
    found = await client.routing.labels(client.tenant_id)
    return BillingRouteLabelsResponse(labels=[BillingRouteLabelModel.of(x) for x in found])


@router.post("/routing/labels", status_code=201, **SETTINGS)
async def add_billing_route_label(
    body: BillingRouteLabelBody, client: Client
) -> BillingRouteLabelModel:
    saved = await client.routing.save_label(
        client.tenant_id, client.user_id, body.to_domain(client.tenant_id)
    )
    return BillingRouteLabelModel.of(saved)


@router.put("/routing/labels/{label_id}", **SETTINGS)
async def change_billing_route_label(
    label_id: UUID, body: BillingRouteLabelBody, client: Client
) -> BillingRouteLabelModel:
    saved = await client.routing.save_label(
        client.tenant_id, client.user_id, body.to_domain(client.tenant_id), label_id=label_id
    )
    return BillingRouteLabelModel.of(saved)


class BillingClaimRouteModel(BaseModel):
    id: UUID
    decided_at: datetime
    outcome: str
    label: str
    route: str
    rule_version: int | None
    row_keys: list[str]
    reason: str
    facts: dict[str, Any]
    required_fields: list[str] = Field(default_factory=list[str])
    """What the route needs filled before the claim goes out that way."""
    authorization_ref: str = ""
    idempotency_key: str = ""

    @classmethod
    def of(cls, record: RouteRecord) -> BillingClaimRouteModel:
        words = {str(k): v for k, v in OUTCOME_LABEL.items()}
        return cls(
            id=record.id,
            decided_at=record.decided_at,
            outcome=record.outcome,
            label=words.get(record.outcome, record.outcome),
            route=record.route,
            rule_version=record.rule_version,
            row_keys=list(record.row_keys),
            reason=record.reason,
            facts=dict(record.facts),
            required_fields=list(record.required_fields),
            authorization_ref=record.authorization_ref,
            idempotency_key=record.idempotency_key,
        )


class BillingClaimRouteSendModel(BaseModel):
    """The claim sent by its route: one per idempotency key, with its attempts."""

    id: UUID
    route: str
    how: str
    idempotency_key: str
    attempts: int
    retries: int
    first_at: datetime
    last_at: datetime
    required_fields: list[str]
    authorization_ref: str
    acknowledgement: str
    acknowledgement_note: str
    acknowledged_at: datetime | None

    @classmethod
    def of(cls, send: RouteSend) -> BillingClaimRouteSendModel:
        return cls(
            id=send.id,
            route=send.route,
            how=send.how,
            idempotency_key=send.idempotency_key,
            attempts=send.attempts,
            retries=send.retries,
            first_at=send.first_at,
            last_at=send.last_at,
            required_fields=list(send.required_fields),
            authorization_ref=send.authorization_ref,
            acknowledgement=send.acknowledgement,
            acknowledgement_note=send.acknowledgement_note,
            acknowledged_at=send.acknowledged_at,
        )


class BillingClaimRoutesResponse(BaseModel):
    routes: list[BillingClaimRouteModel]
    sends: list[BillingClaimRouteSendModel] = Field(
        default_factory=list[BillingClaimRouteSendModel]
    )
    """The claim sent by its route, newest first (wave 3)."""


@router.get("/claims/{claim_id}/routes", **SEE)
async def list_billing_claim_routes(claim_id: UUID, client: Client) -> BillingClaimRoutesResponse:
    """The claim's routing decisions, newest first, with the matrix version and row."""
    found = await client.routing.decisions(client.tenant_id, claim_id)
    sends = await client.routing.sends(client.tenant_id, claim_id)
    return BillingClaimRoutesResponse(
        routes=[BillingClaimRouteModel.of(r) for r in found],
        sends=[BillingClaimRouteSendModel.of(s) for s in sends],
    )
