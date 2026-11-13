"""In-memory ports for concierge tests. No network and no real people."""

from collections.abc import Generator, Sequence
from datetime import datetime, timedelta
from uuid import UUID

from connect.integrations.ports import (
    LlmMessage,
    LlmTextDelta,
    LlmToolCall,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
)
from connect.modules.concierge.application.ports import LeadSource
from connect.modules.concierge.domain.contact import LEAD_DELIVERY_UNAVAILABLE
from connect.modules.concierge.domain.errors import LeadDeliveryError
from connect.modules.concierge.domain.lead import CallDetails, Lead
from connect.modules.concierge.domain.slots import Slot
from connect.platform.common.errors import IntegrationNotConfigured

Turn = list[LlmTextDelta | LlmTurnEnd] | Exception


def says(text: str) -> list[LlmTextDelta | LlmTurnEnd]:
    """A turn that streams `text` and ends."""
    return [LlmTextDelta(text=text), LlmTurnEnd(stop_reason="end")]


def calls(name: str, arguments: dict[str, object]) -> list[LlmTextDelta | LlmTurnEnd]:
    """A turn that asks for one tool."""
    call = LlmToolCall(id=f"call-{name}", name=name, arguments=arguments)
    return [LlmTurnEnd(stop_reason="tool_use", tool_calls=(call,))]


class FakeConversation:
    def __init__(self, turns: list[Turn]) -> None:
        self._turns = turns
        self.turns_started = 0
        self.tool_results: list[LlmToolResult] = []

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd, None, None]:
        self.turns_started += 1
        turn = self._turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        yield from turn

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        self.tool_results.extend(results)


class FakeLanguageModel:
    """Plays scripted turns. A turn that is an exception is raised instead."""

    def __init__(self, *turns: Turn) -> None:
        self.conversation = FakeConversation(list(turns))
        self.system = ""
        self.tools: list[LlmToolSpec] = []
        self.messages: list[LlmMessage] = []

    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> FakeConversation:
        self.system = system
        self.tools = list(tools)
        self.messages = list(messages)
        return self.conversation


class UnconfiguredLanguageModel:
    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> FakeConversation:
        del system, tools, messages
        raise IntegrationNotConfigured("the language model is not configured")


class MemoryNotifier:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.leads: list[tuple[LeadSource, Lead]] = []
        self.call_requests: list[tuple[Slot, CallDetails]] = []

    def lead_received(self, *, reference: UUID, source: LeadSource, lead: Lead) -> None:
        del reference
        if self.fail:
            raise LeadDeliveryError(LEAD_DELIVERY_UNAVAILABLE)
        self.leads.append((source, lead))

    def call_requested(self, *, reference: UUID, slot: Slot, details: CallDetails) -> None:
        del reference
        if self.fail:
            raise LeadDeliveryError(LEAD_DELIVERY_UNAVAILABLE)
        self.call_requests.append((slot, details))


class MemoryEmailSender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, *, to: str, subject: str, body: str) -> str:
        self.sent.append((to, subject, body))
        return f"message-{len(self.sent)}"


class ManualClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now = self.now + delta
