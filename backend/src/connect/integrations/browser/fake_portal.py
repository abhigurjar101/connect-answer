"""A tiny local stand-in for a Medicare contractor portal's Same or Similar screen, for tests.

Not myCGS and not Noridian: nobody on the team has seen those screens. Its pages are made
to match the PLACEHOLDER selectors of the built-in "Same or Similar" agent templates
(`modules/intake/domain/browser_agents.py`), so the browser agents and the Same or Similar
adapter can be proved without any real site. Served with the standard library on 127.0.0.1
and a random port. Synthetic data only; nothing is written to disk.

Pages: sign-in (password, then a sign-in code when the user has a code secret), a signed-in
home page, the Same or Similar form, and its results (a table with `data-count`).
Modes, switched on in `modes`:
- `renamed`: the form's HCPCS field has a new id (a changed screen).
- `bad_count`: the results' row count is not a number.
- `slow`: the results answer only after `slow_seconds`.
"""

from __future__ import annotations

import html
import secrets
import threading
import time
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from connect.integrations.browser.totp import secret_bytes, totp_at

_E = html.escape


@dataclass
class FakeClaim:
    hcpcs: str
    date_of_service: str
    """As the portal shows it, MM/DD/YYYY."""
    supplier: str


@dataclass
class FakePortal:
    users: dict[str, tuple[str, str]] = field(default_factory=dict[str, tuple[str, str]])
    """User name -> (password, base32 code secret or "")."""
    claims: dict[str, list[FakeClaim]] = field(default_factory=dict[str, list[FakeClaim]])
    """Medicare number -> claims on record."""
    modes: set[str] = field(default_factory=set[str])
    slow_seconds: float = 5.0
    searches: list[tuple[str, str, str]] = field(default_factory=list[tuple[str, str, str]])
    """Each search's (Medicare number, HCPCS, birth date as typed)."""
    sign_ins: int = 0
    sessions: set[str] = field(default_factory=set[str])
    pending: dict[str, str] = field(default_factory=dict[str, str])
    lock: threading.Lock = field(default_factory=threading.Lock)
    _stop: threading.Event = field(default_factory=threading.Event)
    _server: ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        assert self._server is not None
        return f"http://127.0.0.1:{self._server.server_address[1]}/"

    def start(self) -> FakePortal:
        site = self

        class Handler(_Handler):
            portal = site

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()

    def __enter__(self) -> FakePortal:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()


def _page(title: str, body: str) -> bytes:
    return (
        f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title></head>"
        f"<body><h1>{title}</h1>{body}</body></html>"
    ).encode()


def _code_ok(secret: str, code: str) -> bool:
    key = secret_bytes(secret)
    now = time.time()
    return any(totp_at(key, now + drift) == code.strip() for drift in (-30, 0, 30))


class _Handler(BaseHTTPRequestHandler):
    portal: FakePortal

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send(self, body: bytes, *, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, to: str, *, cookie: str = "") -> None:
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        if cookie:
            self.send_header("Set-Cookie", f"sid={cookie}; Path=/; HttpOnly")
        self.end_headers()

    def _signed_in(self) -> bool:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "sid":
                return value in self.portal.sessions
        return False

    def _fields(self) -> dict[str, str]:
        size = int(self.headers.get("Content-Length") or "0")
        parsed = parse_qs(self.rfile.read(size).decode("utf-8"), keep_blank_values=True)
        return {key: values[0] for key, values in parsed.items()}

    def _sign_in(self) -> None:
        sid = secrets.token_hex(16)
        with self.portal.lock:
            self.portal.sessions.add(sid)
            self.portal.sign_ins += 1
        self._redirect("/home", cookie=sid)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/login":
            self._send(_login_page())
            return
        if not self._signed_in():
            self._redirect("/login")
            return
        if path == "/home":
            self._send(_page("Home", "<div id='signed-in'>Signed in</div>"))
        elif path == "/sns/inquiry":
            self._send(_page("Same or Similar", _sns_form("renamed" in self.portal.modes)))
        else:
            self._send(_page("Not found", ""), status=404)

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        fields = self._fields()
        site = self.portal
        if path == "/login":
            user = site.users.get(fields.get("username", ""))
            if user is None or user[0] != fields.get("password", ""):
                self._send(_login_page(error=True))
                return
            if user[1]:
                token = secrets.token_hex(8)
                with site.lock:
                    site.pending[token] = fields["username"]
                self._send(_code_page(token))
                return
            self._sign_in()
            return
        if path == "/verify":
            name = site.pending.pop(fields.get("token", ""), "")
            user = site.users.get(name)
            if user is None or not _code_ok(user[1], fields.get("code", "")):
                self._send(_login_page(error=True))
                return
            self._sign_in()
            return
        if not self._signed_in():
            self._redirect("/login")
            return
        if path == "/sns/inquiry":
            if "slow" in site.modes:
                site._stop.wait(site.slow_seconds)  # pyright: ignore[reportPrivateUsage]
            mbi = fields.get("mbi", "").strip().upper()
            code = fields.get("hcpcs", "").strip().upper()
            with site.lock:
                site.searches.append((mbi, code, fields.get("dob", "")))
            found = [c for c in site.claims.get(mbi, []) if c.hcpcs == code]
            rows = "".join(
                f"<tr class='result'><td class='hcpcs'>{_E(c.hcpcs)}</td>"
                f"<td class='dos'>{_E(c.date_of_service)}</td>"
                f"<td class='supplier'>{_E(c.supplier)}</td></tr>"
                for c in found
            )
            count = "many" if "bad_count" in site.modes else str(len(found))
            body = _sns_form("renamed" in site.modes) + (
                f"<div id='sns-results' data-count='{count}'><p>Results</p>"
                f"<table><tbody>{rows}</tbody></table></div>"
            )
            self._send(_page("Same or Similar", body))
        else:
            self._send(_page("Not found", ""), status=404)


def _login_page(*, error: bool = False) -> bytes:
    problem = "<p class='error'>Wrong user name or password</p>" if error else ""
    return _page(
        "Sign in",
        f"{problem}<form method='post' action='/login'>"
        "<input id='username' name='username'><input id='password' name='password' "
        "type='password'><button id='sign-in' type='submit'>Sign in</button></form>",
    )


def _code_page(token: str) -> bytes:
    return _page(
        "Sign-in code",
        "<form method='post' action='/verify'>"
        f"<input type='hidden' name='token' value='{_E(token)}'>"
        "<input id='code' name='code'><button id='verify' type='submit'>Verify</button></form>",
    )


def _sns_form(renamed: bool) -> str:
    hcpcs = "sns-hcpcs-new" if renamed else "sns-hcpcs"
    return (
        "<form method='post' action='/sns/inquiry'>"
        "<input id='sns-mbi' name='mbi'><input id='sns-last-name' name='last_name'>"
        "<input id='sns-first-name' name='first_name'><input id='sns-dob' name='dob'>"
        f"<input id='{hcpcs}' name='hcpcs'>"
        "<button id='sns-search' type='submit'>Search</button></form>"
    )
