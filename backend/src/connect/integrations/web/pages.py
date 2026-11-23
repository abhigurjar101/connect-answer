"""Reading a public web page as plain text, for teaching Sam about a business.

The address comes from a customer, so it is not trusted. This reader only goes to the
public internet: it refuses addresses that resolve to this machine, a private network, or a
cloud metadata service, and it checks every redirect the same way. It reads at most one
megabyte, only from `http` and `https` on the usual ports, and only text pages.

One gap is known: the name is checked, then fetched, so a name that changes its answer
between the two could still point inside. The reader holds no secrets and returns only text
from the page, and an internal address would have to answer with an HTML or text page, but
for a stricter setup run the API with no route to private networks.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx
import structlog

from connect.integrations.ports import PageError, PageText

_log = structlog.get_logger()

_MAX_BYTES = 1_000_000
_MAX_TEXT = 30_000
_MAX_HOPS = 4
_TIMEOUT_SECONDS = 10.0
_PORTS = {None, 80, 443}
_SKIP = {"script", "style", "noscript", "svg", "head", "template", "iframe"}
_BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"}

Resolver = Callable[[str], list[str]]


def _resolve(host: str) -> list[str]:
    try:
        found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise PageError("That address could not be found.") from exc
    return [str(item[4][0]) for item in found]


def _public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.parts: list[str] = []
        self.links: list[str] = []
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            for name, value in attrs:
                if name == "href" and value and len(self.links) < 500:
                    self.links.append(value.strip())
        if tag == "title":
            self._in_title = True
        if tag in _SKIP and tag != "head":
            self._skip += 1
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in _SKIP and tag != "head" and self._skip:
            self._skip -= 1
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> tuple[str, str]:
    """The title and visible text of a page, with runs of blank lines squeezed."""
    title, text, _ = _parse(html)
    return title, text


def _parse(html: str) -> tuple[str, str, list[str]]:
    parser = _Text()
    parser.feed(html)
    lines = [" ".join(line.split()) for line in "".join(parser.parts).splitlines()]
    text = "\n".join(line for line in lines if line)
    return " ".join(parser.title.split())[:200], text[:_MAX_TEXT], parser.links


class SafePageReader:
    def __init__(
        self, *, client: httpx.Client | None = None, resolver: Resolver | None = None
    ) -> None:
        self._client = client
        self._resolve = resolver or _resolve

    def _check(self, url: str) -> str:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        try:
            port = parts.port
        except ValueError as exc:
            raise PageError("That is not a web address we can read.") from exc
        if parts.scheme not in ("http", "https") or not host or port not in _PORTS:
            raise PageError("Use a normal web address that starts with http:// or https://.")
        if parts.username or parts.password:
            raise PageError("Leave the user name and password out of the address.")
        addresses = self._resolve(host)
        if not addresses or not all(_public(address) for address in addresses):
            raise PageError("Sam can only read public web pages.")
        return url

    def _get(self, url: str) -> httpx.Response:
        headers = {"User-Agent": "ConnectAnswerBot/1.0", "Accept": "text/html,text/plain"}
        try:
            client = self._client or httpx.Client()
            try:
                with client.stream(
                    "GET", url, headers=headers, timeout=_TIMEOUT_SECONDS, follow_redirects=False
                ) as response:
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > _MAX_BYTES:
                            break
                    # `iter_bytes` has already undone any compression, so the copy must not claim
                    # the body is still compressed.
                    headers = {
                        key: value
                        for key, value in response.headers.items()
                        if key.lower() not in ("content-encoding", "content-length")
                    }
                    return httpx.Response(
                        response.status_code, headers=headers, content=bytes(body[:_MAX_BYTES])
                    )
            finally:
                if self._client is None:
                    client.close()
        except httpx.HTTPError as exc:
            _log.info("pages.unreachable", error=type(exc).__name__)
            raise PageError("We could not open that page. Check the address.") from exc

    def read(self, url: str, *, raw: bool = False) -> PageText:
        current = url.strip()
        for _ in range(_MAX_HOPS):
            self._check(current)
            response = self._get(current)
            if response.status_code in (301, 302, 303, 307, 308):
                target = response.headers.get("location", "")
                if not target:
                    raise PageError("That page did not lead anywhere.")
                current = urljoin(current, target)
                continue
            if response.status_code >= 400:
                raise PageError(f"That page answered with an error ({response.status_code}).")
            kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
            readable = ("text/html", "text/plain", "application/xhtml+xml")
            if raw:
                readable = (*readable, "application/xml", "text/xml")
            if kind not in readable:
                raise PageError("That address is not a web page Sam can read.")
            body = response.content.decode(response.encoding or "utf-8", errors="replace")
            if raw or kind == "text/plain":
                return PageText(url=current, title="", text=body[:_MAX_BYTES])
            title, text, links = _parse(body)
            if not text:
                raise PageError("There was no readable text on that page.")
            absolute = tuple(
                dict.fromkeys(
                    urljoin(current, link)
                    for link in links
                    if not link.lower().startswith(("mailto:", "tel:", "javascript:", "#"))
                )
            )
            return PageText(url=current, title=title, text=text, links=absolute)
        raise PageError("That address sent us around too many times.")
