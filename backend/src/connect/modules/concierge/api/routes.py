"""Concierge HTTP routes. Both are public: no principal and no tenant data."""

from collections.abc import AsyncIterator, Generator
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.concurrency import iterate_in_threadpool
from starlette.responses import StreamingResponse

from connect.modules.concierge.api.dependencies import ConciergeHandlers, client_key, get_handlers
from connect.modules.concierge.api.schemas import (
    ChatRequest,
    LeadAcceptedResponse,
    LeadRequest,
    VoiceCallConsentResponse,
    VoiceCallRequestBody,
)
from connect.modules.concierge.api.sse import encode_frame
from connect.modules.concierge.application.commands import (
    ChatCommand,
    RequestVoiceCallCommand,
    SubmitLeadCommand,
)
from connect.modules.concierge.application.events import ChatEvent
from connect.modules.concierge.domain.contact import VOICE_UNAVAILABLE
from connect.modules.concierge.domain.voice_call import CONSENT_TEXT, CONSENT_VERSION
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/concierge", tags=["concierge"])


class EventStreamResponse(StreamingResponse):
    media_type = "text/event-stream"


async def _frames(
    request: Request,
    events: Generator[ChatEvent, None, None],
) -> AsyncIterator[str]:
    try:
        async for event in iterate_in_threadpool(events):
            if await request.is_disconnected():
                break
            yield encode_frame(event)
    finally:
        # Closing the generator closes the open model stream, whether the chat
        # finished, the visitor left, or the request was cancelled.
        events.close()


@router.post("/chat", response_class=EventStreamResponse)
def chat(
    body: ChatRequest,
    request: Request,
    handlers: Annotated[ConciergeHandlers, Depends(get_handlers)],
) -> EventStreamResponse:
    events = handlers.chat.open(
        ChatCommand(
            messages=tuple((message.role, message.content) for message in body.messages),
            client_key=client_key(request),
        )
    )
    return EventStreamResponse(
        _frames(request, events),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/lead")
def submit_lead(
    body: LeadRequest,
    request: Request,
    handlers: Annotated[ConciergeHandlers, Depends(get_handlers)],
) -> LeadAcceptedResponse:
    handlers.submit_lead.execute(
        SubmitLeadCommand(
            name=body.name,
            email=body.email,
            company=body.company,
            message=body.message,
            website=body.website,
            client_key=client_key(request),
        )
    )
    return LeadAcceptedResponse(ok=True)


@router.get("/voice-call/consent")
def voice_call_consent() -> VoiceCallConsentResponse:
    """The wording a visitor agrees to. The page shows exactly this text."""
    return VoiceCallConsentResponse(version=CONSENT_VERSION, text=CONSENT_TEXT)


@router.post("/voice-call", status_code=202)
def request_voice_call(
    body: VoiceCallRequestBody,
    request: Request,
    handlers: Annotated[ConciergeHandlers, Depends(get_handlers)],
) -> LeadAcceptedResponse:
    if handlers.request_voice_call is None:
        raise ServiceUnavailableError(VOICE_UNAVAILABLE)
    handlers.request_voice_call.execute(
        RequestVoiceCallCommand(
            name=body.name,
            phone=body.phone,
            consent=body.consent,
            consent_version=body.consent_version,
            website=body.website,
            client_key=client_key(request),
        )
    )
    return LeadAcceptedResponse(ok=True)
