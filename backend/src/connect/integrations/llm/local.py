"""A language model for a developer's machine and tests: no outside call.

`RecordsEchoModel` asks the first tool it is offered with the person's last question, then
answers by listing what the tool returned, each with its mark ([R1]...). It shows the
copilot's whole path (tools, permissions, citations) without a vendor.
"""

from __future__ import annotations

import re
from collections.abc import Generator, Sequence

from connect.integrations.ports import (
    LlmMessage,
    LlmTextDelta,
    LlmToolCall,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
    LlmUsage,
)

_LINE = re.compile(r"^\[(R\d+)\] (.+?):", re.MULTILINE)


class _EchoConversation:
    def __init__(self, tools: Sequence[LlmToolSpec], messages: Sequence[LlmMessage]) -> None:
        self._tools = list(tools)
        self._question = next((m.content for m in reversed(messages) if m.role == "user"), "")
        self._results: list[LlmToolResult] = []
        self._asked = False

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        usage = LlmUsage(model="local-echo", input_tokens=0, output_tokens=0)
        if not self._asked and self._tools:
            self._asked = True
            words = [w for w in re.findall(r"[A-Za-z0-9-]+", self._question) if len(w) > 2]
            query = words[-1] if words else self._question
            yield LlmTurnEnd(
                stop_reason="tool_use",
                tool_calls=tuple(
                    LlmToolCall(id=f"call-{n}", name=tool.name, arguments={"query": query})
                    for n, tool in enumerate(self._tools[:3])
                ),
                usage=usage,
            )
            return
        lines = [
            f"{label} [{ref}]."
            for result in self._results
            for ref, label in _LINE.findall(result.content)
        ]
        yield LlmTextDelta("Here is what I found: " + " ".join(lines) if lines else "")
        yield LlmTurnEnd(stop_reason="end", usage=usage)

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        self._results.extend(results)


class RecordsEchoModel:
    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> _EchoConversation:
        return _EchoConversation(tools, messages)
