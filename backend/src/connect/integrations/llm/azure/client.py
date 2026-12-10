"""Azure OpenAI adapter for the language-model port.

Calls the Chat Completions API of one Azure OpenAI deployment:
`POST {endpoint}/openai/deployments/{deployment}/chat/completions?api-version=...`
with the resource's `api-key`. It answers in one piece (no streaming) and offers no tools,
which is all Sam's Brain, drafts and reports need. The public concierge, which uses tools,
stays on its own model.

A message with images is sent as content parts: the text, then one `image_url` part per
image with the PNG as a `data:` address, the standard chat-completions shape for a model
that reads pictures. The deployment must be such a model.

Errors and logs name the failure and the HTTP status only. They never include the key, the
prompt, or the model's answer.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Generator, Sequence
from typing import Any, cast
from urllib.parse import urlsplit

import httpx
import structlog

from connect.integrations.ports import (
    LlmError,
    LlmMessage,
    LlmRateLimited,
    LlmTextDelta,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
    LlmUsage,
)
from connect.platform.common.errors import IntegrationNotConfigured

_log = structlog.get_logger()

DEFAULT_API_VERSION = "2024-10-21"
_TIMEOUT_SECONDS = 120.0
_MAX_OUTPUT_TOKENS = 4000
# Reasoning models (gpt-5, o1, o3, o4) spend part of the limit thinking before they answer,
# so they get more room and are asked to think briefly.
_REASONING_OUTPUT_TOKENS = 16000
_REASONING = re.compile(r"^(gpt-5|o1|o3|o4)", re.IGNORECASE)
# A deployment name is a path segment: letters, digits, dots, dashes and underscores only.
_DEPLOYMENT = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_API_VERSION = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}(-preview)?$")


def clean_endpoint(value: str) -> str:
    """The resource address without a trailing slash, or "" when it is not usable. Only
    https is accepted, so the key is never sent in the clear."""
    parts = urlsplit(value.strip())
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return ""
    return f"https://{parts.netloc}".rstrip("/")


def _count(value: object) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def _usage(payload: dict[str, Any], deployment: str) -> LlmUsage | None:
    """The answer's tokens: `prompt_tokens` counts every input token, cached ones too."""
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return None
    counts = cast(dict[str, Any], usage)
    details = counts.get("prompt_tokens_details")
    cached = (
        _count(cast(dict[str, Any], details).get("cached_tokens"))
        if isinstance(details, dict)
        else 0
    )
    model = payload.get("model")
    return LlmUsage(
        model=model if isinstance(model, str) and model else deployment,
        input_tokens=_count(counts.get("prompt_tokens")),
        output_tokens=_count(counts.get("completion_tokens")),
        cached_tokens=cached,
    )


class AzureConversation:
    def __init__(
        self,
        *,
        send: Any,
        system: str,
        messages: list[dict[str, Any]],
        reasoning: bool = False,
        deployment: str = "",
    ) -> None:
        self._send = send
        self._deployment = deployment
        self._reasoning = reasoning
        self._system = system
        self._messages = messages

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        body: dict[str, Any] = {
            "messages": [{"role": "system", "content": self._system}, *self._messages],
            "max_completion_tokens": (
                _REASONING_OUTPUT_TOKENS if self._reasoning else _MAX_OUTPUT_TOKENS
            ),
        }
        if self._reasoning:
            body["reasoning_effort"] = "low"
        payload = self._send(body)
        usage = _usage(payload, self._deployment)
        choices = payload.get("choices")
        choice = cast(dict[str, Any], choices[0]) if isinstance(choices, list) and choices else {}
        reason = choice.get("finish_reason")
        message = choice.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if reason == "content_filter":
            yield LlmTurnEnd(stop_reason="refusal", usage=usage)
            return
        if reason == "length":
            yield LlmTurnEnd(stop_reason="truncated", usage=usage)
            return
        if not isinstance(content, str) or not content.strip():
            raise LlmError("the model returned no text")
        yield LlmTextDelta(text=content)
        yield LlmTurnEnd(stop_reason="end", usage=usage)

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        raise LlmError("this model is used without tools")


class AzureOpenAiLanguageModel:
    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        deployment: str,
        api_version: str = DEFAULT_API_VERSION,
        client: httpx.Client | None = None,
    ) -> None:
        self._endpoint = clean_endpoint(endpoint)
        self._key = api_key.strip()
        self._deployment = deployment.strip()
        self._version = api_version.strip() or DEFAULT_API_VERSION
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(
            self._endpoint
            and self._key
            and _DEPLOYMENT.match(self._deployment)
            and _API_VERSION.match(self._version)
        )

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        url = (
            f"{self._endpoint}/openai/deployments/{self._deployment}/chat/completions"
            f"?api-version={self._version}"
        )
        headers = {"api-key": self._key, "content-type": "application/json"}
        try:
            if self._client is not None:
                response = self._client.post(
                    url, json=body, headers=headers, timeout=_TIMEOUT_SECONDS
                )
            else:
                with httpx.Client() as client:
                    response = client.post(
                        url, json=body, headers=headers, timeout=_TIMEOUT_SECONDS
                    )
        except httpx.HTTPError as exc:
            _log.warning("azure_openai.unreachable", error=type(exc).__name__)
            raise LlmError("could not reach Azure OpenAI") from exc
        status = response.status_code
        if status == 429:
            raise LlmRateLimited("rate limited")
        if status >= 300:
            _log.warning("azure_openai.failed", status=status)
            raise LlmError(f"Azure OpenAI answered {status}")
        try:
            data = response.json()
        except ValueError as exc:
            raise LlmError("Azure OpenAI sent an unreadable answer") from exc
        if not isinstance(data, dict):
            raise LlmError("Azure OpenAI sent an unexpected answer")
        return cast(dict[str, Any], data)

    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> AzureConversation:
        if not self.configured:
            raise IntegrationNotConfigured("Azure OpenAI is not configured")
        if tools:
            raise LlmError("this model is used without tools")
        return AzureConversation(
            send=self._post,
            system=system,
            messages=[_message(item) for item in messages],
            reasoning=bool(_REASONING.match(self._deployment)),
            deployment=self._deployment,
        )


def _message(item: LlmMessage) -> dict[str, Any]:
    if not item.images:
        return {"role": item.role, "content": item.content}
    if item.role != "user":
        raise LlmError("only a user message can carry images")
    parts: list[dict[str, Any]] = [{"type": "text", "text": item.content}]
    for image in item.images:
        address = "data:image/png;base64," + base64.b64encode(image).decode("ascii")
        parts.append({"type": "image_url", "image_url": {"url": address, "detail": "high"}})
    return {"role": item.role, "content": parts}
