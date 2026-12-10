"""eFax Corporate (the eFax developer REST API) as a fax inbox and an outgoing fax.

UNPROVEN: every request and answer shape below is written from eFax's public API
documentation as we know it and tested only against `httpx.MockTransport`. The base address
is not assumed: the owner supplies it with the account (`intake_efax_base_url`).

- Sign-in: `POST {base}/tokens` with the client id and secret (HTTP basic) and
  `grant_type=client_credentials`; the token goes in `Authorization: Bearer`, beside the
  account's `user-id` header.
- Received faxes: `GET {base}/faxes?direction=INBOUND&min_completed_timestamp=...`.
- A received fax's file: `GET {base}/faxes/{id}/image` (a PDF, or JSON with it in base64).
- Marked handled: `PATCH {base}/faxes/{id}` with `{"viewed": true}`.
- Sending: `POST {base}/faxes` with the destination, the PDF in base64 and our idempotency
  key as the client reference.
- Looking a send up by our key: `GET {base}/faxes?direction=OUTBOUND&client_reference=...`.
  This is what lets the engine's "never send twice" guard (`SendGuard.lookup`) ask eFax
  whether a send that timed out went.
- Delivery: `GET {base}/faxes/{id}/status`.
"""

from __future__ import annotations

import base64
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx

from connect.integrations.fax.common import (
    TIMEOUT_SECONDS,
    ReceivedFax,
    call,
    e164,
    mail_of,
    raise_for,
    when,
)
from connect.integrations.fax.credentials import EfaxAccount
from connect.integrations.ports import (
    Attachment,
    DeliveryState,
    FaxAttachment,
    FaxMail,
    NotConnected,
    OutsideSystemError,
)
from connect.platform.common.time import utcnow

VENDOR = "eFax"
NAME = "efax"
_EXPIRY_MARGIN = timedelta(minutes=5)
_PAGE = 50
_MAX_PAGES = 20


def _dig(value: object, *path: str) -> object:
    for key in path:
        if not isinstance(value, dict):
            return None
        value = cast(dict[str, Any], value).get(key)
    return value


def _text(value: object) -> str:
    if isinstance(value, bool):
        return ""
    if isinstance(value, int | float):
        return str(value)
    return value if isinstance(value, str) else ""


def _json(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return None


def _error_code(response: httpx.Response) -> str:
    found = _json(response)
    return _text(_dig(found, "error_code")) or _text(_dig(found, "error"))


# ---- shapes (UNPROVEN) ---------------------------------------------------------------------


def token_request(account: EfaxAccount) -> tuple[tuple[str, str], dict[str, str]]:
    return (account.client_id, account.client_secret), {"grant_type": "client_credentials"}


def token_of(answer: object) -> tuple[str, int]:
    token = _text(_dig(answer, "access_token"))
    try:
        seconds = int(_text(_dig(answer, "expires_in")) or "3600")
    except ValueError:
        seconds = 3600
    return token, seconds


def inbound_params(after: datetime, limit: int) -> dict[str, str]:
    return {
        "direction": "INBOUND",
        "min_completed_timestamp": after.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "limit": str(max(1, min(limit, _PAGE))),
    }


def received_of(answer: object) -> list[ReceivedFax]:
    listed = _dig(answer, "faxes")
    found: list[ReceivedFax] = []
    for item in cast(list[object], listed) if isinstance(listed, list) else []:
        vendor_id = _text(_dig(item, "fax_id"))
        received = when(_text(_dig(item, "completed_timestamp")))
        if not vendor_id or received is None:
            continue
        try:
            pages = int(_text(_dig(item, "pages")) or "0")
        except ValueError:
            pages = 0
        found.append(
            ReceivedFax(
                vendor_id=vendor_id,
                received_at=received,
                from_number=_text(_dig(item, "originating_fax_number")),
                pages=pages,
            )
        )
    return found


def next_page_of(answer: object) -> str:
    return _text(_dig(answer, "next_page_token"))


def image_of(response: httpx.Response) -> tuple[bytes, str]:
    """The file of a received fax: the body itself when it is a PDF or TIFF, else the
    base64 `image` of a JSON answer."""
    kind = response.headers.get("content-type", "").split(";")[0].strip().casefold()
    if kind in ("application/pdf", "image/tiff"):
        return response.content, kind
    found = _json(response)
    data = _text(_dig(found, "image")) or _text(_dig(found, "document_content"))
    named = _text(_dig(found, "type")).casefold()
    try:
        content = base64.b64decode(data, validate=True) if data else b""
    except ValueError:
        content = b""
    return content, "image/tiff" if named in ("tif", "tiff") else "application/pdf"


def send_request(
    to_number: str, subject: str, body: str, key: str, attachment: Attachment | None
) -> dict[str, object]:
    documents: list[dict[str, str]] = []
    if attachment is not None:
        documents.append(
            {
                "document_type": "PDF"
                if attachment.content_type == "application/pdf"
                else attachment.name.rsplit(".", 1)[-1].upper(),
                "document_content": base64.b64encode(attachment.data).decode(),
            }
        )
    return {
        "destinations": [{"to_number": e164(to_number)}],
        "fax_options": {
            "image_resolution": "FINE",
            # Without a file the words go on a cover page.
            "include_cover_page": attachment is None,
            "cover_page_options": {"subject": subject[:100], "message": body[:4000]},
        },
        "client_data": {"client_reference": key},
        "documents": documents,
    }


def sent_id_of(answer: object) -> str:
    return _text(_dig(answer, "fax_id"))


def lookup_params(key: str) -> dict[str, str]:
    return {"direction": "OUTBOUND", "client_reference": key, "limit": "1"}


def looked_up_of(answer: object) -> str | None:
    listed = _dig(answer, "faxes")
    for item in cast(list[object], listed) if isinstance(listed, list) else []:
        found = _text(_dig(item, "fax_id"))
        if found:
            return found
    return None


def state_of(answer: object) -> DeliveryState | None:
    status = _text(_dig(answer, "fax_status")).upper()
    if status in ("SENT", "SUCCESS", "DELIVERED", "COMPLETE", "COMPLETED"):
        return "delivered"
    if status in ("FAILED", "FAILURE", "ERROR", "CANCELLED"):
        return "failed"
    if status in ("QUEUED", "PENDING", "SENDING", "IN_PROGRESS", "PROCESSING"):
        return "queued"
    return None


# ---- the adapter ---------------------------------------------------------------------------


class EfaxFax:
    """`FaxInbox` and `FaxSender` for one client's eFax account."""

    def __init__(
        self,
        *,
        base_url: str,
        account: EfaxAccount,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._base = base_url.strip().rstrip("/")
        self._account = account
        self._transport = transport
        self._clock = clock
        self._lock = threading.Lock()
        self._token = ""
        self._token_until: datetime | None = None

    @property
    def configured(self) -> bool:
        return bool(self._base) and self._account.complete

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport)

    def _bearer(self) -> str:
        if not self.configured:
            raise NotConnected("eFax is not set up for this client")
        with self._lock:
            now = self._clock()
            if self._token and self._token_until and now < self._token_until:
                return self._token
            auth, form = token_request(self._account)
            with self._client() as client:
                response = call(
                    VENDOR, lambda: client.post(f"{self._base}/tokens", auth=auth, data=form)
                )
            raise_for(VENDOR, response, _error_code(response))
            token, seconds = token_of(_json(response))
            if not token:
                raise NotConnected("eFax gave no sign-in token")
            self._token = token
            self._token_until = now + timedelta(seconds=seconds) - _EXPIRY_MARGIN
            return token

    def _send(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        body: Mapping[str, object] | None = None,
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._bearer()}", "user-id": self._account.user_id}
        with self._client() as client:
            response = call(
                VENDOR,
                lambda: client.request(
                    method, f"{self._base}{path}", params=params, json=body, headers=headers
                ),
            )
        raise_for(VENDOR, response, _error_code(response))
        return response

    # ---- FaxInbox -------------------------------------------------------------------

    def fetch(self, *, after: datetime, limit: int) -> list[FaxMail]:
        """Faxes received after `after`, oldest first, up to `limit`. Their files are
        loaded by `files`."""
        found: list[ReceivedFax] = []
        params = inbound_params(after, limit)
        for _page in range(_MAX_PAGES):
            answer = _json(self._send("GET", "/faxes", params=params))
            found.extend(received_of(answer))
            token = next_page_of(answer)
            if not token or len(found) >= limit:
                break
            params = {**params, "page_token": token}
        kept = sorted((f for f in found if f.received_at > after), key=lambda f: f.received_at)
        return [mail_of(NAME, fax) for fax in kept[:limit]]

    def files(self, mail: FaxMail) -> list[FaxAttachment]:
        response = self._send("GET", f"/faxes/{mail.ref}/image")
        data, kind = image_of(response)
        if not data:
            raise OutsideSystemError("eFax gave no file for this fax")
        ending = "tif" if kind == "image/tiff" else "pdf"
        return [
            FaxAttachment(
                id=mail.ref, name=f"efax-{mail.ref}.{ending}", content_type=kind, data=data
            )
        ]

    def mark_handled(self, mail: FaxMail) -> None:
        self._send("PATCH", f"/faxes/{mail.ref}", body={"viewed": True})

    # ---- FaxSender ------------------------------------------------------------------

    def send(
        self,
        *,
        to_number: str,
        subject: str,
        body: str,
        idempotency_key: str,
        attachment: Attachment | None = None,
    ) -> str:
        response = self._send(
            "POST",
            "/faxes",
            body=send_request(to_number, subject, body, idempotency_key, attachment),
        )
        found = sent_id_of(_json(response))
        if not found:
            raise OutsideSystemError("eFax took the fax but gave no id")
        return found

    def sent_reference(self, idempotency_key: str) -> str | None:
        """eFax's id of what was sent with this key, or None when eFax has none."""
        return looked_up_of(
            _json(self._send("GET", "/faxes", params=lookup_params(idempotency_key)))
        )

    def delivery_state(self, message_id: str) -> DeliveryState | None:
        return state_of(_json(self._send("GET", f"/faxes/{message_id}/status")))
