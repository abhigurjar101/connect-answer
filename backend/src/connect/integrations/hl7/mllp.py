"""MLLP: the Minimal Lower Layer Protocol HL7 v2 messages travel by over TCP.

Each message is framed: a vertical tab (0x0B) before it, then a file separator and a
carriage return (0x1C 0x0D) after it. One connection may carry many messages, each
answered by an acknowledgement in the same frame. Text is UTF-8 unless a partner agreed
otherwise (the HL7 default, ASCII, is part of it).

`MllpTransport` sends a message to a partner and waits for its acknowledgement, with TLS
unless the connection says not. `serve` listens for a partner's messages and answers each
with what the handler gives back, after the handler has kept the message. Neither is ever
started in tests.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import ssl
from collections.abc import Awaitable, Callable

import structlog

from connect.integrations.hl7.secrets import SecretStoreHl7Secrets, client_context
from connect.integrations.ports import Hl7Endpoint, NoAnswer, NotConnected

log = structlog.get_logger(__name__)

START = b"\x0b"
END = b"\x1c\x0d"
MAX_FRAME = 4_000_000
"""Bytes; a frame larger than this ends the connection."""
ENCODING = "utf-8"


def frame(message: str) -> bytes:
    return START + message.encode(ENCODING) + END


class FrameTooLarge(ValueError):
    pass


class Decoder:
    """Collects bytes as they arrive and gives back each whole message. Bytes before a
    start byte are skipped."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[str]:
        self._buffer.extend(data)
        found: list[str] = []
        while True:
            start = self._buffer.find(START)
            if start < 0:
                self._buffer.clear()
                return found
            if start > 0:
                del self._buffer[:start]
            end = self._buffer.find(END)
            if end < 0:
                if len(self._buffer) > MAX_FRAME:
                    self._buffer.clear()
                    raise FrameTooLarge("an MLLP frame is too large")
                return found
            body = bytes(self._buffer[1:end])
            del self._buffer[: end + len(END)]
            found.append(body.decode(ENCODING, errors="replace"))


class MllpTransport:
    """Sends one message per call over a new TCP connection and reads one answer."""

    def __init__(self, secrets: SecretStoreHl7Secrets) -> None:
        self._secrets = secrets

    def send(self, endpoint: Hl7Endpoint, message: str) -> str:
        if not endpoint.host or not endpoint.port:
            raise NotConnected("the connection has no host and port to send to")
        secret = self._secrets.get(endpoint.tenant_id, endpoint.secret_ref)
        if endpoint.secret_ref and secret is None:
            raise NotConnected("the connection's secret is not in the secret store")
        try:
            raw = socket.create_connection(
                (endpoint.host, endpoint.port), timeout=endpoint.timeout_seconds
            )
        except OSError:
            raise NoAnswer("the partner could not be reached") from None
        try:
            channel: socket.socket = raw
            if endpoint.tls:
                channel = client_context(secret).wrap_socket(raw, server_hostname=endpoint.host)
            channel.settimeout(endpoint.timeout_seconds)
            channel.sendall(frame(message))
            decoder = Decoder()
            while True:
                data = channel.recv(65536)
                if not data:
                    raise NoAnswer("the partner closed the connection without an answer")
                answers = decoder.feed(data)
                if answers:
                    return answers[0]
        except TimeoutError, ssl.SSLError, OSError, FrameTooLarge:
            raise NoAnswer("the partner did not answer in time") from None
        finally:
            raw.close()


Handler = Callable[[str, str], Awaitable[str]]
"""Given a message and the address it came from, keep it and give back the answer."""


async def _session(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, handle: Handler, idle: float
) -> None:
    peer = writer.get_extra_info("peername")
    address = str(peer[0]) if isinstance(peer, tuple) and peer else ""
    decoder = Decoder()
    try:
        while True:
            data = await asyncio.wait_for(reader.read(65536), timeout=idle)
            if not data:
                return
            for message in decoder.feed(data):
                answer = await handle(message, address)
                writer.write(frame(answer))
                await writer.drain()
    except TimeoutError, ConnectionError, FrameTooLarge, ssl.SSLError:
        return
    finally:
        writer.close()
        with contextlib.suppress(ConnectionError, ssl.SSLError):
            await writer.wait_closed()


async def serve(
    host: str,
    port: int,
    handle: Handler,
    *,
    tls: ssl.SSLContext | None,
    idle_seconds: float = 300.0,
) -> asyncio.Server:
    """Listen on one port. Each message is answered only after `handle` returns, so a
    message is acknowledged once it is kept."""

    async def connected(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _session(reader, writer, handle, idle_seconds)

    server = await asyncio.start_server(connected, host, port, ssl=tls)
    log.info("hl7.listening", port=port, tls=tls is not None)
    return server
