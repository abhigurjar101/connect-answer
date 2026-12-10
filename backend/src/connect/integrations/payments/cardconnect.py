"""Patient payments through CardConnect (Fiserv CardPointe): the patient pays on the
merchant's CardPointe hosted payment page; the server reads the result from the CardPointe
Gateway REST API.

From CardPointe's public Gateway API documentation:

    base           https://{site}.cardconnect.com/cardconnect/rest/   (UAT: {site}-uat)
    auth           HTTP Basic with the gateway API user and password
    GET  inquireByOrderid/{orderid}/{merchid}   the transaction(s) made under our order id
    PUT  refund    `merchid`, `retref`, `amount` (dollars, "12.34")
    answers carry `respstat` ("A" approved, "B" retry, "C" declined), `retref`, `amount`

The session id is ours, `cc_<digest>_<amount in cents>`, passed to the hosted page as the
order id, so the transaction is found by it. A card number is typed on CardPointe's page
only (PCI SAQ A): nothing here sees one.

UNPROVEN, checked in CardPointe's UAT before going live (the CardPointe developer site
refuses automated reading, so these come from the published API reference as known, not
from a sandbox run), each kept in one small function below:

- the hosted page's query parameters for the amount and the order id (`_page_url`);
- whether `inquireByOrderid` answers one object or a list (both are read);
- CardPointe sends no signed notice for a hosted page payment that we know of, so
  `verify_event` verifies nothing and payments are read by polling.

Saved cards are not offered through CardConnect here: Run Payments carries them. The
adapter is used only when `CONNECT_PATIENT_PAYMENTS_PROVIDER=cardconnect` and its settings
are set; it is never called in tests (they use a mock transport).
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Mapping
from typing import Any, cast
from urllib.parse import urlencode

import httpx
import structlog

from connect.integrations.ports import (
    NotConnected,
    OutsideSystemError,
    PaymentEvent,
    PaymentResult,
    PaymentSession,
    PaymentState,
    RefundResult,
)

_log = structlog.get_logger()

NAME = "cardconnect"
_TIMEOUT_SECONDS = 20.0
_ATTEMPTS = 3
_RETRY = frozenset({429, 500, 502, 503, 504})


def session_id_for(idempotency_key: str, amount_cents: int) -> str:
    digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:20]
    return f"cc_{digest}_{amount_cents}"


def _amount_of(session_id: str) -> int | None:
    head, _, tail = session_id.rpartition("_")
    return int(tail) if head.startswith("cc_") and tail.isdigit() else None


def dollars(amount_cents: int) -> str:
    return f"{amount_cents // 100}.{amount_cents % 100:02d}"


def cents_of(value: object) -> int | None:
    """CardPointe's amount: dollars with a decimal point; without one, minor units."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if "." in text:
            return round(float(text) * 100)
        return int(text)
    except ValueError:
        return None


def _page_url(page: str, *, session_id: str, amount_cents: int, return_url: str) -> str:
    """UNPROVEN: the hosted page's parameters for the amount, the order id and the return."""
    query = {"total": dollars(amount_cents), "invoice": session_id, "orderid": session_id}
    if return_url.startswith("https://"):
        query["returnUrl"] = return_url
    separator = "&" if "?" in page else "?"
    return f"{page}{separator}{urlencode(query)}"


def _rows(body: object) -> list[Mapping[str, Any]]:
    """`inquireByOrderid` answers one object or a list of them."""
    if isinstance(body, Mapping):
        return [cast(Mapping[str, Any], body)]
    if isinstance(body, list):
        return [cast(Mapping[str, Any], r) for r in cast(list[Any], body) if isinstance(r, Mapping)]
    return []


class CardConnectPayments:
    """Implements `PaymentPort` with CardPointe's hosted payment page and Gateway API."""

    def __init__(
        self,
        *,
        gateway_url: str,
        username: str,
        password: str,
        merchant_id: str,
        page_url: str,
        client: httpx.Client | None = None,
        wait: Callable[[float], None] = time.sleep,
    ) -> None:
        self._gateway = gateway_url.strip().rstrip("/") + "/"
        self._auth = (username.strip(), password.strip())
        self._merchant = merchant_id.strip()
        self._page = page_url.strip()
        self._client = client
        self._wait = wait
        self._sessions: dict[str, PaymentSession] = {}
        self._refunds: dict[str, RefundResult] = {}

    @property
    def configured(self) -> bool:
        return bool(
            self._gateway.startswith("https://")
            and all(self._auth)
            and self._merchant
            and self._page.startswith("https://")
        )

    def _send(
        self, method: str, path: str, *, body: Mapping[str, Any] | None = None, retry: bool
    ) -> httpx.Response:
        if not self.configured:
            raise NotConnected("CardConnect is not set up")
        answer: httpx.Response | None = None
        for attempt in range(_ATTEMPTS if retry else 1):
            try:
                options: dict[str, Any] = {"auth": self._auth, "timeout": _TIMEOUT_SECONDS}
                if body is not None:
                    options["json"] = dict(body)
                if self._client is not None:
                    answer = self._client.request(method, f"{self._gateway}{path}", **options)
                else:
                    with httpx.Client() as client:
                        answer = client.request(method, f"{self._gateway}{path}", **options)
            except httpx.HTTPError as exc:
                _log.warning("cardconnect.unreachable", error=type(exc).__name__)
                if not retry or attempt + 1 == _ATTEMPTS:
                    raise OutsideSystemError("CardConnect could not be reached.") from exc
                self._wait(1.0 + attempt)
                continue
            if answer.status_code not in _RETRY or not retry or attempt + 1 == _ATTEMPTS:
                return answer
            self._wait(1.0 + attempt)
        assert answer is not None
        return answer

    # ---- PaymentPort ----------------------------------------------------------------

    def create_session(
        self, *, amount_cents: int, description: str, return_url: str, idempotency_key: str
    ) -> PaymentSession:
        if not self.configured:
            raise NotConnected("CardConnect is not set up")
        if amount_cents <= 0:
            raise OutsideSystemError("A payment page needs an amount above zero.")
        session_id = session_id_for(idempotency_key, amount_cents)
        known = self._sessions.get(session_id)
        if known is None:
            known = PaymentSession(
                session_id,
                _page_url(
                    self._page,
                    session_id=session_id,
                    amount_cents=amount_cents,
                    return_url=return_url,
                ),
            )
            self._sessions[session_id] = known
        return known

    def status(self, session_id: str) -> PaymentState:
        return self.result(session_id).state

    def result(self, session_id: str) -> PaymentResult:
        wanted = _amount_of(session_id)
        if wanted is None:
            return PaymentResult(session_id, "failed")
        answer = self._send("GET", f"inquireByOrderid/{session_id}/{self._merchant}", retry=True)
        if answer.status_code == 404:
            return PaymentResult(session_id, "pending")
        if answer.status_code != 200:
            raise OutsideSystemError(
                f"CardConnect did not answer the inquiry ({answer.status_code})."
            )
        try:
            rows = _rows(answer.json())
        except ValueError:
            rows = []
        approved = [r for r in rows if str(r.get("respstat") or "").upper() == "A"]
        if approved:
            row = approved[0]
            if cents_of(row.get("amount")) != wanted:
                # Never record an amount we cannot be sure of: a person looks.
                _log.warning("cardconnect.amount_unclear", session=session_id[:12])
                return PaymentResult(session_id, "pending")
            return PaymentResult(
                session_id, "paid", provider_ref=str(row.get("retref") or ""), amount_cents=wanted
            )
        if any(str(r.get("respstat") or "").upper() == "C" for r in rows):
            return PaymentResult(session_id, "failed")
        return PaymentResult(session_id, "pending")

    def capture(self, session_id: str) -> PaymentResult:
        # The hosted page takes the payment as a sale: there is nothing to capture.
        return self.result(session_id)

    def refund(self, *, provider_ref: str, amount_cents: int, idempotency_key: str) -> RefundResult:
        known = self._refunds.get(idempotency_key)
        if known is not None:
            return known
        if not provider_ref or amount_cents <= 0:
            return RefundResult("failed", message="no such payment")
        answer = self._send(
            "PUT",
            "refund",
            body={
                "merchid": self._merchant,
                "retref": provider_ref,
                "amount": dollars(amount_cents),
            },
            retry=False,
        )
        body: Mapping[str, Any] = {}
        try:
            parsed = answer.json()
            body = cast(Mapping[str, Any], parsed) if isinstance(parsed, Mapping) else {}
        except ValueError:
            body = {}
        if answer.status_code == 200 and str(body.get("respstat") or "").upper() == "A":
            done = RefundResult("refunded", str(body.get("retref") or ""), amount_cents)
        else:
            # Anything but an approval is left for a person to check in CardPointe.
            _log.warning(
                "cardconnect.refund_refused",
                status=answer.status_code,
                code=str(body.get("respcode") or "")[:10],
            )
            done = RefundResult(
                "failed", message="CardConnect did not approve the refund: check it in CardPointe"
            )
        self._refunds[idempotency_key] = done
        return done

    def verify_event(self, *, body: bytes, signature: str) -> PaymentEvent | None:
        # No signed notice is known for the hosted page: payments are read by polling.
        return None
