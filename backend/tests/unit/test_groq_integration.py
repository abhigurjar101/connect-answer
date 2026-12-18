from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from connect.composition.ai.wiring import (
    azure_model,
    concierge_model,
    outreach_model,
    outreach_provider,
)
from connect.composition.importing.wiring import build_importing_model
from connect.integrations.llm.groq.client import (
    DEFAULT_TEXT_MODEL,
    DEFAULT_VISION_MODEL,
    GroqLanguageModel,
    GroqPlatformClient,
)
from connect.integrations.ports import (
    LlmMessage,
    LlmRateLimited,
    LlmTextDelta,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
)
from connect.platform.config.settings import Settings


def test_groq_language_model_text_vision_and_tools() -> None:
    captured_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer gsk_test_secret_123"
        body = json.loads(request.content.decode("utf-8"))
        captured_bodies.append(body)
        if len(captured_bodies) == 1:
            return httpx.Response(
                200,
                json={
                    "model": DEFAULT_TEXT_MODEL,
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "lookup_plan",
                                            "arguments": '{"code": "PRO"}',
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 8},
                },
            )
        return httpx.Response(
            200,
            json={
                "model": DEFAULT_VISION_MODEL,
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"ok": true}'},
                    }
                ],
                "usage": {"prompt_tokens": 2048, "completion_tokens": 10},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    model = GroqLanguageModel(api_key="gsk_test_secret_123", client=client)

    # Turn 1: tool call + tool result + final answer
    conv = model.start(
        system="You are helpful.",
        messages=[LlmMessage(role="user", content="Check plan PRO")],
        tools=[
            LlmToolSpec(
                name="lookup_plan",
                description="Look up a plan",
                input_schema={"type": "object", "properties": {"code": {"type": "string"}}},
            )
        ],
    )
    events = list(conv.stream_turn())
    assert isinstance(events[0], LlmTurnEnd)
    assert events[0].stop_reason == "tool_use"
    assert len(events[0].tool_calls) == 1
    assert events[0].tool_calls[0].name == "lookup_plan"
    assert events[0].tool_calls[0].arguments == {"code": "PRO"}
    assert events[0].usage is not None
    assert events[0].usage.input_tokens == 12

    conv.add_tool_results([LlmToolResult(call_id="call_1", content='{"price": 99}')])
    events2 = list(conv.stream_turn())
    assert isinstance(events2[0], LlmTextDelta)
    assert events2[0].text == '{"ok": true}'
    assert isinstance(events2[1], LlmTurnEnd)
    assert events2[1].stop_reason == "end"

    # Turn 2: Vision / OCR image_url encoding
    vision_model = GroqLanguageModel(
        api_key="gsk_test_secret_123", model=DEFAULT_VISION_MODEL, client=client
    )
    v_conv = vision_model.start(
        system="Extract fields.",
        messages=[LlmMessage(role="user", content="Read fax", images=(b"\x89PNG\r\n",))],
    )
    list(v_conv.stream_turn())
    vision_msg = captured_bodies[-1]["messages"][1]
    assert vision_msg["content"][0] == {"type": "text", "text": "Read fax"}
    assert vision_msg["content"][1]["type"] == "image_url"
    assert vision_msg["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_groq_rate_limit_raises_llm_rate_limited() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(429, json={"error": {"message": "rate limit"}})

    model = GroqLanguageModel(
        api_key="gsk_test_secret_123",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    conv = model.start(system="sys", messages=[LlmMessage(role="user", content="hi")])
    with pytest.raises(LlmRateLimited):
        list(conv.stream_turn())


def test_groq_platform_client_models_audio_files_and_batches() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        if method == "GET" and path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": DEFAULT_TEXT_MODEL}]})
        if method == "GET" and f"/models/{DEFAULT_TEXT_MODEL}" in path:
            return httpx.Response(200, json={"id": DEFAULT_TEXT_MODEL})
        if method == "POST" and path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "patient requested refill"})
        if method == "POST" and path.endswith("/audio/translations"):
            return httpx.Response(200, json={"text": "translated audio"})
        if method == "POST" and path.endswith("/audio/speech"):
            return httpx.Response(200, content=b"RIFFWAVE")
        if method == "POST" and path.endswith("/files"):
            return httpx.Response(200, json={"id": "file_123", "purpose": "batch"})
        if method == "GET" and path.endswith("/files"):
            return httpx.Response(200, json={"data": [{"id": "file_123"}]})
        if method == "GET" and path.endswith("/files/file_123"):
            return httpx.Response(200, json={"id": "file_123"})
        if method == "GET" and path.endswith("/files/file_123/content"):
            return httpx.Response(200, content=b'{"line": 1}\n')
        if method == "DELETE" and path.endswith("/files/file_123"):
            return httpx.Response(200, json={"id": "file_123", "deleted": True})
        if method == "POST" and path.endswith("/batches"):
            return httpx.Response(200, json={"id": "batch_123", "status": "validating"})
        if method == "GET" and path.endswith("/batches/batch_123"):
            return httpx.Response(200, json={"id": "batch_123", "status": "completed"})
        if method == "GET" and path.endswith("/batches"):
            return httpx.Response(200, json={"data": [{"id": "batch_123"}]})
        if method == "POST" and path.endswith("/batches/batch_123/cancel"):
            return httpx.Response(200, json={"id": "batch_123", "status": "cancelling"})
        return httpx.Response(404)

    api = GroqPlatformClient(
        api_key="gsk_test_secret_123",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert api.list_models()[0]["id"] == DEFAULT_TEXT_MODEL
    assert api.retrieve_model(DEFAULT_TEXT_MODEL)["id"] == DEFAULT_TEXT_MODEL
    assert api.transcribe_audio(audio_bytes=b"abc")["text"] == "patient requested refill"
    assert api.translate_audio(audio_bytes=b"abc")["text"] == "translated audio"
    assert api.create_speech(text="Hello") == b"RIFFWAVE"
    assert api.upload_file(content=b"{}\n")["id"] == "file_123"
    assert api.list_files()[0]["id"] == "file_123"
    assert api.retrieve_file("file_123")["id"] == "file_123"
    assert api.download_file("file_123") == b'{"line": 1}\n'
    assert api.delete_file("file_123")["deleted"] is True
    assert api.create_batch(input_file_id="file_123")["id"] == "batch_123"
    assert api.retrieve_batch("batch_123")["status"] == "completed"
    assert api.list_batches()[0]["id"] == "batch_123"
    assert api.cancel_batch("batch_123")["status"] == "cancelling"


def test_prod_groq_key_wires_import_models_but_not_patient_hosts() -> None:
    settings = Settings(
        env="prod",
        secret_store="azure_key_vault",
        key_vault_url="https://kv-connect-prod.vault.azure.net/",
        field_kek="keyvault:https://kv-connect-prod.vault.azure.net/keys/connect-field-kek",
        groq_api_key="gsk_only_key_needed",
        azure_openai_endpoint="",
        azure_openai_api_key="",
        azure_openai_deployment="",
        anthropic_api_key="",
        openai_api_key="",
        gemini_api_key="",
    )
    assert outreach_provider(settings) == "none"
    assert outreach_model(settings) is None
    assert azure_model(settings, employee="intake", feature="documents") is None
    ocr_model = build_importing_model(settings, feature="ocr_extraction")
    map_model = build_importing_model(settings, feature="mapping")
    assert ocr_model is not None
    assert map_model is not None
    assert getattr(ocr_model, "_provider", "") == "groq"
    assert getattr(map_model, "_provider", "") == "groq"


def test_local_groq_wires_synthetic_import_models_only() -> None:
    settings = Settings(
        env="local",
        groq_api_key="gsk_only_key_needed",
        azure_openai_endpoint="",
        azure_openai_api_key="",
        azure_openai_deployment="",
        anthropic_api_key="",
        openai_api_key="",
        gemini_api_key="",
    )
    assert outreach_provider(settings) == "groq"
    assert concierge_model(settings) is not None
    assert azure_model(settings, employee="intake", feature="documents") is None
    ocr_model = build_importing_model(settings, feature="ocr_extraction")
    map_model = build_importing_model(settings, feature="mapping")
    assert ocr_model is not None
    assert map_model is not None
    assert getattr(ocr_model, "_model_name", "") == DEFAULT_VISION_MODEL
    assert getattr(map_model, "_model_name", "") == DEFAULT_TEXT_MODEL
