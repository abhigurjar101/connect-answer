"""What every HTTP request passes first, on the API and the BFF.

- The caller's address. X-Forwarded-For is believed only when the connecting peer is one of
  `trusted_proxies`. The request then carries `CLIENT_FORWARDED` in its scope: True when
  the address came from a trusted proxy, False when it is only the connecting address.
- A limit on the request body, by Content-Length and again while the body arrives. The
  patient pages, which need no sign-in, get small limits.
- One log line per request: method, path without the query, status and time. The query
  is never logged: a patient link carries its signature there. Uvicorn's own access log is
  switched off where the host starts.
"""

from __future__ import annotations

import ipaddress
import json
import time
from collections.abc import Callable, Sequence

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CLIENT_FORWARDED = "connect.client_forwarded"
"""Scope key: True when the client address came from a trusted proxy's X-Forwarded-For."""

MB = 1024 * 1024
CARD_LIMIT = 15 * MB
"""The patient's photo of an insurance card: up to 14 MB of base64 in JSON."""
PATIENT_LIMIT = 1 * MB
"""Every other patient page: a date of birth, a signature drawing of under 420 KB."""
DEFAULT_LIMIT = 40 * MB
"""Signed-in routes. The largest is an uploaded fax of up to 35 MB of base64."""

Network = ipaddress.IPv4Network | ipaddress.IPv6Network

_log = structlog.get_logger("connect.http")


def body_limit(path: str) -> int:
    """The largest request body a path takes, in bytes."""
    if "/public/intake/" in path:
        return CARD_LIMIT if path.rstrip("/").endswith("/card") else PATIENT_LIMIT
    return DEFAULT_LIMIT


def trusted_networks(entries: Sequence[str]) -> tuple[Network, ...]:
    """The trusted proxies as networks. An entry that is not an address is left out."""
    found: list[Network] = []
    for entry in entries:
        try:
            found.append(ipaddress.ip_network(entry.strip(), strict=False))
        except ValueError:
            continue
    return tuple(found)


def _trusted(host: str, networks: tuple[Network, ...]) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in network for network in networks)


def client_address(
    peer: str, forwarded_for: str, networks: tuple[Network, ...]
) -> tuple[str, bool]:
    """The caller's address, and whether it came from a trusted proxy.

    From the right of X-Forwarded-For, the first address that is not a trusted proxy is the
    caller. Without a trusted peer the header is ignored."""
    if not forwarded_for.strip() or not _trusted(peer, networks):
        return peer, False
    hops = [hop.strip() for hop in forwarded_for.split(",") if hop.strip()]
    for hop in reversed(hops):
        if not _trusted(hop, networks):
            return hop, True
    return (hops[0], True) if hops else (peer, False)


def _header(scope: Scope, name: bytes) -> str:
    values = [v.decode("latin-1") for k, v in scope.get("headers", ()) if k.lower() == name]
    return ",".join(values)


async def _too_large(send: Send, limit: int) -> None:
    message = f"the request is too large; the limit is {limit // MB} MB"
    body = json.dumps(
        {
            "success": False,
            "status": 413,
            "code": "too_large",
            "message": message,
            "errors": [],
            "correlation_id": "",
            "error": {"code": "too_large", "message": message},
        }
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class HttpGuard:
    def __init__(
        self,
        app: ASGIApp,
        *,
        trusted_proxies: Sequence[str] = (),
        limit: Callable[[str], int] = body_limit,
    ) -> None:
        self._app = app
        self._networks = trusted_networks(trusted_proxies)
        self._limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 0

        async def sending(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        scope = self._with_client(scope)
        try:
            body = await self._read(scope, receive)
            if body is None:
                status = 413
                await _too_large(send, self._limit(scope.get("path", "")))
                return
            await self._app(scope, self._replay(body, receive), sending)
        finally:
            _log.info(
                "http_request",
                method=scope.get("method", ""),
                path=scope.get("path", ""),
                status=status,
                ms=round((time.perf_counter() - started) * 1000),
            )

    def _with_client(self, scope: Scope) -> Scope:
        client = scope.get("client")
        peer = str(client[0]) if client else ""
        port = int(client[1]) if client else 0
        host, forwarded = client_address(peer, _header(scope, b"x-forwarded-for"), self._networks)
        scope = dict(scope)
        scope[CLIENT_FORWARDED] = forwarded
        if forwarded:
            scope["client"] = (host, 0)
        elif client:
            scope["client"] = (peer, port)
        return scope

    async def _read(self, scope: Scope, receive: Receive) -> list[Message] | None:
        """The body's messages, or None when the body is over the limit. A request whose
        Content-Length is already over the limit is refused before anything is read."""
        limit = self._limit(scope.get("path", ""))
        length = _header(scope, b"content-length")
        try:
            if length and int(length.split(",")[0]) > limit:
                return None
        except ValueError:
            return None
        messages: list[Message] = []
        size = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] != "http.request":
                return messages
            size += len(message.get("body", b""))
            if size > limit:
                return None
            if not message.get("more_body", False):
                return messages

    @staticmethod
    def _replay(messages: list[Message], receive: Receive) -> Receive:
        pending = list(messages)

        async def replay() -> Message:
            if pending:
                return pending.pop(0)
            return await receive()

        return replay
