"""The revenue review over HTTP (wave 2): underpayments against contracted rates, revenue
leakage, and denial suggestions for one claim. Read only; nothing is changed or sent.

Looking needs `billing.see`. A restricted contract's amounts are shown only with
`billing.contracts.rates`: without it an underpayment on such a contract is listed without
its amounts. Each review check runs only once switched on in the Check Studio.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import SEE
from connect.modules.billing.domain.revenue import (
    LEAK_LABEL,
    REVIEW_LABEL,
    SUGGESTIONS_REVIEWED,
    DenialSuggestion,
    Leak,
    Underpayment,
)

router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing-revenue"])

Client = Annotated[BillingClient, Depends(get_billing)]


class RevenueUnderpaymentModel(BaseModel):
    claim_id: UUID
    claim_number: str
    payer_id: str
    code: str
    service_from: date
    expected_cents: int | None
    """The contracted allowed amount; None when the contract's rates are hidden from you."""
    allowed_cents: int | None
    short_cents: int | None
    contract_id: UUID | None
    rates_hidden: bool

    @classmethod
    def of(cls, u: Underpayment, *, sees_rates: bool) -> RevenueUnderpaymentModel:
        hidden = u.restricted and not sees_rates
        return cls(
            claim_id=u.claim_id,
            claim_number=u.claim_number,
            payer_id=u.payer_id,
            code=u.code,
            service_from=u.service_from,
            expected_cents=None if hidden else u.expected_cents,
            allowed_cents=None if hidden else u.allowed_cents,
            short_cents=None if hidden else u.short_cents,
            contract_id=u.contract_id,
            rates_hidden=hidden,
        )


class RevenueLeakModel(BaseModel):
    kind: str
    kind_label: str
    record_type: str
    record_id: UUID
    code: str
    words: str
    since: date

    @classmethod
    def of(cls, leak: Leak) -> RevenueLeakModel:
        return cls(
            kind=leak.kind,
            kind_label=LEAK_LABEL[leak.kind],
            record_type=leak.record_type,
            record_id=leak.record_id,
            code=leak.code,
            words=leak.words,
            since=leak.since,
        )


class RevenueCheckModel(BaseModel):
    key: str
    label: str
    level: str
    """off or warning, as the Check Studio set it."""


class RevenueReviewResponse(BaseModel):
    checks: list[RevenueCheckModel]
    underpayments: list[RevenueUnderpaymentModel]
    leaks: list[RevenueLeakModel]
    contracted_lines: int
    uncontracted_lines: int
    """Paid lines with no contracted amount to compare with: not judged."""


class RevenueDenialSuggestionModel(BaseModel):
    code: str
    meaning: str
    suggestion: str
    known: bool

    @classmethod
    def of(cls, s: DenialSuggestion) -> RevenueDenialSuggestionModel:
        return cls(code=s.code, meaning=s.meaning, suggestion=s.suggestion, known=s.known)


class RevenueDenialAdviceResponse(BaseModel):
    claim_id: UUID
    switched_on: bool
    """False: denial suggestions are off in the Check Studio."""
    needs_review: bool
    """The suggestion list is a starter draft a billing expert has not reviewed."""
    suggestions: list[RevenueDenialSuggestionModel]


@router.get("/revenue-review", **SEE)
async def get_revenue_review(client: Client) -> RevenueReviewResponse:
    """Underpayments and revenue leakage over the last year, for the review checks switched
    on. Leads for a person; nothing is changed."""
    report = await client.revenue.review(client.tenant_id)
    sees_rates = await client.sees_rates()
    return RevenueReviewResponse(
        checks=[
            RevenueCheckModel(key=k, label=REVIEW_LABEL[k], level=v)
            for k, v in report.levels.items()
        ],
        underpayments=[
            RevenueUnderpaymentModel.of(u, sees_rates=sees_rates) for u in report.underpayments
        ],
        leaks=[RevenueLeakModel.of(leak) for leak in report.leaks],
        contracted_lines=report.contracted_lines,
        uncontracted_lines=report.uncontracted_lines,
    )


@router.get("/claims/{claim_id}/denial-suggestions", **SEE)
async def get_claim_denial_suggestions(
    claim_id: UUID, client: Client
) -> RevenueDenialAdviceResponse:
    """What usually fixes the claim's denial or rejection, from its reason codes. A
    suggestion only: a person decides."""
    advice = await client.revenue.denial_advice(client.tenant_id, claim_id)
    return RevenueDenialAdviceResponse(
        claim_id=advice.claim_id,
        switched_on=advice.switched_on,
        needs_review=not SUGGESTIONS_REVIEWED,
        suggestions=[RevenueDenialSuggestionModel.of(s) for s in advice.suggestions],
    )
