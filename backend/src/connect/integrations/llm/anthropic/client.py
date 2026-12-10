"""Anthropic Messages API adapter for the language-model port."""

from collections.abc import Generator, Sequence
from typing import Any

import anthropic

from connect.integrations.ports import (
    LlmConversation,
    LlmError,
    LlmMalformedOutput,
    LlmMessage,
    LlmRateLimited,
    LlmTextDelta,
    LlmToolCall,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
    LlmUsage,
)
from connect.platform.common.errors import IntegrationNotConfigured

# A policy decline is re-run by the API on a fallback model inside the same request.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_MAX_TOKENS = 8000
_TIMEOUT_SECONDS = 120.0


def _arguments(value: object) -> dict[str, object]:
    if isinstance(value, dict):
        return {str(key): item for key, item in value.items()}
    return {}


def _count(value: object) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def _usage(message: Any, asked: str) -> LlmUsage | None:
    """The turn's tokens. Anthropic counts cache reads and writes apart from the rest of
    the input; the port counts every input token, with the cache reads as `cached`."""
    usage = getattr(message, "usage", None)
    if usage is None:
        return None
    cached = _count(getattr(usage, "cache_read_input_tokens", 0))
    written = _count(getattr(usage, "cache_creation_input_tokens", 0))
    model = getattr(message, "model", None)
    return LlmUsage(
        model=model if isinstance(model, str) and model else asked,
        input_tokens=_count(getattr(usage, "input_tokens", 0)) + cached + written,
        output_tokens=_count(getattr(usage, "output_tokens", 0)),
        cached_tokens=cached,
    )


def _replayable(content: Sequence[Any]) -> list[Any]:
    """Blocks that may be sent back to the API.

    After a fallback, only text from before the last `fallback` block is echoed.
    Without one, every block is returned unchanged, thinking included.
    """
    boundary = max(
        (index for index, block in enumerate(content) if block.type == "fallback"),
        default=-1,
    )
    return [
        block for index, block in enumerate(content) if index >= boundary or block.type == "text"
    ]


class AnthropicConversation:
    def __init__(
        self,
        *,
        client: anthropic.Anthropic,
        model: str,
        system: str,
        tools: list[Any],
        messages: list[Any],
    ) -> None:
        self._client = client
        self._model = model
        self._system = system
        self._tools = tools
        self._messages = messages

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        try:
            with self._client.beta.messages.stream(
                model=self._model,
                max_tokens=_MAX_TOKENS,
                output_config={"effort": "low"},
                betas=[_FALLBACK_BETA],
                fallbacks="default",
                cache_control={"type": "ephemeral"},
                system=self._system,
                tools=self._tools,
                messages=self._messages,
            ) as stream:
                for event in stream:
                    if event.type == "text":
                        yield LlmTextDelta(text=event.text)
                message = stream.get_final_message()
        except ValueError as exc:
            # Tool inputs stream eagerly. JSON the SDK cannot parse surfaces here.
            raise LlmMalformedOutput("tool input could not be parsed") from exc
        except anthropic.RateLimitError as exc:
            raise LlmRateLimited("rate limited") from exc
        except anthropic.APIStatusError as exc:
            raise LlmError(f"API status {exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise LlmError("API connection failed") from exc
        except anthropic.APIError as exc:
            raise LlmError("API request failed") from exc

        usage = _usage(message, self._model)
        if message.stop_reason == "refusal":
            yield LlmTurnEnd(stop_reason="refusal", usage=usage)
            return
        if message.stop_reason == "max_tokens":
            # A truncated tool input parses as a partial object. It is not run.
            yield LlmTurnEnd(stop_reason="truncated", usage=usage)
            return
        content = _replayable(message.content)
        calls = tuple(
            LlmToolCall(id=block.id, name=block.name, arguments=_arguments(block.input))
            for block in content
            if block.type == "tool_use"
        )
        if message.stop_reason != "tool_use" or not calls:
            yield LlmTurnEnd(stop_reason="end", usage=usage)
            return
        self._messages.append({"role": "assistant", "content": content})
        yield LlmTurnEnd(stop_reason="tool_use", tool_calls=calls, usage=usage)

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        self._messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": result.call_id,
                        "content": result.content,
                        "is_error": result.is_error,
                    }
                    for result in results
                ],
            }
        )


class AnthropicLanguageModel:
    def __init__(self, *, api_key: str, model: str) -> None:
        self._model = model
        self._client = (
            anthropic.Anthropic(api_key=api_key, timeout=_TIMEOUT_SECONDS) if api_key else None
        )

    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> LlmConversation:
        if self._client is None or not self._model:
            raise IntegrationNotConfigured("Anthropic is not configured")
        if any(item.images for item in messages):
            # Pictures here may be patient documents, which go only to our own Azure model.
            raise LlmError("this model is not given images")
        return AnthropicConversation(
            client=self._client,
            model=self._model,
            system=system,
            tools=[
                {
                    "name": tool.name,
                    "description": tool.description,
                    # Inputs stream as generated and are not validated by the API.
                    # The caller validates them before acting.
                    "eager_input_streaming": True,
                    "input_schema": dict(tool.input_schema),
                }
                for tool in tools
            ],
            messages=[{"role": item.role, "content": item.content} for item in messages],
        )
