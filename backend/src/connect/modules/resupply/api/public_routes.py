"""The contact's own page for a resupply ask: a secure link, no sign-in.

The ask carries a link (`portal`'s shared secure link, purpose `resupply.confirm`). The
token is in the address after `#`, so it reaches no server log; the page sends it in each
request body. While the link works and the cycle is still open, the page shows the items
and quantities and the cycle's questions one at a time; the contact answers each, then
confirms (or says "not now", or that they need nothing this time). Each answer is recorded
as the contact's, with the link as the reference; confirming makes the order as any
recorded confirmation does, and the link is then used. A link for another purpose, or no
link at all, is answered as not valid. The page never shows the contact's name, address
or insurance.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.resupply.api.dependencies import ResupplyRuntime, get_resupply_runtime
from connect.modules.resupply.application.service import LinkPage, ResupplyService
from connect.modules.resupply.domain.questions import QuestionKind
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases

public_router = APIRouter(prefix="/public/resupply/{tenant_id}", tags=["resupply-public"])


async def get_public_resupply(
    tenant_id: UUID,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ResupplyRuntime, Depends(get_resupply_runtime)],
) -> AsyncIterator[ResupplyService]:
    """Resupply on the organization's own database, for a contact holding a link. The link's
    openings are kept even when the call fails."""
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield runtime.service(session)
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Service = Annotated[ResupplyService, Depends(get_public_resupply)]


class ResupplyLinkBody(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class ResupplyLinkItemModel(BaseModel):
    code: str
    label: str
    product: str
    quantity: int
    max_quantity: int
    due_on: date


class ResupplyLinkQuestionModel(BaseModel):
    question_set_id: UUID
    key: str
    text: str
    kind: QuestionKind
    choices: list[str]


class ResupplyLinkPageResponse(BaseModel):
    state: Literal["open", "answered", "expired", "used", "withdrawn"]
    message: str
    """What to tell the person when the page cannot be answered."""
    due_on: date | None = None
    items: list[ResupplyLinkItemModel] = Field(default_factory=list)
    question: ResupplyLinkQuestionModel | None = None
    """The next question to answer; None when all are answered."""
    answered: int = 0
    questions: int = 0
    """How many required questions there are."""
    latest_day: date | None = None
    """The last day "not now" may name."""

    @classmethod
    def of(cls, page: LinkPage) -> ResupplyLinkPageResponse:
        state: Literal["open", "answered", "expired", "used", "withdrawn"] = "withdrawn"
        for known in ("open", "answered", "expired", "used", "withdrawn"):
            if page.state == known:
                state = known
        if page.cycle is None or page.questions is None:
            return cls(state=state, message=page.message)
        asked = page.questions
        required = [(s.id, q.key) for s in asked.sets for q in s.questions if q.required]
        done = {(a.question_set_id, a.question_key) for a in asked.answers}
        question = None
        if asked.next is not None:
            found, next_question = asked.next
            question = ResupplyLinkQuestionModel(
                question_set_id=found.id,
                key=next_question.key,
                text=next_question.text,
                kind=next_question.kind,
                choices=list(next_question.choices),
            )
        return cls(
            state=state,
            message=page.message,
            due_on=page.cycle.due_on,
            items=[
                ResupplyLinkItemModel(
                    code=i.code,
                    label=i.label,
                    product=i.product,
                    quantity=i.quantity,
                    max_quantity=i.max_quantity,
                    due_on=i.due_on,
                )
                for i in page.cycle.items
            ],
            question=question,
            answered=sum(1 for r in required if r in done),
            questions=len(required),
            latest_day=page.max_day,
        )


class ResupplyLinkAnswerBody(ResupplyLinkBody):
    question_set_id: UUID
    key: str = Field(min_length=1, max_length=40)
    answer: str = Field(min_length=1, max_length=300)


class ResupplyLinkQuantityModel(BaseModel):
    code: str = Field(min_length=1, max_length=20)
    quantity: int = Field(ge=0, le=999)


class ResupplyLinkConfirmBody(ResupplyLinkBody):
    items: list[ResupplyLinkQuantityModel] = Field(min_length=1, max_length=40)
    address_changed: bool = False
    new_address: str = Field(default="", max_length=300)
    insurance_changed: bool = False
    insurance_note: str = Field(default="", max_length=500)


class ResupplyLinkNotNowBody(ResupplyLinkBody):
    day: date | None = None


class ResupplyLinkDoneResponse(BaseModel):
    outcome: Literal["confirmed", "held", "not_now", "declined"]
    message: str


_DONE = {
    "confirmed": "Thank you. Your supplies are on their way to being sent.",
    "held": "Thank you. Someone from our team will check your order and be in touch.",
    "not_now": "Thank you. We will ask again later.",
    "declined": "Thank you. We will not send anything this time.",
}


def _done(outcome: Literal["confirmed", "held", "not_now", "declined"]) -> ResupplyLinkDoneResponse:
    return ResupplyLinkDoneResponse(outcome=outcome, message=_DONE[outcome])


@public_router.post("/link")
async def open_resupply_link(
    tenant_id: UUID, body: ResupplyLinkBody, service: Service
) -> ResupplyLinkPageResponse:
    """What the contact's link shows: the items, quantities and the next question, or why
    it cannot be answered."""
    return ResupplyLinkPageResponse.of(await service.link_page(tenant_id, body.token))


@public_router.post("/link/answer")
async def answer_resupply_link(
    tenant_id: UUID, body: ResupplyLinkAnswerBody, service: Service
) -> ResupplyLinkPageResponse:
    """The contact answers one question."""
    return ResupplyLinkPageResponse.of(
        await service.link_answer(
            tenant_id, body.token, set_id=body.question_set_id, key=body.key, value=body.answer
        )
    )


@public_router.post("/link/confirm")
async def confirm_resupply_link(
    tenant_id: UUID, body: ResupplyLinkConfirmBody, service: Service
) -> ResupplyLinkDoneResponse:
    """The contact confirms what they need; the order is made, or waits for a person."""
    return _done(
        await service.link_confirm(
            tenant_id,
            body.token,
            quantities=[(i.code, i.quantity) for i in body.items],
            address_changed=body.address_changed,
            new_address=body.new_address,
            insurance_changed=body.insurance_changed,
            insurance_note=body.insurance_note,
        )
    )


@public_router.post("/link/not-now")
async def not_now_resupply_link(
    tenant_id: UUID, body: ResupplyLinkNotNowBody, service: Service
) -> ResupplyLinkDoneResponse:
    return _done(await service.link_not_now(tenant_id, body.token, day=body.day))


@public_router.post("/link/decline")
async def decline_resupply_link(
    tenant_id: UUID, body: ResupplyLinkBody, service: Service
) -> ResupplyLinkDoneResponse:
    return _done(await service.link_decline(tenant_id, body.token))
