"""HTTP tests for the public concierge using a scripted model and an in-memory notifier."""

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.integrations.ports import LlmTextDelta
from connect.modules.concierge.api.dependencies import build_handlers, get_handlers
from connect.modules.concierge.domain.contact import CONTACT_EMAIL, CONTACT_PHONE
from connect.modules.concierge.tests.fakes import (
    FakeLanguageModel,
    MemoryNotifier,
    UnconfiguredLanguageModel,
    calls,
    says,
)
from connect.platform.config.settings import Settings
from connect.platform.persistence.engine import dispose_engine

CHAT = "/api/v1/concierge/chat"
LEAD = "/api/v1/concierge/lead"
HELLO = {"messages": [{"role": "user", "content": "Hello"}]}
FORM = {
    "name": "Test Visitor",
    "email": "visitor@example.test",
    "company": "Example Co",
    "message": "Please get in touch.",
}


async def _client(
    model: FakeLanguageModel | UnconfiguredLanguageModel,
    notifier: MemoryNotifier | None = None,
) -> TestClient:
    app = create_app(Settings(env="local", anthropic_api_key=""))
    handlers = build_handlers(
        model=model,
        notifier=notifier or MemoryNotifier(),
        clock=lambda: datetime(2026, 11, 12, 15, 0, tzinfo=UTC),
    )
    app.dependency_overrides[get_handlers] = lambda: handlers
    return TestClient(app)


async def test_chat_streams_server_sent_events() -> None:
    model = FakeLanguageModel(
        [LlmTextDelta(text="Sure. "), *calls("show_section", {"section": "team"})],
        says("Here is the team."),
    )
    response = (await _client(model)).post(CHAT, json=HELLO)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-request-id"]
    assert response.text == (
        'event: delta\ndata: {"text": "Sure. "}\n\n'
        'event: action\ndata: {"section": "team"}\n\n'
        'event: delta\ndata: {"text": "Here is the team."}\n\n'
        "event: done\ndata: {}\n\n"
    )


async def test_chat_without_a_model_streams_one_error_event() -> None:
    response = (await _client(UnconfiguredLanguageModel())).post(CHAT, json=HELLO)
    assert response.status_code == 200
    assert response.text.startswith("event: error\ndata: ")
    assert response.text.count("event: ") == 1
    assert CONTACT_EMAIL in response.text


async def test_chat_rejects_unreadable_history_with_the_standard_error_body() -> None:
    response = (await _client(FakeLanguageModel())).post(
        CHAT,
        json={"messages": [{"role": "assistant", "content": "Hello"}]},
    )
    assert response.status_code == 400
    body = response.json()
    assert body["error"] == {"code": "invalid_request", "message": "That message couldn't be read."}
    assert (body["success"], body["status"], body["code"]) == (False, 400, "invalid_request")


async def test_chat_is_rate_limited_per_caller() -> None:
    client = await _client(FakeLanguageModel(*[says("Hi.") for _ in range(30)]))
    for _ in range(30):
        assert (client.post(CHAT, json=HELLO)).status_code == 200
    limited = client.post(CHAT, json=HELLO)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limited"
    assert CONTACT_EMAIL in limited.json()["error"]["message"]


async def test_lead_is_accepted_and_delivered() -> None:
    notifier = MemoryNotifier()
    response = (await _client(FakeLanguageModel(), notifier)).post(LEAD, json=FORM)
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert [source for source, _lead in notifier.leads] == ["contact_form"]


async def test_lead_honeypot_returns_ok_and_delivers_nothing() -> None:
    notifier = MemoryNotifier()
    response = (await _client(FakeLanguageModel(), notifier)).post(
        LEAD,
        json={**FORM, "website": "https://spam.example.test"},
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert notifier.leads == []


async def test_lead_validation_uses_the_standard_error_body() -> None:
    response = (await _client(FakeLanguageModel())).post(
        LEAD, json={**FORM, "email": "not-an-email"}
    )
    assert response.status_code == 400
    body = response.json()
    assert body["error"] == {
        "code": "invalid_request",
        "message": "That email address doesn't look valid.",
    }
    assert (body["success"], body["status"], body["code"]) == (False, 400, "invalid_request")


async def test_lead_that_cannot_be_delivered_points_to_the_contact_fallback() -> None:
    response = (await _client(FakeLanguageModel(), MemoryNotifier(fail=True))).post(LEAD, json=FORM)
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "delivery_unavailable"
    assert CONTACT_EMAIL in error["message"]
    assert CONTACT_PHONE in error["message"]


async def test_default_app_with_no_recipient_and_no_database_says_so() -> None:
    # Port 1 refuses connections, so nothing is saved and no real database is touched.
    # The engine is cached per process, so reset it before and after.
    dispose_engine()
    try:
        settings = Settings(
            env="local",
            anthropic_api_key="",
            concierge_leads_to="",
            database_url="postgresql+psycopg://nobody:none@127.0.0.1:1/none?connect_timeout=1",
            control_plane_database_url="postgresql+psycopg://nobody:none@127.0.0.1:1/none?connect_timeout=1",
            platform_database_url="postgresql+psycopg://nobody:none@127.0.0.1:1/none?connect_timeout=1",
        )
        response = TestClient(create_app(settings)).post(LEAD, json=FORM)
    finally:
        dispose_engine()
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "delivery_unavailable"


async def test_a_malformed_request_is_a_400_with_field_errors_never_a_422() -> None:
    """Blueprint 01 §7: a raw 422 reaching a client is a bug."""
    response = (await _client(FakeLanguageModel())).post(LEAD, json={"name": 5})
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "validation_failed" and body["success"] is False
    fields = {item["field"] for item in body["errors"]}
    assert "name" in fields and all(not item["field"].startswith("body") for item in body["errors"])
