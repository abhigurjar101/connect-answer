"""The Vapi voice agent adapter, against a mocked HTTP transport."""

import httpx
import pytest

from connect.integrations.telephony.vapi.client import VapiVoiceAgent
from connect.platform.common.errors import IntegrationNotConfigured, ServiceUnavailableError


def test_vapi_agent_posts_the_call_and_returns_its_id() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"id": "call_123", "status": "queued"})

    agent = VapiVoiceAgent(
        api_key="key",
        assistant_id="asst",
        phone_number_id="pn",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert agent.place_call(to="+17036297311", first_message="Hi", reference="r1") == "call_123"
    (request,) = seen
    assert request.url == "https://api.vapi.ai/call"
    assert request.headers["authorization"] == "Bearer key"
    assert request.read() == (
        b'{"assistantId":"asst","phoneNumberId":"pn","customer":{"number":"+17036297311"},'
        b'"assistantOverrides":{"firstMessage":"Hi"}}'
    )


def test_vapi_agent_failures_do_not_leak_the_response() -> None:
    agent = VapiVoiceAgent(
        api_key="key",
        assistant_id="asst",
        phone_number_id="pn",
        client=httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(400, json={"message": "bad +17036297311"})
            )
        ),
    )
    with pytest.raises(ServiceUnavailableError) as excinfo:
        agent.place_call(to="+17036297311", first_message="Hi", reference="r1")
    assert "7036297311" not in excinfo.value.message


def test_vapi_agent_needs_all_three_settings() -> None:
    agent = VapiVoiceAgent(api_key="key", assistant_id="", phone_number_id="pn")
    assert agent.configured is False
    with pytest.raises(IntegrationNotConfigured):
        agent.place_call(to="+17036297311", first_message="Hi", reference="r1")
