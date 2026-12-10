"""Replies and Hot leads, for a tenant's signed-in people."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.outreach.api.dependencies import ClientSales, get_paid_sales
from connect.modules.outreach.api.permissions import CHANGE_REPLIES, SEE_REPLIES
from connect.modules.outreach.application.replies import CheckResult
from connect.modules.outreach.domain.conversation import parse_summary
from connect.modules.outreach.domain.replies import REPLY_KINDS, Handoff, Reply
from connect.platform.common.errors import PermissionDeniedError

router = APIRouter(prefix="/tenants/{tenant_id}/sales-agent", tags=["sales-agent"])

Client = Annotated[ClientSales, Depends(get_paid_sales)]


class ReplyResponse(BaseModel):
    id: UUID
    lead_id: UUID
    lead_email: str
    lead_name: str
    subject: str
    # A short preview, never the whole message.
    snippet: str
    kind: str
    received_at: datetime
    by_hand: bool
    # A reply to a test email: shown, but it changes nothing about the lead.
    is_test: bool = False

    @classmethod
    def of(cls, reply: Reply) -> ReplyResponse:
        return cls(
            id=reply.id,
            lead_id=reply.lead_id,
            lead_email=reply.lead_email,
            lead_name=reply.lead_name,
            subject=reply.subject,
            snippet=reply.snippet,
            kind=reply.kind,
            received_at=reply.received_at,
            by_hand=not reply.message_id,
            is_test=reply.is_test,
        )


class RepliesResponse(BaseModel):
    items: list[ReplyResponse]
    kinds: list[str]


class CheckResponse(BaseModel):
    found: int
    stopped: int
    hot: int
    reason: str
    # Of `found`, replies to test emails.
    test: int = 0
    # False when `reason` is only news, such as nothing sent yet, not something to fix.
    problem: bool = False

    @classmethod
    def of(cls, result: CheckResult) -> CheckResponse:
        return cls(
            found=result.found,
            stopped=result.stopped,
            hot=result.hot,
            reason=result.reason,
            test=result.test,
            problem=bool(result.reason) and result.problem,
        )


class LogReplyBody(BaseModel):
    kind: str = Field(max_length=30)


class HandoffSummaryModel(BaseModel):
    """Sam's summary for whoever takes the lead over: who, where, what they said (quoted
    from the reply), and a suggested next step."""

    who: str
    org: str
    said: str
    quotes: list[str]
    next_step: str
    kind: str
    confidence: float


class HandoffResponse(BaseModel):
    id: UUID
    lead_id: UUID
    lead_email: str
    lead_name: str
    company: str
    status: str
    meeting_at: datetime | None
    what_they_said: str
    created_at: datetime
    # What made the lead hot: a reply kind, or booking_click.
    reason: str = ""
    # When someone on the team answered; None while nobody has.
    team_replied_at: datetime | None = None
    reminded_at: datetime | None = None
    notified_at: datetime | None = None
    # Sam's summary with evidence (t_0065), or None.
    summary: HandoffSummaryModel | None = None

    @classmethod
    def of(cls, handoff: Handoff) -> HandoffResponse:
        found = parse_summary(handoff.summary)
        return cls(
            id=handoff.id,
            lead_id=handoff.lead_id,
            lead_email=handoff.lead_email,
            lead_name=handoff.lead_name,
            company=handoff.company,
            status=handoff.status,
            meeting_at=handoff.meeting_at,
            what_they_said=handoff.what_they_said,
            created_at=handoff.created_at,
            reason=handoff.reason,
            team_replied_at=handoff.team_replied_at,
            reminded_at=handoff.reminded_at,
            notified_at=handoff.notified_at,
            summary=None
            if found is None
            else HandoffSummaryModel(
                who=found.who,
                org=found.org,
                said=found.said,
                quotes=list(found.quotes),
                next_step=found.next_step,
                kind=found.kind,
                confidence=found.confidence,
            ),
        )


class HandoffsResponse(BaseModel):
    items: list[HandoffResponse]


class HandoffBody(BaseModel):
    # accept, schedule, won, lost or return
    action: str = Field(max_length=20)
    meeting_at: datetime | None = None


@router.get("/replies", **SEE_REPLIES)
async def list_replies(
    client: Client, kind: Annotated[str | None, Query(max_length=30)] = None
) -> RepliesResponse:
    items = await client.replies.replies(client.tenant_id, kind=kind or None)
    return RepliesResponse(
        items=[ReplyResponse.of(item) for item in items], kinds=sorted(REPLY_KINDS)
    )


@router.post("/replies/check", **CHANGE_REPLIES)
async def check_replies(client: Client) -> CheckResponse:
    """Look at the mailbox now instead of waiting for the next check."""
    if not client.actor.administrator:
        raise PermissionDeniedError("only a tenant administrator can check for replies")
    return CheckResponse.of(await client.replies.check(client.tenant_id))


@router.post("/leads/{lead_id}/reply", **CHANGE_REPLIES)
async def log_reply(lead_id: UUID, body: LogReplyBody, client: Client) -> ReplyResponse:
    """Record a reply that did not come through the mailbox, such as a phone call."""
    return ReplyResponse.of(await client.replies.log(client.tenant_id, lead_id, body.kind))


@router.get("/handoffs", **SEE_REPLIES)
async def list_handoffs(
    client: Client, include_returned: Annotated[bool, Query()] = False
) -> HandoffsResponse:
    items = await client.replies.handoffs(client.tenant_id, include_returned=include_returned)
    return HandoffsResponse(items=[HandoffResponse.of(item) for item in items])


@router.put("/handoffs/{handoff_id}", **CHANGE_REPLIES)
async def update_handoff(handoff_id: UUID, body: HandoffBody, client: Client) -> HandoffResponse:
    return HandoffResponse.of(
        await client.replies.update_handoff(
            client.tenant_id,
            handoff_id,
            action=body.action,
            meeting_at=body.meeting_at,
            by=client.actor.user_id,
        )
    )
