"""What both fax vendors share: the error mapping, numbers, and the received-fax shape.

Errors never carry a secret, a token, a number or a file: only the vendor, the HTTP status
and the vendor's own error code.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from connect.integrations.ports import FaxMail, NoAnswer, NotConnected, OutsideSystemError

TIMEOUT_SECONDS = 30.0
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
REFUSED_STATUSES = frozenset({400, 404, 409, 413, 415, 422})
SIGN_IN_STATUSES = frozenset({401, 403})


def raise_for(vendor: str, response: httpx.Response, code: str = "") -> None:
    """Turn a failed answer into the port's errors. A refused sign-in is "not connected"
    (a person fixes the account); a busy or broken vendor is "no answer" (tried again); a
    request the vendor refused is an `OutsideSystemError` (no retry helps)."""
    status = response.status_code
    if status < 400:
        return
    words = f"{vendor} answered {status}" + (f" ({code})" if code else "")
    if status in SIGN_IN_STATUSES:
        raise NotConnected(f"{words}: the account was refused. Check the {vendor} account.")
    if status in RETRY_STATUSES:
        raise NoAnswer(f"{words}: try again later.")
    raise OutsideSystemError(f"{words}: the request was refused.")


def call(vendor: str, send: Callable[[], httpx.Response]) -> httpx.Response:
    """One request; a timeout or a dropped connection is "no answer"."""
    try:
        return send()
    except httpx.TimeoutException as error:
        raise NoAnswer(f"{vendor} did not answer in time") from error
    except httpx.TransportError as error:
        raise NoAnswer(f"{vendor} could not be reached") from error


def digits(number: str) -> str:
    """A US fax number as 10 digits; a leading 1 is dropped. Anything else as its digits."""
    only = re.sub(r"\D", "", number)
    return only[1:] if len(only) == 11 and only.startswith("1") else only


def e164(number: str) -> str:
    found = digits(number)
    return f"+1{found}" if len(found) == 10 else f"+{found}"


def when(text: str) -> datetime | None:
    """An ISO time, or `YYYY-MM-DD HH:MM:SS` (read as UTC when it names no zone)."""
    value = text.strip().replace("Z", "+00:00")
    if not value:
        return None
    if "T" not in value:
        value = value.replace(" ", "T", 1)
    try:
        found = datetime.fromisoformat(value)
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class ReceivedFax:
    """One fax a vendor received, as both adapters read it."""

    vendor_id: str
    received_at: datetime
    from_number: str = ""
    pages: int = 0


def mail_of(vendor: str, fax: ReceivedFax) -> FaxMail:
    """A received fax in the collector's shape. The sending number goes in the subject,
    where the collector reads it; the vendor's id is the message id and the ref."""
    number = digits(fax.from_number)
    return FaxMail(
        message_id=f"{vendor}:{fax.vendor_id}",
        from_address=f"{number}@{vendor}" if number else vendor,
        subject=f"Fax from {number}" if number else f"Fax received by {vendor}",
        received_at=fax.received_at,
        attachments=(),
        ref=fax.vendor_id,
    )
