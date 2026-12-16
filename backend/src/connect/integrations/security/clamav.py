"""ClamAV INSTREAM malware scanner over async TCP (docker-compose clamav:3310, ADR-011)."""

from __future__ import annotations

import asyncio
import contextlib
import struct

from connect.integrations.ports import MalwareScanResult
from connect.platform.common.errors import ServiceUnavailableError

_CHUNK_SIZE = 65_536


class NoopMalwareScanner:
    """Local/test fallback scanner when ClamAV is not configured."""

    async def scan(self, *, data: bytes, filename: str) -> MalwareScanResult:
        del data, filename
        return MalwareScanResult(clean=True, signature="", engine="noop")


class ClamAvScanner:
    """Streams uploaded bytes to clamd via the INSTREAM protocol without writing to disk."""

    def __init__(
        self,
        *,
        host: str,
        port: int = 3310,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._host = host.strip()
        self._port = port
        self._timeout = timeout_seconds

    @property
    def configured(self) -> bool:
        return bool(self._host)

    async def scan(self, *, data: bytes, filename: str) -> MalwareScanResult:
        del filename
        if not self._host:
            raise ServiceUnavailableError("malware scanner host is not configured")
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self._host, self._port), timeout=self._timeout
            )
        except TimeoutError as exc:
            raise ServiceUnavailableError("malware scanner connection timed out") from exc
        except OSError as exc:
            raise ServiceUnavailableError("malware scanner could not be reached") from exc
        try:
            writer.write(b"zINSTREAM\x00")
            view = memoryview(data)
            for offset in range(0, len(view), _CHUNK_SIZE):
                chunk = view[offset : offset + _CHUNK_SIZE]
                writer.write(struct.pack("!I", len(chunk)))
                writer.write(chunk)
            writer.write(struct.pack("!I", 0))
            await asyncio.wait_for(writer.drain(), timeout=self._timeout)
            raw = await asyncio.wait_for(reader.read(4096), timeout=self._timeout)
        except (OSError, TimeoutError) as exc:
            raise ServiceUnavailableError("malware scan failed while streaming upload") from exc
        finally:
            writer.close()
            with contextlib.suppress(OSError, TimeoutError):
                await asyncio.wait_for(writer.wait_closed(), timeout=2.0)
        reply = raw.rstrip(b"\x00").decode("utf-8", errors="replace").strip()
        if reply.endswith("OK"):
            return MalwareScanResult(clean=True, signature="", engine="clamav")
        if "FOUND" in reply:
            _, _, right = reply.partition(":")
            sig = right.removesuffix("FOUND").strip() or "MALWARE"
            return MalwareScanResult(clean=False, signature=sig[:120], engine="clamav")
        raise ServiceUnavailableError("malware scanner returned an unexpected response")
