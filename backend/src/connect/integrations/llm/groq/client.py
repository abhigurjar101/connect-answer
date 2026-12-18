"""GroqCloud OpenAI-compatible adapters for Connect Answer AI.

Implements:
- `GroqLanguageModel` conforming to `connect.integrations.ports.LanguageModel`
  (Chat Completions, multimodal Vision/OCR via `image_url` data URIs, JSON mode, and tools).
- `GroqPlatformClient` covering Models, Audio (STT/translation/TTS), Files, and Batches APIs
  from https://console.groq.com/docs/models and https://console.groq.com/docs/api-reference.

Errors and logs name the failure and HTTP status only. They never include API keys, prompts,
audio/file payloads, or model answers.
"""

from __future__ import annotations

import base64
import json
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
    LlmToolCall,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
    LlmUsage,
)
from connect.platform.common.errors import IntegrationNotConfigured

_log = structlog.get_logger()

DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_TEXT_MODEL = "openai/gpt-oss-120b"
DEFAULT_VISION_MODEL = "qwen/qwen3.8-27b"
DEFAULT_AUDIO_MODEL = "whisper-large-v3-turbo"
DEFAULT_TTS_MODEL = "canopylabs/orpheus-v1-english"

_TIMEOUT_SECONDS = 120.0
_MAX_OUTPUT_TOKENS = 4096


def clean_base_url(value: str) -> str:
    """Return a clean https base URL without trailing slash, or "" if invalid."""
    parts = urlsplit(value.strip())
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return ""
    path = parts.path.rstrip("/")
    return f"https://{parts.netloc}{path}"


def _count(value: object) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def _usage(payload: dict[str, Any], default_model: str) -> LlmUsage | None:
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
        model=model if isinstance(model, str) and model else default_model,
        input_tokens=_count(counts.get("prompt_tokens")),
        output_tokens=_count(counts.get("completion_tokens")),
        cached_tokens=cached,
    )


def _encode_messages(messages: Sequence[LlmMessage]) -> list[dict[str, Any]]:
    encoded: list[dict[str, Any]] = []
    for msg in messages:
        if msg.images:
            parts: list[dict[str, Any]] = []
            if msg.content:
                parts.append({"type": "text", "text": msg.content})
            for img in msg.images:
                b64 = base64.b64encode(img).decode("ascii")
                parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64}"},
                    }
                )
            encoded.append({"role": msg.role, "content": parts})
        else:
            encoded.append({"role": msg.role, "content": msg.content})
    return encoded


def _encode_tools(tools: Sequence[LlmToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": dict(tool.input_schema),
            },
        }
        for tool in tools
    ]


class GroqConversation:
    """Single or multi-turn Groq Chat Completions conversation supporting text, Vision & tools."""

    def __init__(
        self,
        *,
        send: Any,
        model: str,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> None:
        self._send = send
        self._model = model
        self._system = system
        self._messages = messages
        self._tools = tools or []

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": "system", "content": self._system}, *self._messages],
            "max_completion_tokens": _MAX_OUTPUT_TOKENS,
        }
        if self._tools:
            body["tools"] = self._tools
            body["tool_choice"] = "auto"

        payload = self._send(body)
        usage = _usage(payload, self._model)
        choices = payload.get("choices")
        choice = cast(dict[str, Any], choices[0]) if isinstance(choices, list) and choices else {}
        reason = choice.get("finish_reason")
        message = choice.get("message")
        msg_dict = cast(dict[str, Any], message) if isinstance(message, dict) else {}

        if reason == "content_filter":
            yield LlmTurnEnd(stop_reason="refusal", usage=usage)
            return

        tool_calls = msg_dict.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
            self._messages.append(msg_dict)
            parsed_calls: list[LlmToolCall] = []
            for raw_call in tool_calls:
                if not isinstance(raw_call, dict):
                    continue
                call = cast(dict[str, Any], raw_call)
                fn = cast(dict[str, Any], call.get("function") or {})
                raw_args = fn.get("arguments")
                try:
                    parsed_args = (
                        json.loads(raw_args)
                        if isinstance(raw_args, str) and raw_args.strip()
                        else {}
                    )
                except json.JSONDecodeError:
                    parsed_args = {}
                if not isinstance(parsed_args, dict):
                    parsed_args = {}
                parsed_calls.append(
                    LlmToolCall(
                        id=str(call.get("id") or ""),
                        name=str(fn.get("name") or ""),
                        arguments=cast(dict[str, Any], parsed_args),
                    )
                )
            yield LlmTurnEnd(stop_reason="tool_use", tool_calls=tuple(parsed_calls), usage=usage)
            return

        if reason == "length":
            yield LlmTurnEnd(stop_reason="truncated", usage=usage)
            return

        content = msg_dict.get("content")
        if not isinstance(content, str) or not content.strip():
            raise LlmError("the model returned no text")
        yield LlmTextDelta(text=content)
        yield LlmTurnEnd(stop_reason="end", usage=usage)

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        for result in results:
            self._messages.append(
                {
                    "role": "tool",
                    "tool_call_id": result.call_id,
                    "content": result.content,
                }
            )


class GroqLanguageModel:
    """GroqCloud Chat Completions adapter conforming to `LanguageModel`."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = DEFAULT_TEXT_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.Client | None = None,
    ) -> None:
        self._key = api_key.strip()
        self._model = model.strip() or DEFAULT_TEXT_MODEL
        self._base_url = clean_base_url(base_url) or DEFAULT_BASE_URL
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self._key and self._model and self._base_url)

    @property
    def model(self) -> str:
        return self._model

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._key}",
            "Content-Type": "application/json",
        }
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
            _log.warning("groq.unreachable", error=type(exc).__name__)
            raise LlmError("could not reach GroqCloud") from exc
        status = response.status_code
        if status == 429:
            _log.warning("groq.rate_limited")
            raise LlmRateLimited("GroqCloud is busy, try again in a moment")
        if status >= 400:
            _log.warning("groq.failed", status=status)
            raise LlmError(f"GroqCloud returned {status}")
        try:
            data = response.json()
        except ValueError as exc:
            raise LlmError("GroqCloud returned an unreadable answer") from exc
        if not isinstance(data, dict):
            raise LlmError("GroqCloud returned an unexpected answer")
        return cast(dict[str, Any], data)

    def start(
        self,
        *,
        system: str,
        messages: Sequence[LlmMessage],
        tools: Sequence[LlmToolSpec] = (),
    ) -> GroqConversation:
        if not self.configured:
            raise IntegrationNotConfigured("GroqCloud")
        return GroqConversation(
            send=self._post,
            model=self._model,
            system=system,
            messages=_encode_messages(messages),
            tools=_encode_tools(tools),
        )


class GroqPlatformClient:
    """Direct client for GroqCloud Models, Audio (STT/TTS), Files, and Batches APIs."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.Client | None = None,
    ) -> None:
        self._key = api_key.strip()
        self._base_url = clean_base_url(base_url) or DEFAULT_BASE_URL
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self._key and self._base_url)

    def _headers(self, *, json_body: bool = False) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._key}"}
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_payload: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        files: Any = None,
    ) -> httpx.Response:
        if not self.configured:
            raise IntegrationNotConfigured("GroqCloud")
        url = f"{self._base_url}{path}"
        headers = self._headers(json_body=json_payload is not None)
        try:
            if self._client is not None:
                response = self._client.request(
                    method,
                    url,
                    headers=headers,
                    json=json_payload,
                    data=data,
                    files=files,
                    timeout=_TIMEOUT_SECONDS,
                )
            else:
                with httpx.Client() as client:
                    response = client.request(
                        method,
                        url,
                        headers=headers,
                        json=json_payload,
                        data=data,
                        files=files,
                        timeout=_TIMEOUT_SECONDS,
                    )
        except httpx.HTTPError as exc:
            _log.warning("groq.unreachable", error=type(exc).__name__)
            raise LlmError("could not reach GroqCloud") from exc
        if response.status_code == 429:
            _log.warning("groq.rate_limited")
            raise LlmRateLimited("GroqCloud is busy, try again in a moment")
        if response.status_code >= 400:
            _log.warning("groq.failed", status=response.status_code)
            raise LlmError(f"GroqCloud returned {response.status_code}")
        return response

    def _json(self, response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise LlmError("GroqCloud returned an unreadable answer") from exc
        if not isinstance(payload, dict):
            raise LlmError("GroqCloud returned an unexpected answer")
        return cast(dict[str, Any], payload)

    # --- Models API ---
    def list_models(self) -> list[dict[str, Any]]:
        payload = self._json(self._request("GET", "/models"))
        data = payload.get("data")
        return cast(list[dict[str, Any]], data) if isinstance(data, list) else []

    def retrieve_model(self, model_id: str) -> dict[str, Any]:
        return self._json(self._request("GET", f"/models/{model_id}"))

    # --- Audio API ---
    def transcribe_audio(
        self,
        *,
        audio_bytes: bytes,
        filename: str = "audio.mp3",
        model: str = DEFAULT_AUDIO_MODEL,
        language: str | None = None,
        response_format: str = "verbose_json",
    ) -> dict[str, Any]:
        form: dict[str, Any] = {"model": model, "response_format": response_format}
        if language:
            form["language"] = language
        return self._json(
            self._request(
                "POST",
                "/audio/transcriptions",
                data=form,
                files={"file": (filename, audio_bytes)},
            )
        )

    def translate_audio(
        self,
        *,
        audio_bytes: bytes,
        filename: str = "audio.mp3",
        model: str = "whisper-large-v3",
        response_format: str = "json",
    ) -> dict[str, Any]:
        return self._json(
            self._request(
                "POST",
                "/audio/translations",
                data={"model": model, "response_format": response_format},
                files={"file": (filename, audio_bytes)},
            )
        )

    def create_speech(
        self,
        *,
        text: str,
        voice: str = "autumn",
        model: str = DEFAULT_TTS_MODEL,
        response_format: str = "wav",
    ) -> bytes:
        response = self._request(
            "POST",
            "/audio/speech",
            json_payload={
                "model": model,
                "input": text,
                "voice": voice,
                "response_format": response_format,
            },
        )
        return response.content

    # --- Files API ---
    def upload_file(
        self,
        *,
        content: bytes,
        filename: str = "batch.jsonl",
        purpose: str = "batch",
    ) -> dict[str, Any]:
        return self._json(
            self._request(
                "POST",
                "/files",
                data={"purpose": purpose},
                files={"file": (filename, content, "application/jsonl")},
            )
        )

    def list_files(self) -> list[dict[str, Any]]:
        payload = self._json(self._request("GET", "/files"))
        data = payload.get("data")
        return cast(list[dict[str, Any]], data) if isinstance(data, list) else []

    def retrieve_file(self, file_id: str) -> dict[str, Any]:
        return self._json(self._request("GET", f"/files/{file_id}"))

    def download_file(self, file_id: str) -> bytes:
        return self._request("GET", f"/files/{file_id}/content").content

    def delete_file(self, file_id: str) -> dict[str, Any]:
        return self._json(self._request("DELETE", f"/files/{file_id}"))

    # --- Batches API ---
    def create_batch(
        self,
        *,
        input_file_id: str,
        endpoint: str = "/v1/chat/completions",
        completion_window: str = "24h",
    ) -> dict[str, Any]:
        return self._json(
            self._request(
                "POST",
                "/batches",
                json_payload={
                    "input_file_id": input_file_id,
                    "endpoint": endpoint,
                    "completion_window": completion_window,
                },
            )
        )

    def retrieve_batch(self, batch_id: str) -> dict[str, Any]:
        return self._json(self._request("GET", f"/batches/{batch_id}"))

    def list_batches(self) -> list[dict[str, Any]]:
        payload = self._json(self._request("GET", "/batches"))
        data = payload.get("data")
        return cast(list[dict[str, Any]], data) if isinstance(data, list) else []

    def cancel_batch(self, batch_id: str) -> dict[str, Any]:
        return self._json(self._request("POST", f"/batches/{batch_id}/cancel"))

    # --- Responses API (Beta) ---
    def create_response(
        self,
        *,
        input_text: str,
        model: str = DEFAULT_TEXT_MODEL,
        instructions: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": model, "input": input_text}
        if instructions:
            payload["instructions"] = instructions
        return self._json(self._request("POST", "/responses", json_payload=payload))

    # --- Prompt Safety / Guardrail API ---
    def check_prompt_safety(
        self,
        *,
        text: str,
        model: str = "meta-llama/llama-prompt-guard-2-86m",
    ) -> dict[str, Any]:
        return self._json(
            self._request(
                "POST",
                "/chat/completions",
                json_payload={
                    "model": model,
                    "messages": [{"role": "user", "content": text}],
                    "max_completion_tokens": 64,
                },
            )
        )
