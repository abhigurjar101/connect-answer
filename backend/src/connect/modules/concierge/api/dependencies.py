"""Composition root for concierge HTTP routes.

The handlers hold the in-memory limits, so the API host builds them once and
keeps them on `app.state.concierge`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Request

from connect.ai.prompts.concierge import concierge_system_prompt
from connect.integrations.ports import LanguageModel, VoiceAgent
from connect.modules.concierge.application.desk import ConciergeLimits, LeadDesk
from connect.modules.concierge.application.ports import LeadNotifier, LeadStore, VoiceCallLog
from connect.modules.concierge.application.services import ConciergeChat, SubmitLead
from connect.modules.concierge.application.tools import ConciergeTools
from connect.modules.concierge.application.voice_call import RequestVoiceCall
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class ConciergeHandlers:
    chat: ConciergeChat
    submit_lead: SubmitLead
    request_voice_call: RequestVoiceCall | None = None


def build_handlers(
    *,
    model: LanguageModel,
    notifier: LeadNotifier,
    clock: Callable[[], datetime] | None = None,
    voice_agent: VoiceAgent | None = None,
    voice_log: VoiceCallLog | None = None,
    voice_daily_cap: int = 50,
    voice_number_cooldown: timedelta = timedelta(hours=12),
    lead_store: LeadStore | None = None,
) -> ConciergeHandlers:
    now = clock or utcnow
    limits = ConciergeLimits(now)
    desk = LeadDesk(notifier, lead_store, now)
    return ConciergeHandlers(
        chat=ConciergeChat(
            model,
            ConciergeTools(desk, limits, now),
            limits,
            concierge_system_prompt(),
        ),
        submit_lead=SubmitLead(desk, limits),
        request_voice_call=(
            RequestVoiceCall(
                agent=voice_agent,
                log=voice_log,
                notifier=notifier,
                limits=limits,
                clock=now,
                daily_cap=voice_daily_cap,
                number_cooldown=voice_number_cooldown,
                lead_store=lead_store,
            )
            if voice_agent is not None and voice_log is not None
            else None
        ),
    )


def get_handlers(request: Request) -> ConciergeHandlers:
    handlers = getattr(request.app.state, "concierge", None)
    if not isinstance(handlers, ConciergeHandlers):
        raise ServiceUnavailableError("the concierge is not configured")
    return handlers


def client_key(request: Request) -> str:
    """The caller's address as the server sees it. Forwarded headers are left to the server."""
    return request.client.host if request.client else "unknown"
