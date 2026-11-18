"""The Microsoft Graph sender, against a mocked HTTP transport."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from connect.integrations.email.graph import GraphEmailSender
from connect.platform.common.errors import IntegrationNotConfigured

NOW = datetime(2026, 11, 13, 15, 0, tzinfo=UTC)


class _Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _sender(
    handler: httpx.MockTransport | None = None,
    clock: _Clock | None = None,
) -> tuple[GraphEmailSender, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "oauth2/v2.0/token" in str(request.url):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(202)

    sender = GraphEmailSender(
        tenant_id="tenant",
        client_id="client",
        client_secret="secret",
        sender="website@example.test",
        client=httpx.Client(transport=handler or httpx.MockTransport(respond)),
        clock=clock or _Clock(),
    )
    return sender, seen


def test_gets_a_token_then_sends_through_graph() -> None:
    sender, seen = _sender()
    assert sender.send(to="sales@example.test", subject="New lead", body="Hello") == "New lead"
    token_request, send_request = seen
    assert str(token_request.url) == "https://login.microsoftonline.com/tenant/oauth2/v2.0/token"
    form = token_request.read().decode()
    assert "grant_type=client_credentials" in form
    assert "scope=https%3A%2F%2Fgraph.microsoft.com%2F.default" in form
    assert str(send_request.url) == (
        "https://graph.microsoft.com/v1.0/users/website@example.test/sendMail"
    )
    assert send_request.headers["authorization"] == "Bearer tok"
    body = json.loads(send_request.read())
    assert body["message"]["subject"] == "New lead"
    assert body["message"]["toRecipients"] == [{"emailAddress": {"address": "sales@example.test"}}]
    assert body["message"]["body"] == {"contentType": "Text", "content": "Hello"}
    assert body["saveToSentItems"] is False


def test_the_token_is_reused_until_it_is_about_to_expire() -> None:
    clock = _Clock()
    sender, seen = _sender(clock=clock)
    sender.send(to="a@example.test", subject="1", body="x")
    sender.send(to="a@example.test", subject="2", body="x")
    assert sum("oauth2" in str(request.url) for request in seen) == 1
    clock.now = NOW + timedelta(minutes=59)
    sender.send(to="a@example.test", subject="3", body="x")
    assert sum("oauth2" in str(request.url) for request in seen) == 2


def test_a_rejected_message_raises_without_the_response() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if "oauth2" in str(request.url):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(403, json={"error": {"message": "secret detail sales@example.test"}})

    sender, _ = _sender(httpx.MockTransport(respond))
    with pytest.raises(ConnectionError) as excinfo:
        sender.send(to="sales@example.test", subject="s", body="b")
    assert "sales@example.test" not in str(excinfo.value)


def test_a_refused_token_request_raises() -> None:
    sender, _ = _sender(httpx.MockTransport(lambda request: httpx.Response(401, json={})))
    with pytest.raises(ConnectionError):
        sender.send(to="sales@example.test", subject="s", body="b")


def test_an_unreachable_service_raises() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    sender, _ = _sender(httpx.MockTransport(respond))
    with pytest.raises(ConnectionError):
        sender.send(to="sales@example.test", subject="s", body="b")


def test_it_needs_all_four_settings() -> None:
    sender = GraphEmailSender(tenant_id="t", client_id="c", client_secret="", sender="s@x.test")
    assert sender.configured is False
    with pytest.raises(IntegrationNotConfigured):
        sender.send(to="a@example.test", subject="s", body="b")
