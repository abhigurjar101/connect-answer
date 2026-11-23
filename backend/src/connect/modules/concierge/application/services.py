"""Concierge use cases."""

from collections.abc import AsyncGenerator

import structlog

from connect.integrations.ports import (
    LanguageModel,
    LlmMalformedOutput,
    LlmMessage,
    LlmRateLimited,
    LlmTextDelta,
    LlmToolResult,
    LlmTurnEnd,
)
from connect.modules.concierge.application.commands import ChatCommand, SubmitLeadCommand
from connect.modules.concierge.application.desk import ConciergeLimits, LeadDesk
from connect.modules.concierge.application.events import ChatEvent
from connect.modules.concierge.application.tools import ConciergeTools
from connect.modules.concierge.domain.contact import (
    CHAT_BUSY,
    CHAT_DECLINED,
    CHAT_RATE_LIMITED,
    CHAT_UNAVAILABLE,
    SUBMISSIONS_RATE_LIMITED,
)
from connect.modules.concierge.domain.conversation import ChatMessage, validate_history
from connect.modules.concierge.domain.lead import validate_lead
from connect.platform.common.errors import RateLimitedError
from connect.platform.common.threads import iterate_in_thread

_log = structlog.get_logger()

MAX_TURNS = 5
MAX_MALFORMED_TURNS = 2


class SubmitLead:
    """The contact form. A filled honeypot is accepted and dropped."""

    def __init__(self, desk: LeadDesk, limits: ConciergeLimits) -> None:
        self._desk = desk
        self._limits = limits

    async def execute(self, command: SubmitLeadCommand) -> None:
        if not self._limits.submissions.allow(command.client_key):
            raise RateLimitedError(SUBMISSIONS_RATE_LIMITED)
        if command.website.strip():
            _log.info("concierge.lead_discarded")
            return
        lead = validate_lead(
            name=command.name,
            email=command.email,
            company=command.company,
            message=command.message,
            require_email=True,
        )
        await self._desk.submit_lead(lead, "contact_form")


class ConciergeChat:
    def __init__(
        self,
        model: LanguageModel,
        tools: ConciergeTools,
        limits: ConciergeLimits,
        system_prompt: str,
    ) -> None:
        self._model = model
        self._tools = tools
        self._limits = limits
        self._system_prompt = system_prompt

    def open(self, command: ChatCommand) -> AsyncGenerator[ChatEvent]:
        """Check the caller and the history, then return the event stream.

        Limit and validation failures raise here, before any event exists. Later
        failures arrive as one `error` event that carries the contact fallback.
        """
        if not self._limits.chat.allow(command.client_key):
            raise RateLimitedError(CHAT_RATE_LIMITED)
        history = validate_history(command.messages)
        return self._run(history, command.client_key)

    async def _run(
        self,
        history: list[ChatMessage],
        client_key: str,
    ) -> AsyncGenerator[ChatEvent]:
        try:
            conversation = self._model.start(
                system=self._system_prompt,
                tools=self._tools.specs(),
                messages=[LlmMessage(role=item.role, content=item.content) for item in history],
            )
            malformed = 0
            for _turn in range(MAX_TURNS):
                end: LlmTurnEnd | None = None
                try:
                    # Closing the turn stops the model stream when the visitor leaves.
                    parts = iterate_in_thread(conversation.stream_turn())
                    try:
                        async for part in parts:
                            if isinstance(part, LlmTextDelta):
                                yield ChatEvent.delta(part.text)
                            else:
                                end = part
                    finally:
                        await parts.aclose()
                except LlmMalformedOutput:
                    malformed += 1
                    if malformed > MAX_MALFORMED_TURNS:
                        raise
                    continue
                if end is None or end.stop_reason in ("end", "truncated"):
                    break
                if end.stop_reason == "refusal":
                    yield ChatEvent.delta(CHAT_DECLINED)
                    break
                results: list[LlmToolResult] = []
                for call in end.tool_calls:
                    outcome = await self._tools.run(call, client_key=client_key)
                    for event in outcome.events:
                        yield event
                    results.append(
                        LlmToolResult(
                            call_id=call.id,
                            content=outcome.content,
                            is_error=outcome.is_error,
                        )
                    )
                conversation.add_tool_results(results)
            yield ChatEvent.done()
        except LlmRateLimited:
            _log.warning("concierge.chat_failed", reason="rate_limited")
            yield ChatEvent.error(CHAT_BUSY)
        except Exception as exc:
            _log.warning("concierge.chat_failed", reason=type(exc).__name__)
            yield ChatEvent.error(CHAT_UNAVAILABLE)
