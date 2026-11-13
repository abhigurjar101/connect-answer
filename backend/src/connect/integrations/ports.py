"""Vendor-neutral integration ports.

Modules depend on these protocols. Vendor packages live beside them and are
constructed by the hosts.
"""

from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol


class ObjectStore(Protocol):
    def put(self, *, key: str, data: bytes, content_type: str) -> str: ...

    def get(self, *, key: str) -> bytes: ...


class EmailSender(Protocol):
    def send(self, *, to: str, subject: str, body: str) -> str: ...


class Telephony(Protocol):
    def place_call(self, *, to: str, from_number: str) -> str: ...


class Payments(Protocol):
    def charge(self, *, amount_cents: int, currency: str, reference: str) -> str: ...


LlmRole = Literal["user", "assistant"]
LlmStopReason = Literal["end", "tool_use", "refusal", "truncated"]


@dataclass(frozen=True, slots=True)
class LlmMessage:
    role: LlmRole
    content: str


@dataclass(frozen=True, slots=True)
class LlmToolSpec:
    name: str
    description: str
    input_schema: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class LlmTextDelta:
    text: str


@dataclass(frozen=True, slots=True)
class LlmToolCall:
    id: str
    name: str
    arguments: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class LlmTurnEnd:
    """Last item of a turn. `tool_calls` is set only when `stop_reason` is `tool_use`."""

    stop_reason: LlmStopReason
    tool_calls: tuple[LlmToolCall, ...] = ()


@dataclass(frozen=True, slots=True)
class LlmToolResult:
    call_id: str
    content: str
    is_error: bool = False


class LlmError(Exception):
    """The model could not produce a turn."""


class LlmRateLimited(LlmError):
    """The vendor is throttling requests."""


class LlmMalformedOutput(LlmError):
    """The model produced a tool call that could not be parsed. The turn may be re-issued."""


class LlmConversation(Protocol):
    """One conversation. The adapter keeps the vendor's own message history."""

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd, None, None]:
        """Yield text as it is generated, then exactly one `LlmTurnEnd`."""
        ...

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        """Answer every tool call of the last turn before the next `stream_turn`."""
        ...


class LanguageModel(Protocol):
    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> LlmConversation: ...
