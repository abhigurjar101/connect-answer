"""A tiny local stand-in for Bonafide's screens, for tests. Not Bonafide: its pages are made
to match the placeholder selectors in `bonafide_pages.py`, so the browser worker and
`BonafideBrowser` can be proved without any real site. Served with the standard library on
127.0.0.1 and a random port. Synthetic data only; nothing is written to disk.

It has a sign-in page (password, then a sign-in code when the user has a code secret),
patient search and create, an order form with lines and attachments, and an order page.
Failure modes, switched on in `modes`:
- `slow:<path>`: that page answers only after `slow_seconds`.
- `renamed_npi`: the order form's doctor field has a new name (a changed screen).
- `cut_save`: the next order save is kept, but its answer is cut off (result unknown).
- `wrong_readback`: the order page shows a different ordering doctor than was saved.

`chrome_can_start()` tells tests whether the installed Chrome can be driven here, so they
are skipped cleanly where it cannot.
"""

from __future__ import annotations

import email.parser
import email.policy
import functools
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


@dataclass
class FakePatient:
    id: str
    first_name: str
    last_name: str
    birth_date: str
    member_id: str
    payer: str


@dataclass
class FakeLine:
    hcpcs: str
    units: str
    diagnoses: str


@dataclass
class FakeOrder:
    id: str
    patient_id: str
    payer: str
    npi: str
    auth: str
    sns: str
    notes: str
    lines: list[FakeLine]
    documents: list[tuple[str, str, int]]
    """Each attachment's file name, kind and size."""


@dataclass
class FakeBonafide:
    users: dict[str, tuple[str, str]] = field(default_factory=dict[str, tuple[str, str]])
    """User name -> (password, base32 code secret or "")."""
    patients: dict[str, FakePatient] = field(default_factory=dict[str, FakePatient])
    orders: dict[str, FakeOrder] = field(default_factory=dict[str, FakeOrder])
    modes: set[str] = field(default_factory=set[str])
    slow_seconds: float = 5.0
    sign_ins: int = 0
    sessions: set[str] = field(default_factory=set[str])
    pending: dict[str, str] = field(default_factory=dict[str, str])
    lock: threading.Lock = field(default_factory=threading.Lock)
    _stop: threading.Event = field(default_factory=threading.Event)
    _server: ThreadingHTTPServer | None = None
    _thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        assert self._server is not None
        return f"http://127.0.0.1:{self._server.server_address[1]}/"

    def start(self) -> FakeBonafide:
        fake = self

        class Handler(_Handler):
            site = fake

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()

    def __enter__(self) -> FakeBonafide:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()

    def add_patient(self, **values: str) -> FakePatient:
        with self.lock:
            patient = FakePatient(id=f"P{100 + len(self.patients) + 1}", **values)
            self.patients[patient.id] = patient
            return patient

    def wait(self, seconds: float) -> None:
        self._stop.wait(seconds)


def _page(title: str, body: str) -> bytes:
    return (
        f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title></head>"
        f"<body><h1>{title}</h1>{body}</body></html>"
    ).encode()


_E = html.escape

_ORDER_SCRIPT = """
<script>
let lines = 0;
document.getElementById('add-line').addEventListener('click', () => {
  lines += 1;
  const row = document.createElement('tr');
  row.id = 'line-' + lines;
  row.innerHTML = '<td><input class="line-hcpcs" name="hcpcs_' + lines + '"></td>' +
    '<td><input class="line-units" name="units_' + lines + '"></td>' +
    '<td><input class="line-dx" name="dx_' + lines + '"></td>';
  document.getElementById('lines').appendChild(row);
});
let attached = 0;
function watch(input) {
  input.addEventListener('change', () => {
    attached += 1;
    input.id = 'attached-' + attached;
    input.name = 'document_' + attached;
    input.style.display = 'none';
    const kind = document.getElementById('attach-kind');
    kind.id = 'attached-kind-' + attached;
    kind.name = 'kind_' + attached;
    kind.style.display = 'none';
    const freshKind = document.createElement('input');
    freshKind.id = 'attach-kind';
    const fresh = document.createElement('input');
    fresh.type = 'file';
    fresh.id = 'attach-file';
    const box = document.getElementById('attach-box');
    box.appendChild(freshKind);
    box.appendChild(fresh);
    watch(fresh);
    document.getElementById('attached-count').textContent = String(attached);
  });
}
watch(document.getElementById('attach-file'));
</script>
"""


class _Handler(BaseHTTPRequestHandler):
    site: FakeBonafide

    def log_message(self, format: str, *args: Any) -> None:
        return  # Quiet: the fake logs nothing.

    # ---- plumbing -----------------------------------------------------------------

    def _send(self, body: bytes, *, status: int = 200, cookie: str = "") -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if cookie:
            self.send_header("Set-Cookie", f"sid={cookie}; Path=/; HttpOnly")
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, to: str, *, cookie: str = "") -> None:
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        if cookie:
            self.send_header("Set-Cookie", f"sid={cookie}; Path=/; HttpOnly")
        self.end_headers()

    def _sid(self) -> str:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "sid":
                return value
        return ""

    def _signed_in(self) -> bool:
        return self._sid() in self.site.sessions

    def _form(self) -> tuple[dict[str, str], list[tuple[str, str, bytes]]]:
        """Fields, and files as (field name, file name, data)."""
        size = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(size)
        kind = self.headers.get("Content-Type") or ""
        if kind.startswith("multipart/form-data"):
            message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
                f"Content-Type: {kind}\r\n\r\n".encode() + raw
            )
            fields: dict[str, str] = {}
            files: list[tuple[str, str, bytes]] = []
            for part in message.iter_parts():
                name = str(part.get_param("name", header="content-disposition") or "")
                filename = part.get_filename()
                data = part.get_payload(decode=True)
                payload = data if isinstance(data, bytes) else b""
                if filename is not None:
                    if payload:
                        files.append((name, filename, payload))
                else:
                    fields[name] = payload.decode("utf-8", "replace")
            return fields, files
        parsed = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
        return {key: values[0] for key, values in parsed.items()}, []

    def _slow(self, path: str) -> None:
        if f"slow:{path}" in self.site.modes:
            self.site.wait(self.site.slow_seconds)

    # ---- pages --------------------------------------------------------------------

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        self._slow(path)
        if path == "/login":
            self._send(_login_page())
            return
        if path == "/elsewhere":
            # A link off to a host that is not allowed.
            self._send(_page("Away", "<a id='away' href='https://example.invalid/'>away</a>"))
            return
        if not self._signed_in():
            self._redirect("/login")
            return
        if path == "/home":
            self._send(_page("Home", "<div id='signed-in'>Signed in</div>"))
        elif path == "/orders/search":
            self._send(_page("Orders", _order_search_form()))
        elif path == "/patients/search":
            self._send(_page("Patients", _patient_search_form()))
        elif path == "/patients/new":
            self._send(_page("New patient", _patient_form()))
        elif path.startswith("/patients/") and path.endswith("/orders/new"):
            self._send(_page("New order", _order_form(path, "renamed_npi" in self.site.modes)))
        elif path.startswith("/orders/"):
            order = self.site.orders.get(path.removeprefix("/orders/"))
            if order is None:
                self._send(_page("Not found", "<p>No such order</p>"), status=404)
            else:
                patient = self.site.patients[order.patient_id]
                wrong = "wrong_readback" in self.site.modes
                self._send(_page("Order", _order_page(order, patient, wrong=wrong)))
        else:
            self._send(_page("Not found", ""), status=404)

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        self._slow(path)
        fields, files = self._form()
        site = self.site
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
            username = site.pending.pop(fields.get("token", ""), "")
            user = site.users.get(username)
            if user is None or not _code_ok(user[1], fields.get("code", "")):
                self._send(_login_page(error=True))
                return
            self._sign_in()
            return
        if not self._signed_in():
            self._redirect("/login")
            return
        if path == "/orders/search":
            wanted = fields.get("reference", "").strip()
            found = [o for o in site.orders.values() if wanted and wanted in o.notes]
            rows = "".join(
                f"<tr class='result'><td class='order-id'>{_E(o.id)}</td></tr>" for o in found
            )
            self._send(_page("Orders", _order_search_form() + _table("order-results", rows)))
        elif path == "/patients/search":
            found = [
                p
                for p in site.patients.values()
                if p.last_name.casefold() == fields.get("last_name", "").strip().casefold()
                and (
                    p.birth_date == fields.get("dob", "").strip()
                    or p.member_id == fields.get("member", "").strip()
                )
            ]
            rows = "".join(
                f"<tr class='result'><td class='patient-id'>{_E(p.id)}</td>"
                f"<td class='patient-dob'>{_E(p.birth_date)}</td>"
                f"<td class='patient-member'>{_E(p.member_id)}</td></tr>"
                for p in found
            )
            self._send(_page("Patients", _patient_search_form() + _table("patient-results", rows)))
        elif path == "/patients/new":
            patient = site.add_patient(
                first_name=fields.get("first_name", ""),
                last_name=fields.get("last_name", ""),
                birth_date=fields.get("dob", ""),
                member_id=fields.get("member", ""),
                payer=fields.get("payer", ""),
            )
            self._send(
                _page(
                    "Patient saved",
                    f"<div id='patient-saved'>Saved <span class='patient-id'>{_E(patient.id)}"
                    "</span></div>",
                )
            )
        elif path.startswith("/patients/") and path.endswith("/orders/new"):
            self._save_order(path.split("/")[2], fields, files)
        else:
            self._send(_page("Not found", ""), status=404)

    def _sign_in(self) -> None:
        sid = secrets.token_hex(16)
        with self.site.lock:
            self.site.sessions.add(sid)
            self.site.sign_ins += 1
        self._redirect("/home", cookie=sid)

    def _save_order(
        self, patient_id: str, fields: dict[str, str], files: list[tuple[str, str, bytes]]
    ) -> None:
        site = self.site
        lines: list[FakeLine] = []
        index = 1
        while f"hcpcs_{index}" in fields:
            lines.append(
                FakeLine(fields[f"hcpcs_{index}"], fields[f"units_{index}"], fields[f"dx_{index}"])
            )
            index += 1
        documents = [
            (filename, fields.get(f"kind_{name.removeprefix('document_')}", ""), len(data))
            for name, filename, data in files
        ]
        with site.lock:
            order = FakeOrder(
                id=f"O-{1001 + len(site.orders)}",
                patient_id=patient_id,
                payer=fields.get("payer", ""),
                npi=fields.get("npi", ""),
                auth=fields.get("auth", ""),
                sns=fields.get("sns", ""),
                notes=fields.get("notes", ""),
                lines=lines,
                documents=documents,
            )
            site.orders[order.id] = order
            cut = "cut_save" in site.modes
            site.modes.discard("cut_save")
        if cut:
            # Saved, but the answer is cut off part way: the headers promise more than is
            # sent, then the connection closes. (Closing with no answer at all lets a
            # browser send the form again.)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", "4096")
            self.end_headers()
            self.wfile.write(b"<!doctype html><html><body>")
            self.wfile.flush()
            self.close_connection = True
            return
        self._redirect(f"/orders/{order.id}")


def _code_ok(secret: str, code: str) -> bool:
    key = secret_bytes(secret)
    now = time.time()
    return any(totp_at(key, now + drift) == code.strip() for drift in (-30, 0, 30))


def _table(table_id: str, rows: str) -> str:
    return f"<div id='{table_id}'><p>Search results</p><table><tbody>{rows}</tbody></table></div>"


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


def _order_search_form() -> str:
    return (
        "<form method='post' action='/orders/search'>"
        "<input id='order-reference-search' name='reference'>"
        "<button id='order-search' type='submit'>Search</button></form>"
    )


def _patient_search_form() -> str:
    return (
        "<form method='post' action='/patients/search'>"
        "<input id='patient-last-name-search' name='last_name'>"
        "<input id='patient-dob-search' name='dob'>"
        "<input id='patient-member-search' name='member'>"
        "<button id='patient-search' type='submit'>Search</button></form>"
    )


def _patient_form() -> str:
    return (
        "<form method='post' action='/patients/new'>"
        "<input id='patient-first-name' name='first_name'>"
        "<input id='patient-last-name' name='last_name'>"
        "<input id='patient-dob' name='dob'><input id='patient-member' name='member'>"
        "<input id='patient-payer' name='payer'>"
        "<button id='patient-save' type='submit'>Save</button></form>"
    )


def _order_form(path: str, renamed: bool) -> str:
    npi = "order-npi-new" if renamed else "order-npi"
    return (
        f"<form method='post' action='{_E(path)}' enctype='multipart/form-data'>"
        "<input id='order-payer' name='payer'>"
        f"<input id='{npi}' name='npi'>"
        "<input id='order-auth' name='auth'><input id='order-sns' name='sns'>"
        "<textarea id='order-notes' name='notes'></textarea>"
        "<table><tbody id='lines'></tbody></table>"
        "<button id='add-line' type='button'>Add line</button>"
        "<div id='attach-box'><input id='attach-kind'><input id='attach-file' type='file'></div>"
        "<span id='attached-count'>0</span>"
        "<button id='order-save' type='submit'>Save order</button></form>" + _ORDER_SCRIPT
    )


def _order_page(order: FakeOrder, patient: FakePatient, *, wrong: bool = False) -> str:
    npi = "1999999999" if wrong else order.npi
    lines = "".join(
        f"<tr id='summary-line-{number}'><td class='line-hcpcs'>{_E(line.hcpcs)}</td>"
        f"<td class='line-units'>{_E(line.units)}</td>"
        f"<td class='line-dx'>{_E(line.diagnoses)}</td></tr>"
        for number, line in enumerate(order.lines, 1)
    )
    return (
        f"<div>Order <span id='order-id'>{_E(order.id)}</span></div>"
        f"<span id='summary-first-name'>{_E(patient.first_name)}</span>"
        f"<span id='summary-last-name'>{_E(patient.last_name)}</span>"
        f"<span id='summary-dob'>{_E(patient.birth_date)}</span>"
        f"<span id='summary-member'>{_E(patient.member_id)}</span>"
        f"<span id='summary-payer'>{_E(order.payer)}</span>"
        f"<span id='summary-npi'>{_E(npi)}</span>"
        f"<span id='summary-auth'>{_E(order.auth)}</span>"
        f"<span id='summary-sns'>{_E(order.sns)}</span>"
        f"<span id='summary-lines'>{len(order.lines)}</span>"
        f"<table><tbody>{lines}</tbody></table>"
    )


@functools.cache
def chrome_can_start() -> bool:
    """Whether the installed Chrome starts here (headless). Checked once, on its own thread,
    so it works from inside an event loop too. Never downloads a browser."""
    result: list[bool] = []

    def attempt() -> None:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="chrome", headless=True)
                browser.close()
            result.append(True)
        except Exception:
            result.append(False)

    thread = threading.Thread(target=attempt, daemon=True)
    thread.start()
    thread.join(timeout=60)
    return bool(result and result[0])
