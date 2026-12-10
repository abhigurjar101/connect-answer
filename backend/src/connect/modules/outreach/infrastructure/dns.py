"""Whether a domain accepts email, from DNS: the `DomainCheck` adapter.

Standard library only (no DNS package is in the lockfile): one MX question over UDP to the
host's resolver, read from /etc/resolv.conf, as the API and scheduler containers have.

- an MX record: accepts mail, unless it is the "null MX" (RFC 7505), which says the domain
  takes no mail;
- the domain does not exist (NXDOMAIN): does not accept mail;
- no MX record: mail goes to the domain's own address (RFC 5321 5.1), so it accepts mail
  when the name resolves;
- anything else (no resolver, a timeout, a server failure): None, which never holds
  anyone.

Never used in tests: they use a fake.
"""

from __future__ import annotations

import secrets
import socket
import struct
import time
from collections.abc import Callable
from pathlib import Path

_MX = 15
_IN = 1
_NXDOMAIN = 3


def _resolvers(path: Path = Path("/etc/resolv.conf")) -> list[str]:
    try:
        text = path.read_text(encoding="ascii", errors="ignore")
    except OSError:
        return []
    found: list[str] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "nameserver":
            found.append(parts[1])
    return found[:3]


def _question(domain: str, ident: int) -> bytes:
    header = struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0)
    labels = b"".join(
        bytes([len(part)]) + part for part in (label.encode("idna") for label in domain.split("."))
    )
    return header + labels + b"\x00" + struct.pack(">HH", _MX, _IN)


def _name(data: bytes, offset: int) -> tuple[str, int]:
    """A domain name at `offset`, following compression pointers. Returns the name and the
    offset just after it in the record."""
    labels: list[str] = []
    end = -1
    jumps = 0
    while True:
        if offset >= len(data):
            raise ValueError("truncated name")
        length = data[offset]
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(data) or jumps > 20:
                raise ValueError("bad pointer")
            if end < 0:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | data[offset + 1]
            jumps += 1
            continue
        if length == 0:
            offset += 1
            break
        labels.append(data[offset + 1 : offset + 1 + length].decode("ascii", "replace"))
        offset += 1 + length
    return ".".join(labels), end if end >= 0 else offset


def parse_mx(data: bytes, ident: int) -> tuple[int, list[str]]:
    """The response code and the MX host names of a DNS answer."""
    if len(data) < 12:
        raise ValueError("short answer")
    got, flags, questions, answers, _, _ = struct.unpack(">HHHHHH", data[:12])
    if got != ident or not flags & 0x8000:
        raise ValueError("not our answer")
    code = flags & 0x000F
    offset = 12
    for _ in range(questions):
        _, offset = _name(data, offset)
        offset += 4
    hosts: list[str] = []
    for _ in range(answers):
        _, offset = _name(data, offset)
        kind, _klass, _ttl, length = struct.unpack(">HHIH", data[offset : offset + 10])
        offset += 10
        if kind == _MX:
            host, _ = _name(data, offset + 2)
            hosts.append(host)
        offset += length
    return code, hosts


class DnsDomainCheck:
    def __init__(
        self,
        *,
        nameservers: list[str] | None = None,
        timeout: float = 3.0,
        resolve: Callable[..., object] = socket.getaddrinfo,
    ) -> None:
        self._servers = nameservers if nameservers is not None else _resolvers()
        self._timeout = timeout
        self._resolve = resolve

    def _ask(self, server: str, domain: str) -> tuple[int, list[str]]:
        ident = secrets.randbelow(0xFFFF)
        family = socket.AF_INET6 if ":" in server else socket.AF_INET
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.settimeout(self._timeout)
            sock.sendto(_question(domain, ident), (server, 53))
            data, _ = sock.recvfrom(4096)
        return parse_mx(data, ident)

    def _resolves(self, domain: str) -> bool | None:
        try:
            self._resolve(domain, 25)
        except socket.gaierror as error:
            if error.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", -999)):
                return False
            return None
        except OSError:
            return None
        return True

    def accepts_mail(self, domain: str) -> bool | None:
        domain = domain.strip().lower().rstrip(".")
        if not domain or "." not in domain:
            return False
        for server in self._servers:
            try:
                code, hosts = self._ask(server, domain)
            except OSError, ValueError, struct.error, UnicodeError:
                continue
            if code == _NXDOMAIN:
                return False
            if code != 0:
                continue
            if hosts:
                # A single MX of "." says the domain accepts no mail (RFC 7505).
                return not all(host in ("", ".") for host in hosts)
            return self._resolves(domain)
        # No resolver answered: the name resolving is the best sign there is.
        return self._resolves(domain) or None


# TXT records (t_0066): SPF, DKIM and DMARC of a sending domain.

_TXT = 16


def _txt_question(name: str, ident: int) -> bytes:
    header = struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0)
    labels = b"".join(
        bytes([len(part)]) + part for part in (label.encode("idna") for label in name.split("."))
    )
    return header + labels + b"\x00" + struct.pack(">HH", _TXT, _IN)


def parse_txt(data: bytes, ident: int) -> tuple[int, list[str]]:
    """The response code and the TXT strings of a DNS answer. A record split into
    several character-strings is joined, as SPF and DKIM expect."""
    if len(data) < 12:
        raise ValueError("short answer")
    got, flags, questions, answers, _, _ = struct.unpack(">HHHHHH", data[:12])
    if got != ident or not flags & 0x8000:
        raise ValueError("not our answer")
    code = flags & 0x000F
    offset = 12
    for _ in range(questions):
        _, offset = _name(data, offset)
        offset += 4
    found: list[str] = []
    for _ in range(answers):
        _, offset = _name(data, offset)
        kind, _klass, _ttl, length = struct.unpack(">HHIH", data[offset : offset + 10])
        offset += 10
        if kind == _TXT:
            end = offset + length
            cursor = offset
            parts: list[str] = []
            while cursor < end:
                size = data[cursor]
                parts.append(data[cursor + 1 : cursor + 1 + size].decode("utf-8", "replace"))
                cursor += 1 + size
            found.append("".join(parts))
        offset += length
    return code, found


class DnsTxtLookup:
    """The `TxtLookup` adapter: one TXT question over UDP to the host's resolver. A
    long answer that does not fit (truncated) is treated as unknown, never as missing.

    Asked from a request (the campaign page's launch check), so it never waits long: when
    no resolver answered, every question in the next minute is "unknown" at once."""

    def __init__(
        self,
        *,
        nameservers: list[str] | None = None,
        timeout: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._servers = nameservers if nameservers is not None else _resolvers()
        self._timeout = timeout
        self._clock = clock
        self._quiet_until = 0.0

    def _ask(self, server: str, name: str) -> tuple[int, list[str], bool]:
        ident = secrets.randbelow(0xFFFF)
        family = socket.AF_INET6 if ":" in server else socket.AF_INET
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.settimeout(self._timeout)
            sock.sendto(_txt_question(name, ident), (server, 53))
            data, _ = sock.recvfrom(4096)
        truncated = len(data) >= 4 and bool(data[2] & 0x02)
        code, found = parse_txt(data, ident)
        return code, found, truncated

    def txt(self, name: str) -> list[str] | None:
        name = name.strip().lower().rstrip(".")
        if not name or "." not in name:
            return []
        if self._clock() < self._quiet_until:
            return None
        answered = False
        for server in self._servers:
            try:
                code, found, truncated = self._ask(server, name)
            except OSError, ValueError, struct.error, UnicodeError:
                continue
            answered = True
            if code == _NXDOMAIN:
                return []
            if code != 0 or truncated:
                continue
            return found
        if not answered:
            self._quiet_until = self._clock() + 60.0
        return None
