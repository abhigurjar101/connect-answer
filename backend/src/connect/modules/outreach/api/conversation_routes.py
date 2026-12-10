"""Sam's conversations (Level 3) and campaign results, for a tenant's signed-in people.

- `/sales-agent/replies/reviews`: what Sam made of each reply (kind, how sure, the lines
  that show it, a draft answer), and "Replies needing you". Approving sends the answer in
  the same conversation; nothing is sent before that.
- `/sales-agent/replies/autonomy`: Shadow, Suggest or Automatic per reply kind, with the
  agreement numbers behind it. Only an owner or administrator raises a level, and only
  once the numbers allow it.
- `/sales-agent/campaigns/{id}/report`: per-step results and "What we noticed".
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.outreach.api.dependencies import ClientSales, get_paid_sales
from connect.modules.outreach.api.permissions import (
    CHANGE_REPLIES,
    SEE_CAMPAIGNS,
    SEE_REPLIES,
)
from connect.modules.outreach.application.conversations import AutonomyRow
from connect.modules.outreach.domain.conversation import (
    AI_KIND_NAMES,
    AUTONOMY_NAMES,
    READY_PERCENT,
    READY_SAMPLE,
    Review,
)
from connect.modules.outreach.domain.insights import Insights
from connect.platform.common.errors import PermissionDeniedError

router = APIRouter(prefix="/tenants/{tenant_id}/sales-agent", tags=["sales-agent"])

Client = Annotated[ClientSales, Depends(get_paid_sales)]


class ReviewResponse(BaseModel):
    id: UUID
    reply_id: UUID
    lead_id: UUID
    lead_email: str
    lead_name: str
    company: str
    subject: str
    # The short preview Sam keeps, never the whole message.
    snippet: str
    received_at: datetime | None
    kind: str
    kind_label: str
    # 0 to 1. Below 0.7 the reply waits for a person whatever the level.
    confidence: float
    # "ai", or "rules" when Sam's AI did not read it (today's rules decided).
    source: str
    evidence: list[str]
    summary: str
    next_step: str
    return_on: date | None
    referral_name: str
    referral_email: str
    # "pricing" and/or "contract": never answered by Sam alone.
    topics: list[str]
    draft_subject: str
    draft_body: str
    level: str
    # shadow, waiting (for approval), needs_you, sent, done or dismissed.
    state: str
    why: str
    person_kind: str
    agreed: bool | None
    campaign_id: UUID | None
    created_at: datetime

    @classmethod
    def of(cls, review: Review) -> ReviewResponse:
        found = review.found
        return cls(
            id=review.id,
            reply_id=review.reply_id,
            lead_id=review.lead_id,
            lead_email=review.lead_email,
            lead_name=review.lead_name,
            company=review.company,
            subject=review.subject,
            snippet=review.snippet,
            received_at=review.received_at,
            kind=found.kind,
            kind_label=AI_KIND_NAMES.get(found.kind, found.kind),
            confidence=found.confidence,
            source=found.source,
            evidence=list(found.evidence),
            summary=found.summary,
            next_step=found.next_step,
            return_on=found.return_on,
            referral_name=found.referral_name,
            referral_email=found.referral_email,
            topics=list(found.topics),
            draft_subject=review.draft_subject,
            draft_body=review.draft_body,
            level=review.level,
            state=review.state,
            why=review.why,
            person_kind=review.person_kind,
            agreed=review.agreed,
            campaign_id=review.campaign_id,
            created_at=review.created_at,
        )


class ReviewListResponse(BaseModel):
    items: list[ReviewResponse]
    kinds: dict[str, str]


class ApproveReplyBody(BaseModel):
    # The answer as edited; leave out to send Sam's draft as it is.
    body: str | None = Field(default=None, max_length=4000)


class DismissReplyBody(BaseModel):
    # What the reply really was, when Sam got it wrong.
    kind: str | None = Field(default=None, max_length=30)


class CheckReplyBody(BaseModel):
    kind: str = Field(max_length=30)


class AutonomyRowResponse(BaseModel):
    kind: str
    label: str
    level: str
    level_label: str
    highest: str
    compared: int
    agreed: int
    percent: float | None
    basis: str
    next_level: str | None
    # Why the next level is not allowed yet, or "".
    blocked: str

    @classmethod
    def of(cls, row: AutonomyRow) -> AutonomyRowResponse:
        return cls(
            kind=row.kind,
            label=AI_KIND_NAMES.get(row.kind, row.kind),
            level=row.level,
            level_label=AUTONOMY_NAMES[row.level],
            highest=row.highest,
            compared=row.agreement.compared,
            agreed=row.agreement.agreed,
            percent=row.agreement.percent,
            basis=row.agreement.basis,
            next_level=row.next_level,
            blocked=row.blocked,
        )


class AutonomyResponse(BaseModel):
    rows: list[AutonomyRowResponse]
    # The bar, in words.
    rule: str
    never: str


class AutonomyBody(BaseModel):
    level: str = Field(max_length=20)


class StepResultResponse(BaseModel):
    step: int
    sent: int
    replies: int
    positive: int
    booking_clicks: int
    # A signal only: mail apps and scanners open emails by themselves.
    opens: int
    reply_rate: float | None
    positive_rate: float | None


class CampaignReportResponse(BaseModel):
    steps: list[StepResultResponse]
    sent: int
    replies: int
    positive: int
    booking_clicks: int
    opens: int
    reply_rate: float | None
    notes: list[str]
    # Recommendations only: Sam never applies them.
    suggestions: list[str]

    @classmethod
    def of(cls, result: Insights) -> CampaignReportResponse:
        return cls(
            steps=[
                StepResultResponse(
                    step=row.step,
                    sent=row.sent,
                    replies=row.replies,
                    positive=row.positive,
                    booking_clicks=row.booking_clicks,
                    opens=row.opens,
                    reply_rate=row.reply_rate,
                    positive_rate=row.positive_rate,
                )
                for row in result.steps
            ],
            sent=result.sent,
            replies=result.replies,
            positive=result.positive,
            booking_clicks=result.booking_clicks,
            opens=result.opens,
            reply_rate=result.reply_rate,
            notes=list(result.notes),
            suggestions=list(result.suggestions),
        )


# Replies Sam read


@router.get("/replies/reviews", **SEE_REPLIES)
async def list_sales_reply_reviews(
    client: Client, open_only: Annotated[bool, Query(alias="open")] = False
) -> ReviewListResponse:
    """What Sam made of recent replies. With `open`, only "Replies needing you"."""
    found = (
        await client.conversations.needing_you(client.tenant_id)
        if open_only
        else await client.conversations.recent(client.tenant_id)
    )
    return ReviewListResponse(
        items=[ReviewResponse.of(item) for item in found], kinds=dict(AI_KIND_NAMES)
    )


@router.post("/replies/reviews/{review_id}/approve", **CHANGE_REPLIES)
async def approve_sales_reply(
    review_id: UUID, body: ApproveReplyBody, client: Client
) -> ReviewResponse:
    """Send Sam's answer (as written, or edited) in the same conversation, then do what
    the reply calls for. Nothing is sent before this."""
    return ReviewResponse.of(
        await client.conversations.approve(
            client.tenant_id, review_id, by=client.actor.user_id, body=body.body
        )
    )


@router.post("/replies/reviews/{review_id}/dismiss", **CHANGE_REPLIES)
async def dismiss_sales_reply(
    review_id: UUID, body: DismissReplyBody, client: Client
) -> ReviewResponse:
    return ReviewResponse.of(
        await client.conversations.dismiss(
            client.tenant_id, review_id, by=client.actor.user_id, kind=body.kind
        )
    )


@router.post("/replies/reviews/{review_id}/check", **CHANGE_REPLIES)
async def check_sales_reply(
    review_id: UUID, body: CheckReplyBody, client: Client
) -> ReviewResponse:
    """Say what a reply really was. This is what Sam's agreement numbers count."""
    return ReviewResponse.of(
        await client.conversations.check(
            client.tenant_id, review_id, by=client.actor.user_id, kind=body.kind
        )
    )


# Autonomy


def _autonomy(rows: list[AutonomyRow]) -> AutonomyResponse:
    return AutonomyResponse(
        rows=[AutonomyRowResponse.of(row) for row in rows],
        rule=(
            f"A kind moves up only when Sam agreed with your team at least "
            f"{READY_PERCENT:g}% of the time over at least {READY_SAMPLE} checked replies."
        ),
        never=(
            "Sam never answers by itself about pricing or contracts, says nothing that is "
            "not in your Brain, and never writes again after a complaint."
        ),
    )


@router.get("/replies/autonomy", **SEE_REPLIES)
async def get_sales_reply_autonomy(client: Client) -> AutonomyResponse:
    return _autonomy(await client.conversations.autonomy(client.tenant_id))


@router.put("/replies/autonomy/{kind}", **CHANGE_REPLIES)
async def set_sales_reply_autonomy(
    kind: str, body: AutonomyBody, client: Client
) -> AutonomyResponse:
    if not client.actor.administrator:
        raise PermissionDeniedError(
            "only an owner or administrator can change how far Sam acts on replies"
        )
    await client.conversations.set_level(
        client.tenant_id, kind, body.level, by=client.actor.user_id
    )
    return _autonomy(await client.conversations.autonomy(client.tenant_id))


# Results


@router.get("/campaigns/{campaign_id}/report", **SEE_CAMPAIGNS)
async def get_sales_campaign_report(campaign_id: UUID, client: Client) -> CampaignReportResponse:
    """Per-step results and "What we noticed". Booking-link clicks are clicks, not
    meetings; opens are a signal only; suggestions are never applied by Sam."""
    return CampaignReportResponse.of(await client.results.report(client.tenant_id, campaign_id))
