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
from connect.modules.concierge.application.ports import LeadRecord, LeadSource, VoiceCallRecord
from connect.modules.concierge.domain.contact import LEAD_DELIVERY_UNAVAILABLE
from connect.modules.concierge.domain.errors import LeadDeliveryError, LeadStorageError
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

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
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
        self.voice_calls: list[tuple[str, str]] = []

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

    def voice_call_requested(self, *, reference: UUID, first_name: str, phone: str) -> None:
        del reference
        if self.fail:
            raise LeadDeliveryError(LEAD_DELIVERY_UNAVAILABLE)
        self.voice_calls.append((first_name, phone))


class FakeVoiceAgent:
    """Records the calls it was asked to place. Set `error` to make it fail."""

    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.placed: list[tuple[str, str, str]] = []

    def place_call(self, *, to: str, first_message: str, reference: str) -> str:
        if self.error is not None:
            raise self.error
        self.placed.append((to, first_message, reference))
        return f"call-{len(self.placed)}"


class MemoryVoiceLog:
    def __init__(self) -> None:
        self.records: dict[UUID, VoiceCallRecord] = {}
        self.status: dict[UUID, str] = {}
        self.provider_ids: dict[UUID, str] = {}
        self.failures: dict[UUID, str] = {}

    async def add(self, record: VoiceCallRecord) -> None:
        self.records[record.id] = record
        self.status[record.id] = "requested"

    async def mark_placed(self, *, reference: UUID, provider_call_id: str) -> None:
        self.status[reference] = "placed"
        self.provider_ids[reference] = provider_call_id

    async def mark_failed(self, *, reference: UUID, reason: str) -> None:
        self.status[reference] = "failed"
        self.failures[reference] = reason

    def _counted(self, since: datetime) -> list[VoiceCallRecord]:
        return [
            record
            for record in self.records.values()
            if self.status[record.id] != "failed" and record.consented_at >= since
        ]

    async def count_for_phone_since(self, phone: str, since: datetime) -> int:
        return sum(1 for record in self._counted(since) if record.phone == phone)

    async def count_since(self, since: datetime) -> int:
        return len(self._counted(since))


class MemoryLeadStore:
    """The saved leads. Set `fail` to make saving raise, as a database outage would."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.records: dict[UUID, LeadRecord] = {}
        self.notified: dict[UUID, datetime] = {}

    async def add(self, record: LeadRecord) -> None:
        if self.fail:
            raise LeadStorageError("down")
        self.records[record.id] = record

    async def mark_notified(self, *, reference: UUID, at: datetime) -> None:
        if self.fail:
            raise LeadStorageError("down")
        self.notified[reference] = at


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
