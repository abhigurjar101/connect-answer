"""Faxage (its HTTPS API) as a fax inbox and an outgoing fax.

UNPROVEN: every request and answer shape below is written from Faxage's public API
documentation as we know it and tested only against `httpx.MockTransport`. The address
defaults to the one Faxage documents (`intake_faxage_base_url` may change it).

Every call is one form `POST` with `username`, `company`, `password` and `operation`:

- `listfax`: received faxes, one per line, tab-separated: id, received time, sending
  station id (CSID), calling number (ANI), the number called (DNIS), pages.
- `getfax` with `faxid`: the fax's PDF as the body.
- `sendfax` with `faxno`, `recipname`, `faxfilenames[]` and `faxfiledata[]` (base64):
  answers `JOBID: <id>`.
- `status` with `jobid`: one tab-separated line; its fifth field is `success`, `failure` or
  `pending`.

An error is a line starting `ERRnn:`. Faxage documents no "mark read" operation and no way
to look a send up by our own key, so:

- `mark_handled` does nothing: a fax is taken once by the collector's own keys and cursor.
- there is no `sent_reference`: a send whose result is unknown is never sent again blindly;
  the engine asks a person whether it arrived ("Delivery unknown").
"""

from __future__ import annotations

import base64
import re
from collections.abc import Mapping
from datetime import datetime

import httpx

from connect.integrations.fax.common import (
    TIMEOUT_SECONDS,
    ReceivedFax,
    call,
    digits,
    mail_of,
    raise_for,
    when,
)
from connect.integrations.fax.credentials import FaxageAccount
from connect.integrations.ports import (
    Attachment,
    DeliveryState,
    FaxAttachment,
    FaxMail,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
)

VENDOR = "Faxage"
NAME = "faxage"
DEFAULT_BASE_URL = "https://api.faxage.com/httpsfax.php"
_ERROR = re.compile(r"^\s*(ERR\d+)\s*:?\s*(.*)$")
_SIGN_IN_ERRORS = frozenset({"ERR02", "ERR03"})
"""Faxage's codes for a wrong login or a locked account, as we read its documentation."""
_BUSY_ERRORS = frozenset({"ERR01", "ERR15"})
"""Faxage's codes for its own database or a temporary failure."""


# ---- shapes (UNPROVEN) ---------------------------------------------------------------------


def form(account: FaxageAccount, operation: str, **more: str) -> dict[str, str]:
    return {
        "username": account.username,
        "company": account.company,
        "password": account.password,
        "operation": operation,
        **more,
    }


def send_form(
    account: FaxageAccount, to_number: str, subject: str, body: str, attachment: Attachment | None
) -> dict[str, str]:
    """Without a file the request's words go as a text file."""
    if attachment is not None:
        name, data = attachment.name or "document.pdf", attachment.data
    else:
        name, data = "request.txt", f"{subject}\n\n{body}".encode()
    return form(
        account,
        "sendfax",
        faxno=digits(to_number),
        recipname=subject[:32],
        **{
            "faxfilenames[]": name,
            "faxfiledata[]": base64.b64encode(data).decode(),
        },
    )


def error_of(text: str) -> tuple[str, str] | None:
    """The `ERRnn` code and its words, when the answer is an error."""
    found = _ERROR.match(text.strip().splitlines()[0] if text.strip() else "")
    return (found.group(1), found.group(2)) if found else None


def job_of(text: str) -> str:
    found = re.search(r"JOBID:\s*(\d+)", text)
    return found.group(1) if found else ""


def received_of(text: str) -> list[ReceivedFax]:
    found: list[ReceivedFax] = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or not parts[0].strip().isdigit():
            continue
        received = when(parts[1])
        if received is None:
            continue
        pages = parts[5].strip() if len(parts) > 5 else ""
        found.append(
            ReceivedFax(
                vendor_id=parts[0].strip(),
                received_at=received,
                from_number=parts[3].strip() if len(parts) > 3 else "",
                pages=int(pages) if pages.isdigit() else 0,
            )
        )
    return found


def state_of(text: str) -> DeliveryState | None:
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 5:
            short = parts[4].strip().casefold()
            if short == "success":
                return "delivered"
            if short == "failure":
                return "failed"
            if short == "pending":
                return "queued"
    return None


# ---- the adapter ---------------------------------------------------------------------------


class FaxageFax:
    """`FaxInbox` and `FaxSender` for one client's Faxage account."""

    def __init__(
        self,
        *,
        account: FaxageAccount,
        base_url: str = DEFAULT_BASE_URL,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._account = account
        self._url = base_url.strip() or DEFAULT_BASE_URL
        self._transport = transport

    @property
    def configured(self) -> bool:
        return self._account.complete

    def _post(self, data: Mapping[str, str]) -> httpx.Response:
        if not self.configured:
            raise NotConnected("Faxage is not set up for this client")
        with httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport) as client:
            response = call(VENDOR, lambda: client.post(self._url, data=dict(data)))
        raise_for(VENDOR, response)
        kind = response.headers.get("content-type", "").split(";")[0].strip().casefold()
        if kind.startswith("text/") or not kind:
            failed = error_of(response.text)
            if failed is not None:
                code, _words = failed
                if code in _SIGN_IN_ERRORS:
                    raise NotConnected(f"Faxage refused the account ({code})")
                if code in _BUSY_ERRORS:
                    raise NoAnswer(f"Faxage could not answer now ({code})")
                raise OutsideSystemError(f"Faxage refused the request ({code})")
        return response

    # ---- FaxInbox -------------------------------------------------------------------

    def fetch(self, *, after: datetime, limit: int) -> list[FaxMail]:
        listed = received_of(self._post(form(self._account, "listfax")).text)
        kept = sorted((f for f in listed if f.received_at > after), key=lambda f: f.received_at)
        return [mail_of(NAME, fax) for fax in kept[: max(1, limit)]]

    def files(self, mail: FaxMail) -> list[FaxAttachment]:
        response = self._post(form(self._account, "getfax", faxid=mail.ref))
        if not response.content.startswith(b"%PDF"):
            raise OutsideSystemError("Faxage gave no PDF for this fax")
        return [
            FaxAttachment(
                id=mail.ref,
                name=f"faxage-{mail.ref}.pdf",
                content_type="application/pdf",
                data=response.content,
            )
        ]

    def mark_handled(self, mail: FaxMail) -> None:
        """Faxage documents no "mark read": nothing is done (see the module notes)."""
        return None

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
        response = self._post(send_form(self._account, to_number, subject, body, attachment))
        job = job_of(response.text)
        if not job:
            raise OutsideSystemError("Faxage took the fax but gave no job id")
        return job

    def delivery_state(self, message_id: str) -> DeliveryState | None:
        return state_of(self._post(form(self._account, "status", jobid=message_id)).text)
