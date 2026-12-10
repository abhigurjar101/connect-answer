"""A language model for the AI agents on a developer's machine and in tests: no outside
call. It answers with the draft the agent's code wrote (between BEGIN DRAFT and END DRAFT
in the last message), so the agents' whole path (permissions, citations, approval) runs
without a vendor."""

from __future__ import annotations

from collections.abc import Generator, Sequence

from connect.integrations.ports import (
    LlmMessage,
    LlmTextDelta,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
    LlmUsage,
)


def _draft(text: str) -> str:
    start = text.find("BEGIN DRAFT")
    end = text.find("END DRAFT")
    if start < 0 or end < start:
        return ""
    return text[start + len("BEGIN DRAFT") : end].strip()


class _DraftConversation:
    def __init__(self, messages: Sequence[LlmMessage]) -> None:
        last = next((m.content for m in reversed(messages) if m.role == "user"), "")
        self._answer = _draft(last)

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        if self._answer:
            yield LlmTextDelta(self._answer)
        yield LlmTurnEnd(
            stop_reason="end",
            usage=LlmUsage(model="local-drafts", input_tokens=0, output_tokens=0),
        )

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        return None


class DraftEchoModel:
    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> _DraftConversation:
        return _DraftConversation(messages)
