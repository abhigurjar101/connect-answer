"""Claim line narratives and modifier proposals over HTTP (workstream 15, release C).

Looking needs `billing.see`. Recording an order's facts and accepting or setting aside a
proposal need `billing.claims.change`. Switching the organization's mode and adding the
starter rules need `billing.settings.change`. A template or a modifier rule applies only once
the organization's rule approver approves its version under Rules (`rules.approve`).

Off by default: nothing is proposed or checked, and every claim is sent as before.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import CLAIMS, SEE, SETTINGS
from connect.modules.billing.application.coding import (
    CodingSettings,
    CodingView,
    LinePreview,
    ModePreview,
    Proposal,
    RuleVersion,
)
from connect.modules.billing.domain.coding import (
    BASE_SOURCE_LABEL,
    MAX_NOTE,
    MODE_LABEL,
    MODIFIER_RULES,
    NARRATIVE_RULES,
    PLACEHOLDERS,
    SITUATION_LABEL,
    TRI_FACT_LABEL,
    CodingFacts,
    FoundEquipment,
)

router = APIRouter(prefix="/tenants/{tenant_id}/billing/coding", tags=["billing-coding"])

Client = Annotated[BillingClient, Depends(get_billing)]
ModeName = Literal["off", "suggest", "auto"]
SituationName = Literal[
    "", "new_setup", "existing_owner", "supplier_transfer", "replacement", "resupply"
]
SourceName = Literal["", "our_delivery", "patient_reported", "prior_supplier", "document"]
TriName = Literal["", "yes", "no"]


# ---- the switch -------------------------------------------------------------------------------


class BillingCodingSettingsModel(BaseModel):
    mode: ModeName
    label: str
    updated_at: datetime | None
    updated_by: UUID | None
    modes: dict[str, str]

    @classmethod
    def of(cls, settings: CodingSettings) -> BillingCodingSettingsModel:
        return cls(
            mode=settings.mode,
            label=MODE_LABEL[settings.mode],
            updated_at=settings.updated_at,
            updated_by=settings.updated_by,
            modes={str(k): v for k, v in MODE_LABEL.items()},
        )


class BillingCodingModeBody(BaseModel):
    mode: ModeName


class BillingCodingModePreviewModel(BaseModel):
    mode: ModeName
    draft_claims: int
    would_change: int
    lines: int

    @classmethod
    def of(cls, preview: ModePreview) -> BillingCodingModePreviewModel:
        return cls(
            mode=preview.mode,
            draft_claims=preview.draft_claims,
            would_change=preview.would_change,
            lines=preview.lines,
        )


@router.get("/settings", **SEE)
async def get_billing_coding_settings(client: Client) -> BillingCodingSettingsModel:
    return BillingCodingSettingsModel.of(await client.coding.settings(client.tenant_id))


@router.post("/settings/preview", **SETTINGS)
async def preview_billing_coding_mode(
    body: BillingCodingModeBody, client: Client
) -> BillingCodingModePreviewModel:
    """What the mode would do to today's draft claims, before it is saved. Changes nothing."""
    return BillingCodingModePreviewModel.of(
        await client.coding.preview_mode(client.tenant_id, body.mode)
    )


@router.put("/settings", **SETTINGS)
async def save_billing_coding_settings(
    body: BillingCodingModeBody, client: Client
) -> BillingCodingSettingsModel:
    return BillingCodingSettingsModel.of(
        await client.coding.save_mode(client.tenant_id, client.user_id, body.mode)
    )


# ---- the rule sets ----------------------------------------------------------------------------


class BillingCodingRuleVersionModel(BaseModel):
    id: UUID
    kind: str
    scope: dict[str, str]
    version: int
    state: str
    name: str
    note: str
    starter: bool
    needs_review: bool
    """A starter version that the organization's approver has not approved yet."""
    effective_from: date | None
    approved_at: datetime | None

    @classmethod
    def of(cls, found: RuleVersion) -> BillingCodingRuleVersionModel:
        return cls(
            id=found.id,
            kind=found.kind,
            scope=dict(found.scope),
            version=found.version,
            state=found.state,
            name=found.name,
            note=found.note,
            starter=found.starter,
            needs_review=found.starter and found.state == "draft",
            effective_from=found.effective_from,
            approved_at=found.approved_at,
        )


class BillingCodingRulesResponse(BaseModel):
    versions: list[BillingCodingRuleVersionModel]
    narrative_kind: str = NARRATIVE_RULES
    modifier_kind: str = MODIFIER_RULES
    placeholders: dict[str, str]
    facts: dict[str, str]
    max_note: int = MAX_NOTE


async def _rules(client: BillingClient) -> BillingCodingRulesResponse:
    versions = await client.coding.rule_versions(client.tenant_id)
    return BillingCodingRulesResponse(
        versions=[BillingCodingRuleVersionModel.of(v) for v in versions],
        placeholders=dict(PLACEHOLDERS),
        facts=dict(TRI_FACT_LABEL),
    )


@router.get("/rules", **SEE)
async def list_billing_coding_rules(client: Client) -> BillingCodingRulesResponse:
    """Every version of the narrative templates and modifier rules, with what a template
    may name in braces."""
    return await _rules(client)


@router.post("/rules/starters", **SETTINGS)
async def add_billing_coding_starters(client: Client) -> BillingCodingRulesResponse:
    """The platform's starter templates and modifier rules, as drafts marked "needs your
    review", for a kind with no version yet. Never approved here."""
    await client.coding.add_starters(client.tenant_id, client.user_id)
    return await _rules(client)


# ---- facts, proposals and the preview ---------------------------------------------------------


class BillingCodingFactsModel(BaseModel):
    situation: SituationName = ""
    base_code: str = Field(default="", max_length=10)
    base_serial: str = Field(default="", max_length=60)
    base_acquired_on: date | None = None
    base_acquired_period: str = Field(default="", max_length=40)
    """Only when the exact day is not known, in the words of the source."""
    base_source: SourceName = ""
    item_condition: Literal["", "new", "used"] = ""
    documentation_met: TriName = ""
    abn_on_file: TriName = ""
    expected_denial: TriName = ""
    insulin_treated: TriName = ""
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @classmethod
    def of(cls, facts: CodingFacts | None) -> BillingCodingFactsModel:
        if facts is None:
            return cls()
        return cls(
            situation=facts.situation,
            base_code=facts.base_code,
            base_serial=facts.base_serial,
            base_acquired_on=facts.base_acquired_on,
            base_acquired_period=facts.base_acquired_period,
            base_source=facts.base_source,
            item_condition=facts.item_condition,
            documentation_met=facts.documentation_met,
            abn_on_file=facts.abn_on_file,
            expected_denial=facts.expected_denial,
            insulin_treated=facts.insulin_treated,
            updated_at=facts.updated_at,
            updated_by=facts.updated_by,
        )

    def facts(self, tenant_id: UUID, order_id: UUID) -> CodingFacts:
        return CodingFacts(
            tenant_id=tenant_id,
            order_id=order_id,
            situation=self.situation,
            base_code=self.base_code,
            base_serial=self.base_serial,
            base_acquired_on=self.base_acquired_on,
            base_acquired_period=self.base_acquired_period,
            base_source=self.base_source,
            item_condition=self.item_condition,
            documentation_met=self.documentation_met,
            abn_on_file=self.abn_on_file,
            expected_denial=self.expected_denial,
            insulin_treated=self.insulin_treated,
        )


class BillingFoundEquipmentModel(BaseModel):
    order_id: UUID
    order_number: str
    code: str
    serial: str
    delivered_on: date | None

    @classmethod
    def of(cls, found: FoundEquipment) -> BillingFoundEquipmentModel:
        return cls(
            order_id=found.order_id,
            order_number=found.order_number,
            code=found.code,
            serial=found.serial,
            delivered_on=found.delivered_on,
        )


class BillingNarrativeProposalModel(BaseModel):
    template_key: str
    label: str
    text: str
    missing: list[str]
    too_long: bool
    complete: bool
    reason: str
    rule_set_id: UUID | None
    rule_version: int | None


class BillingModifierProposalModel(BaseModel):
    modifier: str
    reason: str
    source: str
    conflict: str
    complete: bool
    rule_set_id: UUID | None
    rule_version: int | None


class BillingCodingLineModel(BaseModel):
    line_id: UUID
    number: int
    code: str
    modifiers: list[str]
    price_type: str
    rental_month: int | None
    note: str
    """What the line sends as its note today."""
    note_source: str
    """`accepted`, `fee_schedule` or empty."""
    narrative_required: bool
    narrative: BillingNarrativeProposalModel | None
    proposed_modifiers: list[BillingModifierProposalModel]
    missing: list[str]

    @classmethod
    def of(cls, line: LinePreview) -> BillingCodingLineModel:
        found = line.proposals
        narrative = found.narrative
        return cls(
            line_id=line.line_id,
            number=line.number,
            code=line.code,
            modifiers=list(line.modifiers),
            price_type=line.price_type,
            rental_month=line.rental_month,
            note=line.note,
            note_source=line.note_source,
            narrative_required=found.narrative_required,
            narrative=BillingNarrativeProposalModel(
                template_key=narrative.template_key,
                label=narrative.label,
                text=narrative.text,
                missing=list(narrative.missing),
                too_long=narrative.too_long,
                complete=narrative.complete,
                reason=narrative.reason,
                rule_set_id=narrative.rule.rule_set_id if narrative.rule else None,
                rule_version=narrative.rule.version if narrative.rule else None,
            )
            if narrative is not None
            else None,
            proposed_modifiers=[
                BillingModifierProposalModel(
                    modifier=p.modifier,
                    reason=p.reason,
                    source=p.source,
                    conflict=p.conflict,
                    complete=p.complete,
                    rule_set_id=p.rule.rule_set_id if p.rule else None,
                    rule_version=p.rule.version if p.rule else None,
                )
                for p in found.modifiers
            ],
            missing=list(found.missing),
        )


class BillingCodingProposalModel(BaseModel):
    id: UUID
    claim_line_id: UUID
    kind: str
    modifier: str
    narrative: str
    reason: str
    source: str
    rule_set_id: UUID | None
    rule_version: int | None
    template_key: str
    missing: list[str]
    conflict: str
    complete: bool
    status: str
    created_at: datetime
    decided_at: datetime | None
    decided_by: UUID | None
    decided_how: str
    dismiss_reason: str

    @classmethod
    def of(cls, found: Proposal) -> BillingCodingProposalModel:
        return cls(
            id=found.id,
            claim_line_id=found.claim_line_id,
            kind=found.kind,
            modifier=found.modifier,
            narrative=found.narrative,
            reason=found.reason,
            source=found.source,
            rule_set_id=found.rule_set_id,
            rule_version=found.rule_version,
            template_key=found.template_key,
            missing=list(found.missing),
            conflict=found.conflict,
            complete=found.complete,
            status=found.status,
            created_at=found.created_at,
            decided_at=found.decided_at,
            decided_by=found.decided_by,
            decided_how=found.decided_how,
            dismiss_reason=found.dismiss_reason,
        )


class BillingCodingViewResponse(BaseModel):
    mode: ModeName
    order_id: UUID
    claim_id: UUID | None
    editable: bool
    lines: list[BillingCodingLineModel]
    proposals: list[BillingCodingProposalModel]
    facts: BillingCodingFactsModel
    found: list[BillingFoundEquipmentModel]
    situations: dict[str, str]
    sources: dict[str, str]
    fact_labels: dict[str, str]
    max_note: int = MAX_NOTE

    @classmethod
    def of(cls, view: CodingView) -> BillingCodingViewResponse:
        return cls(
            mode=view.mode,
            order_id=view.order_id,
            claim_id=view.claim_id,
            editable=view.editable,
            lines=[BillingCodingLineModel.of(line) for line in view.lines],
            proposals=[BillingCodingProposalModel.of(p) for p in view.kept],
            facts=BillingCodingFactsModel.of(view.facts),
            found=[BillingFoundEquipmentModel.of(f) for f in view.found],
            situations={k: v for k, v in SITUATION_LABEL.items() if k},
            sources={k: v for k, v in BASE_SOURCE_LABEL.items() if k},
            fact_labels=dict(TRI_FACT_LABEL),
        )


class BillingCodingDismissBody(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


@router.get("/orders/{order_id}", **SEE)
async def get_billing_order_coding(order_id: UUID, client: Client) -> BillingCodingViewResponse:
    """The preview on an order: its items' proposals, its recorded facts and the base
    equipment found in the patient's history. Changes nothing."""
    return BillingCodingViewResponse.of(await client.coding.order_view(client.tenant_id, order_id))


@router.put("/orders/{order_id}/facts", **CLAIMS)
async def save_billing_order_coding_facts(
    order_id: UUID, body: BillingCodingFactsModel, client: Client
) -> BillingCodingViewResponse:
    """The facts a person recorded for the order's narratives and modifiers. Nothing is
    filled in by guess: an empty fact stays not known."""
    await client.coding.save_facts(
        client.tenant_id, client.user_id, body.facts(client.tenant_id, order_id)
    )
    return BillingCodingViewResponse.of(await client.coding.order_view(client.tenant_id, order_id))


@router.get("/claims/{claim_id}", **SEE)
async def get_billing_claim_coding(claim_id: UUID, client: Client) -> BillingCodingViewResponse:
    """The preview on a claim: what each line would be proposed now, what it sends today,
    and every proposal kept with its decision. Changes nothing."""
    return BillingCodingViewResponse.of(await client.coding.claim_view(client.tenant_id, claim_id))


@router.post("/claims/{claim_id}/refresh", **CLAIMS)
async def refresh_billing_claim_coding(claim_id: UUID, client: Client) -> BillingCodingViewResponse:
    """The claim's proposals made again from today's facts and rules. Off: nothing is kept."""
    return BillingCodingViewResponse.of(
        await client.coding.refresh(client.tenant_id, claim_id, by=client.user_id)
    )


@router.post("/claims/{claim_id}/proposals/{proposal_id}/accept", **CLAIMS)
async def accept_billing_coding_proposal(
    claim_id: UUID, proposal_id: UUID, client: Client
) -> BillingCodingViewResponse:
    """The modifier is added to the line, or the narrative becomes its note. Draft claims
    only; scrub the claim again before it is made ready."""
    return BillingCodingViewResponse.of(
        await client.coding.accept(client.tenant_id, client.user_id, claim_id, proposal_id)
    )


@router.post("/claims/{claim_id}/proposals/{proposal_id}/dismiss", **CLAIMS)
async def dismiss_billing_coding_proposal(
    claim_id: UUID, proposal_id: UUID, body: BillingCodingDismissBody, client: Client
) -> BillingCodingViewResponse:
    return BillingCodingViewResponse.of(
        await client.coding.dismiss(
            client.tenant_id, client.user_id, claim_id, proposal_id, body.reason
        )
    )


@router.delete("/claims/{claim_id}/lines/{line_id}/narrative", **CLAIMS)
async def clear_billing_line_narrative(
    claim_id: UUID, line_id: UUID, client: Client
) -> BillingCodingViewResponse:
    """The accepted narrative taken off a draft claim's line."""
    return BillingCodingViewResponse.of(
        await client.coding.clear_narrative(client.tenant_id, client.user_id, claim_id, line_id)
    )
