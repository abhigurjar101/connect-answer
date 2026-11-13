"""Composition root for concierge HTTP routes.

The handlers hold the in-memory limits, so the API host builds them once and
keeps them on `app.state.concierge`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from fastapi import Request

from connect.ai.prompts.concierge import concierge_system_prompt
from connect.integrations.ports import LanguageModel
from connect.modules.concierge.application.desk import ConciergeLimits, LeadDesk
from connect.modules.concierge.application.ports import LeadNotifier
from connect.modules.concierge.application.services import ConciergeChat, SubmitLead
from connect.modules.concierge.application.tools import ConciergeTools
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class ConciergeHandlers:
    chat: ConciergeChat
    submit_lead: SubmitLead


def build_handlers(
    *,
    model: LanguageModel,
    notifier: LeadNotifier,
    clock: Callable[[], datetime] | None = None,
) -> ConciergeHandlers:
    now = clock or utcnow
    limits = ConciergeLimits(now)
    desk = LeadDesk(notifier)
    return ConciergeHandlers(
        chat=ConciergeChat(
            model,
            ConciergeTools(desk, limits, now),
            limits,
            concierge_system_prompt(),
        ),
        submit_lead=SubmitLead(desk, limits),
    )


def get_handlers(request: Request) -> ConciergeHandlers:
    handlers = getattr(request.app.state, "concierge", None)
    if not isinstance(handlers, ConciergeHandlers):
        raise ServiceUnavailableError("the concierge is not configured")
    return handlers


def client_key(request: Request) -> str:
    """The caller's address as the server sees it. Forwarded headers are left to the server."""
    return request.client.host if request.client else "unknown"
