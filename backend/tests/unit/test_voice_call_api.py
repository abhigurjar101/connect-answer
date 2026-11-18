"""HTTP tests for the voice call endpoints."""

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.concierge.api.dependencies import build_handlers, get_handlers
from connect.modules.concierge.domain.contact import CONTACT_EMAIL
from connect.modules.concierge.domain.voice_call import CONSENT_TEXT, CONSENT_VERSION
from connect.modules.concierge.tests.fakes import (
    FakeVoiceAgent,
    MemoryNotifier,
    MemoryVoiceLog,
    UnconfiguredLanguageModel,
)
from connect.platform.config.settings import Settings

CONSENT = "/api/v1/concierge/voice-call/consent"
CALL = "/api/v1/concierge/voice-call"
BODY = {
    "name": "Sam",
    "phone": "(703) 629-7311",
    "consent": True,
    "consent_version": CONSENT_VERSION,
}


async def _client(*, configured: bool = True) -> tuple[TestClient, FakeVoiceAgent]:
    app = create_app(Settings(env="local"))
    agent = FakeVoiceAgent()
    handlers = build_handlers(
        model=UnconfiguredLanguageModel(),
        notifier=MemoryNotifier(),
        clock=lambda: datetime(2026, 11, 13, 15, 0, tzinfo=UTC),
        voice_agent=agent if configured else None,
        voice_log=MemoryVoiceLog() if configured else None,
    )
    app.dependency_overrides[get_handlers] = lambda: handlers
    return TestClient(app), agent


async def test_consent_text_is_published_with_its_version() -> None:
    response = (await _client())[0].get(CONSENT)
    assert response.status_code == 200
    assert response.json() == {"version": CONSENT_VERSION, "text": CONSENT_TEXT}


async def test_a_valid_request_places_a_call() -> None:
    client, agent = await _client()
    response = client.post(CALL, json=BODY)
    assert response.status_code == 202
    assert response.json() == {"ok": True}
    assert [to for to, _, _ in agent.placed] == ["+17036297311"]


async def test_consent_is_required() -> None:
    client, agent = await _client()
    response = client.post(CALL, json={**BODY, "consent": False})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"
    assert agent.placed == []


async def test_an_invalid_number_is_explained() -> None:
    response = (await _client())[0].post(CALL, json={**BODY, "phone": "12345"})
    assert response.status_code == 400
    assert "10-digit" in response.json()["error"]["message"]


async def test_a_second_request_for_the_same_number_is_limited() -> None:
    client, agent = await _client()
    assert client.post(CALL, json=BODY).status_code == 202
    response = client.post(CALL, json=BODY)
    assert response.status_code == 429
    assert len(agent.placed) == 1


async def test_without_a_configured_voice_agent_the_visitor_gets_the_fallback() -> None:
    response = (await _client(configured=False))[0].post(CALL, json=BODY)
    assert response.status_code == 503
    assert CONTACT_EMAIL in response.json()["error"]["message"]
