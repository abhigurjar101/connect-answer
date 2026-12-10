"""What every request passes first on the API and the BFF: the caller's address from a
trusted proxy only, a body limit, and a log line without the query string."""

import asyncio
from typing import Any

import structlog
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from connect.hosts.api.app import create_app
from connect.hosts.bff.app import create_app as create_bff
from connect.platform.config.settings import Settings
from connect.platform.http_guard import (
    CARD_LIMIT,
    CLIENT_FORWARDED,
    DEFAULT_LIMIT,
    MB,
    PATIENT_LIMIT,
    HttpGuard,
    body_limit,
    client_address,
    trusted_networks,
)

TRUSTED = trusted_networks(["10.0.0.0/8", "127.0.0.1"])
PATIENT = "/api/v1/public/intake/11111111-1111-4111-8111-111111111111/c/register"


def test_the_patient_pages_have_small_limits() -> None:
    assert body_limit(f"{PATIENT}/card") == CARD_LIMIT == 15 * MB
    assert body_limit("/bff/api/public/intake/t/c/register/card") == CARD_LIMIT
    assert body_limit(f"{PATIENT}/verify") == PATIENT_LIMIT == MB
    assert body_limit(f"{PATIENT}/sign") == PATIENT_LIMIT
    # A fax upload is up to 35 MB of base64.
    assert body_limit("/api/v1/tenants/t/intake/faxes") == DEFAULT_LIMIT > 35_000_000


def test_forwarded_for_is_believed_only_from_a_trusted_proxy() -> None:
    assert client_address("203.0.113.9", "198.51.100.1", TRUSTED) == ("203.0.113.9", False)
    assert client_address("10.1.2.3", "198.51.100.1", TRUSTED) == ("198.51.100.1", True)
    # A caller cannot put an address in front: the first untrusted hop from the right wins.
    assert client_address("10.1.2.3", "1.2.3.4, 198.51.100.1, 10.9.9.9", TRUSTED) == (
        "198.51.100.1",
        True,
    )
    assert client_address("10.1.2.3", "", TRUSTED) == ("10.1.2.3", False)
    assert client_address("testclient", "198.51.100.1", TRUSTED) == ("testclient", False)
    assert trusted_networks(["not an address", " ::1 "]) == trusted_networks(["::1"])


async def _run(scope: Scope, chunks: list[bytes]) -> tuple[list[Message], list[bytes], Scope]:
    """Run one request through the guard; the app reads the whole body."""
    sent: list[Message] = []
    seen: list[bytes] = []
    seen_scope: dict[str, Any] = {}
    messages: list[Message] = [
        {"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1}
        for i, chunk in enumerate(chunks)
    ]

    async def receive() -> Message:
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    async def app(inner: Scope, inner_receive: Receive, inner_send: Send) -> None:
        seen_scope.update(inner)
        while True:
            message = await inner_receive()
            seen.append(message.get("body", b""))
            if not message.get("more_body", False):
                break
        await inner_send({"type": "http.response.start", "status": 200, "headers": []})
        await inner_send({"type": "http.response.body", "body": b"ok"})

    await HttpGuard(app, trusted_proxies=["10.0.0.0/8"])(scope, receive, send)
    return sent, seen, seen_scope


def _scope(path: str, *, length: int | None = None, forwarded: str = "") -> Scope:
    headers: list[tuple[bytes, bytes]] = []
    if length is not None:
        headers.append((b"content-length", str(length).encode()))
    if forwarded:
        headers.append((b"x-forwarded-for", forwarded.encode()))
    return {
        "type": "http",
        "method": "POST",
        "path": path,
        "query_string": b"s=secret-signature",
        "headers": headers,
        "client": ("10.0.0.7", 5000),
    }


def test_a_body_over_the_limit_is_refused_by_its_length_or_as_it_arrives() -> None:
    by_length, seen, _ = asyncio.run(_run(_scope(f"{PATIENT}/verify", length=2 * MB), [b"x"]))
    assert by_length[0]["status"] == 413 and seen == []
    # No length given (chunked): stopped once more than the limit arrived.
    streamed, seen, _ = asyncio.run(_run(_scope(f"{PATIENT}/verify"), [b"x" * (MB // 2)] * 3))
    assert streamed[0]["status"] == 413 and seen == []
    # A card photo of 12 MB goes through, in pieces, whole.
    card, seen, _ = asyncio.run(_run(_scope(f"{PATIENT}/card"), [b"x" * (4 * MB)] * 3))
    assert card[0]["status"] == 200 and sum(len(part) for part in seen) == 12 * MB


def test_the_client_address_comes_from_a_trusted_proxy() -> None:
    _sent, _seen, scope = asyncio.run(
        _run(_scope(f"{PATIENT}/sign", forwarded="198.51.100.4"), [b"{}"])
    )
    assert scope["client"] == ("198.51.100.4", 0) and scope[CLIENT_FORWARDED] is True
    _sent, _seen, scope = asyncio.run(_run(_scope(f"{PATIENT}/sign"), [b"{}"]))
    assert scope["client"] == ("10.0.0.7", 5000) and scope[CLIENT_FORWARDED] is False


def test_the_request_log_has_no_query_string() -> None:
    with structlog.testing.capture_logs() as logs:
        asyncio.run(_run(_scope(f"{PATIENT}/verify"), [b"{}"]))
    line = next(log for log in logs if log["event"] == "http_request")
    assert line["method"] == "POST" and line["path"] == f"{PATIENT}/verify"
    assert line["status"] == 200
    assert "secret-signature" not in repr(logs)


def test_both_hosts_refuse_a_large_patient_body() -> None:
    api = TestClient(create_app(Settings(env="local", anthropic_api_key="")))
    refused = api.post(f"{PATIENT}/verify?s=x", content=b"x" * (MB + 10))
    assert refused.status_code == 413
    assert refused.json()["code"] == "too_large"
    bff = TestClient(create_bff(Settings(env="local")))
    refused = bff.post("/bff/api/public/intake/t/c/register/verify?s=x", content=b"x" * (MB + 10))
    assert refused.status_code == 413
