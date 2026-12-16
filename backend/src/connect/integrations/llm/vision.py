"""Multimodal Vision & OCR document-analysis language model adapters.

Supports Gemini (`gemini-2.5-pro` / `gemini-2.5-flash`), OpenAI (`gpt-4.1` / `gpt-4o`),
Anthropic Claude Vision (`claude-sonnet-4-5`), and local Ollama Vision models via the
standard `LanguageModel` port (`LlmMessage.images`).
"""

from __future__ import annotations

import base64
from collections.abc import Generator, Sequence
from typing import Any, cast

import anthropic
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
_TIMEOUT_SECONDS = 120.0
_VISION_HINTS = ("vl", "vision", "llava", "minicpm-v", "gemma3", "pixtral", "mistral-small3")


class _SingleTurnConversation:
    def __init__(self, *, text: str, usage: LlmUsage | None = None) -> None:
        self._text = text
        self._usage = usage

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        if not self._text.strip():
            raise LlmError("the vision model returned no text")
        yield LlmTextDelta(text=self._text)
        yield LlmTurnEnd(stop_reason="end", usage=self._usage)

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        del results
        raise LlmError("this model is used without tools")


class GeminiVisionLanguageModel:
    """Google Gemini multimodal adapter (`generateContent` with inline PNG page images)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-flash",
        client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key.strip()
        self._model = model.strip() or "gemini-2.5-flash"
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self._api_key and self._model)

    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> _SingleTurnConversation:
        if not self.configured:
            raise IntegrationNotConfigured("Gemini API is not configured")
        if tools:
            raise LlmError("this model is used without tools")

        contents: list[dict[str, Any]] = []
        for item in messages:
            parts: list[dict[str, Any]] = [{"text": item.content}]
            for img in item.images:
                parts.append(
                    {
                        "inline_data": {
                            "mime_type": "image/png",
                            "data": base64.b64encode(img).decode("ascii"),
                        }
                    }
                )
            role = "model" if item.role == "assistant" else "user"
            contents.append({"role": role, "parts": parts})

        body: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 8192},
        }
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self._model}:generateContent"
        )
        headers = {"x-goog-api-key": self._api_key, "content-type": "application/json"}
        try:
            if self._client is not None:
                resp = self._client.post(url, json=body, headers=headers, timeout=_TIMEOUT_SECONDS)
            else:
                with httpx.Client() as client:
                    resp = client.post(url, json=body, headers=headers, timeout=_TIMEOUT_SECONDS)
        except httpx.HTTPError as exc:
            _log.warning("gemini.unreachable", error=type(exc).__name__)
            raise LlmError("could not reach Gemini API") from exc

        if resp.status_code == 429:
            raise LlmRateLimited("Gemini rate limited")
        if resp.status_code >= 300:
            _log.warning("gemini.failed", status=resp.status_code)
            raise LlmError(f"Gemini answered {resp.status_code}")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise LlmError("Gemini returned invalid JSON") from exc

        candidates = payload.get("candidates") or []
        parts_out = (
            candidates[0].get("content", {}).get("parts", [])
            if isinstance(candidates, list) and candidates
            else []
        )
        text = "".join(str(p.get("text", "")) for p in parts_out if isinstance(p, dict))
        meta = payload.get("usageMetadata") or {}
        usage = LlmUsage(
            model=self._model,
            input_tokens=int(meta.get("promptTokenCount", 0) or 0),
            output_tokens=int(meta.get("candidatesTokenCount", 0) or 0),
        )
        return _SingleTurnConversation(text=text, usage=usage)


class OpenAiVisionLanguageModel:
    """OpenAI Chat Completions multimodal adapter (`gpt-4.1` / `gpt-4o` with high-detail images)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gpt-4.1",
        base_url: str = "https://api.openai.com/v1",
        client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key.strip()
        self._model = model.strip() or "gpt-4.1"
        self._base_url = base_url.rstrip("/")
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self._api_key and self._model)

    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> _SingleTurnConversation:
        if not self.configured:
            raise IntegrationNotConfigured("OpenAI API is not configured")
        if tools:
            raise LlmError("this model is used without tools")

        encoded_msgs: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for item in messages:
            if not item.images:
                encoded_msgs.append({"role": item.role, "content": item.content})
                continue
            parts: list[dict[str, Any]] = [{"type": "text", "text": item.content}]
            for img in item.images:
                url = "data:image/png;base64," + base64.b64encode(img).decode("ascii")
                parts.append({"type": "image_url", "image_url": {"url": url, "detail": "high"}})
            encoded_msgs.append({"role": item.role, "content": parts})

        body = {
            "model": self._model,
            "messages": encoded_msgs,
            "temperature": 0.1,
            "max_tokens": 4096,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        try:
            if self._client is not None:
                resp = self._client.post(
                    f"{self._base_url}/chat/completions",
                    json=body,
                    headers=headers,
                    timeout=_TIMEOUT_SECONDS,
                )
            else:
                with httpx.Client() as client:
                    resp = client.post(
                        f"{self._base_url}/chat/completions",
                        json=body,
                        headers=headers,
                        timeout=_TIMEOUT_SECONDS,
                    )
        except httpx.HTTPError as exc:
            raise LlmError("could not reach OpenAI API") from exc

        if resp.status_code == 429:
            raise LlmRateLimited("OpenAI rate limited")
        if resp.status_code >= 300:
            raise LlmError(f"OpenAI answered {resp.status_code}")

        payload = resp.json()
        choices = payload.get("choices") or []
        content = ""
        if isinstance(choices, list) and choices:
            msg = choices[0].get("message", {})
            if isinstance(msg, dict):
                content = str(msg.get("content", ""))
        raw_usage = payload.get("usage") or {}
        usage = LlmUsage(
            model=str(payload.get("model") or self._model),
            input_tokens=int(raw_usage.get("prompt_tokens", 0) or 0),
            output_tokens=int(raw_usage.get("completion_tokens", 0) or 0),
        )
        return _SingleTurnConversation(text=content, usage=usage)


class AnthropicVisionLanguageModel:
    """Anthropic Claude multimodal adapter dedicated to document/image import extraction."""

    def __init__(self, *, api_key: str, model: str = "claude-sonnet-4-5") -> None:
        self._model = model.strip() or "claude-sonnet-4-5"
        self._client = (
            anthropic.Anthropic(api_key=api_key.strip(), timeout=_TIMEOUT_SECONDS)
            if api_key.strip()
            else None
        )

    @property
    def configured(self) -> bool:
        return self._client is not None and bool(self._model)

    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> _SingleTurnConversation:
        if self._client is None:
            raise IntegrationNotConfigured("Anthropic is not configured")
        if tools:
            raise LlmError("this model is used without tools")

        formatted: list[Any] = []
        for item in messages:
            if not item.images:
                formatted.append({"role": item.role, "content": item.content})
                continue
            blocks: list[dict[str, Any]] = []
            for img in item.images:
                blocks.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": base64.b64encode(img).decode("ascii"),
                        },
                    }
                )
            blocks.append({"type": "text", "text": item.content})
            formatted.append({"role": item.role, "content": blocks})

        try:
            resp = self._client.messages.create(
                model=self._model,
                max_tokens=4096,
                system=system,
                messages=formatted,
            )
        except anthropic.RateLimitError as exc:
            raise LlmRateLimited("Anthropic rate limited") from exc
        except anthropic.APIError as exc:
            raise LlmError("Anthropic vision request failed") from exc

        text = "".join(
            cast(str, getattr(block, "text", ""))
            for block in resp.content
            if getattr(block, "type", "") == "text"
        )
        usage_obj = getattr(resp, "usage", None)
        usage = (
            LlmUsage(
                model=str(getattr(resp, "model", "") or self._model),
                input_tokens=int(getattr(usage_obj, "input_tokens", 0) or 0),
                output_tokens=int(getattr(usage_obj, "output_tokens", 0) or 0),
            )
            if usage_obj is not None
            else None
        )
        return _SingleTurnConversation(text=text, usage=usage)


class OllamaVisionLanguageModel:
    """Local Ollama multimodal adapter (`qwen2.5vl`, `llama3.2-vision`, `gemma3`, etc.)."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "",
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model.strip()
        self._client = client

    def resolve_model(self) -> str:
        if self._model:
            return self._model
        try:
            with httpx.Client(timeout=2.0) as client:
                resp = client.get(f"{self._base_url}/api/tags")
            if resp.status_code != 200:
                return ""
            models = resp.json().get("models", [])
            names = [str(m.get("name", "")) for m in models if isinstance(m, dict)]
            for hint in _VISION_HINTS:
                for name in names:
                    if hint in name.lower():
                        self._model = name
                        return name
            return ""
        except Exception:
            return ""

    @property
    def configured(self) -> bool:
        return bool(self.resolve_model())

    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> _SingleTurnConversation:
        model_name = self.resolve_model()
        if not model_name:
            raise IntegrationNotConfigured("No local Ollama vision model is available")
        if tools:
            raise LlmError("this model is used without tools")

        encoded: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for item in messages:
            msg: dict[str, Any] = {"role": item.role, "content": item.content}
            if item.images:
                msg["images"] = [base64.b64encode(img).decode("ascii") for img in item.images]
            encoded.append(msg)

        body = {"model": model_name, "messages": encoded, "stream": False}
        try:
            if self._client is not None:
                resp = self._client.post(
                    f"{self._base_url}/api/chat", json=body, timeout=_TIMEOUT_SECONDS
                )
            else:
                with httpx.Client() as client:
                    resp = client.post(
                        f"{self._base_url}/api/chat", json=body, timeout=_TIMEOUT_SECONDS
                    )
        except httpx.HTTPError as exc:
            raise LlmError("could not reach local Ollama") from exc

        if resp.status_code >= 300:
            raise LlmError(f"Ollama answered {resp.status_code}")
        payload = resp.json()
        msg_obj = payload.get("message") or {}
        text = str(msg_obj.get("content", "")) if isinstance(msg_obj, dict) else ""
        return _SingleTurnConversation(
            text=text,
            usage=LlmUsage(
                model=model_name,
                input_tokens=int(payload.get("prompt_eval_count", 0) or 0),
                output_tokens=int(payload.get("eval_count", 0) or 0),
            ),
        )
