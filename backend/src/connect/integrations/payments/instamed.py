"""Patient payments through InstaMed (J.P. Morgan): the patient pays on InstaMed's hosted
payment page, opened with a single-use token; the server reads the result from InstaMed's
REST API.

From InstaMed's published REST API reference, as known here:

    base         https://connect.instamed.com/rest/   (sandbox: connect.instamedprd.com)
    headers      `api-key` and `api-secret` (the merchant's API credentials), `Accept: json`
    POST ssotoken          a hosted page token: `OutletID`, `Amount`, `PatientID`,
                           `InvoiceNumber` (ours), `ReturnURL`; answers `relayState`
    GET  {page}?relayState=...   the hosted page the patient pays on
    POST payment/search    `OutletID`, `InvoiceNumber`: the transactions made under it
    POST payment/refund    `OutletID`, `TransactionID`, `Amount`
    answers carry `TransactionStatus` ("C" complete/approved, "D" declined), `TransactionID`,
    `Amount` (dollars)

UNPROVEN: InstaMed's developer pages need an account to read, so every request and answer
shape above is kept in one small function (`_token_payload`, `_search_payload`,
`_refund_payload`, `_approved`, `_declined`) and checked in InstaMed's sandbox before
going live. The session id is ours, `im_<digest>_<amount in cents>`, sent as the invoice
number, so the transaction is found by it. No card number reaches Connect Answer.

Used only when `CONNECT_PATIENT_PAYMENTS_PROVIDER=instamed` and its settings are set; never
called in tests (they use a mock transport). No signed notice is read: payments are read
by polling.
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

NAME = "instamed"
DEFAULT_API_URL = "https://connect.instamed.com/rest/"
DEFAULT_PAGE_URL = "https://online.instamed.com/providers/Form/SSO/SSO"
_TIMEOUT_SECONDS = 20.0
_ATTEMPTS = 3
_RETRY = frozenset({429, 500, 502, 503, 504})


def session_id_for(idempotency_key: str, amount_cents: int) -> str:
    digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:20]
    return f"im_{digest}_{amount_cents}"


def _amount_of(session_id: str) -> int | None:
    head, _, tail = session_id.rpartition("_")
    return int(tail) if head.startswith("im_") and tail.isdigit() else None


def dollars(amount_cents: int) -> str:
    return f"{amount_cents // 100}.{amount_cents % 100:02d}"


def _cents(value: object) -> int | None:
    try:
        return round(float(str(value)) * 100)
    except ValueError:
        return None


def _token_payload(
    outlet: str, session_id: str, amount_cents: int, return_url: str
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "OutletID": outlet,
        "Amount": dollars(amount_cents),
        "InvoiceNumber": session_id,
        "PatientID": session_id,
        "LockAmount": True,
    }
    if return_url.startswith("https://"):
        payload["ReturnURL"] = return_url
    return payload


def _search_payload(outlet: str, session_id: str) -> dict[str, Any]:
    return {"OutletID": outlet, "InvoiceNumber": session_id}


def _refund_payload(outlet: str, transaction_id: str, amount_cents: int) -> dict[str, Any]:
    return {"OutletID": outlet, "TransactionID": transaction_id, "Amount": dollars(amount_cents)}


def _approved(row: Mapping[str, Any]) -> bool:
    return str(row.get("TransactionStatus") or "").upper() in ("C", "A", "APPROVED")


def _declined(row: Mapping[str, Any]) -> bool:
    return str(row.get("TransactionStatus") or "").upper() in ("D", "DECLINED")


def _body(answer: httpx.Response) -> object:
    try:
        return answer.json()
    except ValueError:
        return {}


def _rows(body: object) -> list[Mapping[str, Any]]:
    if isinstance(body, Mapping):
        listed = cast(Mapping[str, Any], body).get("Transactions")
        if isinstance(listed, list):
            body = listed
        else:
            return [cast(Mapping[str, Any], body)]
    if isinstance(body, list):
        return [cast(Mapping[str, Any], r) for r in cast(list[Any], body) if isinstance(r, Mapping)]
    return []


class InstaMedPayments:
    """Implements `PaymentPort` with InstaMed's hosted payment page and REST API."""

    def __init__(
        self,
        *,
        api_key: str,
        api_secret: str,
        outlet_id: str,
        api_url: str = DEFAULT_API_URL,
        page_url: str = DEFAULT_PAGE_URL,
        client: httpx.Client | None = None,
        wait: Callable[[float], None] = time.sleep,
    ) -> None:
        self._key = api_key.strip()
        self._secret = api_secret.strip()
        self._outlet = outlet_id.strip()
        self._api = api_url.strip().rstrip("/") + "/"
        self._page = page_url.strip()
        self._client = client
        self._wait = wait
        self._sessions: dict[str, PaymentSession] = {}
        self._refunds: dict[str, RefundResult] = {}

    @property
    def configured(self) -> bool:
        return bool(
            self._key
            and self._secret
            and self._outlet
            and self._api.startswith("https://")
            and self._page.startswith("https://")
        )

    def _post(self, path: str, body: Mapping[str, Any], *, retry: bool) -> httpx.Response:
        if not self.configured:
            raise NotConnected("InstaMed is not set up")
        headers = {"api-key": self._key, "api-secret": self._secret, "Accept": "application/json"}
        answer: httpx.Response | None = None
        for attempt in range(_ATTEMPTS if retry else 1):
            try:
                if self._client is not None:
                    answer = self._client.post(
                        f"{self._api}{path}",
                        json=dict(body),
                        headers=headers,
                        timeout=_TIMEOUT_SECONDS,
                    )
                else:
                    with httpx.Client() as client:
                        answer = client.post(
                            f"{self._api}{path}",
                            json=dict(body),
                            headers=headers,
                            timeout=_TIMEOUT_SECONDS,
                        )
            except httpx.HTTPError as exc:
                _log.warning("instamed.unreachable", error=type(exc).__name__)
                if not retry or attempt + 1 == _ATTEMPTS:
                    raise OutsideSystemError("InstaMed could not be reached.") from exc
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
        if amount_cents <= 0:
            raise OutsideSystemError("A payment page needs an amount above zero.")
        session_id = session_id_for(idempotency_key, amount_cents)
        known = self._sessions.get(session_id)
        if known is not None:
            return known
        answer = self._post(
            "ssotoken",
            _token_payload(self._outlet, session_id, amount_cents, return_url),
            retry=False,
        )
        body = _body(answer)
        relay = (
            str(cast(Mapping[str, Any], body).get("relayState") or "")
            if isinstance(body, Mapping)
            else ""
        )
        if answer.status_code not in (200, 201) or not relay:
            _log.warning("instamed.page_refused", status=answer.status_code)
            raise OutsideSystemError(
                f"InstaMed did not make the payment page ({answer.status_code})."
            )
        made = PaymentSession(session_id, f"{self._page}?{urlencode({'relayState': relay})}")
        self._sessions[session_id] = made
        return made

    def status(self, session_id: str) -> PaymentState:
        return self.result(session_id).state

    def result(self, session_id: str) -> PaymentResult:
        wanted = _amount_of(session_id)
        if wanted is None:
            return PaymentResult(session_id, "failed")
        answer = self._post("payment/search", _search_payload(self._outlet, session_id), retry=True)
        if answer.status_code == 404:
            return PaymentResult(session_id, "pending")
        if answer.status_code != 200:
            raise OutsideSystemError(f"InstaMed did not answer the search ({answer.status_code}).")
        rows = _rows(_body(answer))
        approved = [r for r in rows if _approved(r)]
        if approved:
            row = approved[0]
            if _cents(row.get("Amount")) != wanted:
                _log.warning("instamed.amount_unclear", session=session_id[:12])
                return PaymentResult(session_id, "pending")
            return PaymentResult(
                session_id,
                "paid",
                provider_ref=str(row.get("TransactionID") or ""),
                amount_cents=wanted,
            )
        if any(_declined(r) for r in rows):
            return PaymentResult(session_id, "failed")
        return PaymentResult(session_id, "pending")

    def capture(self, session_id: str) -> PaymentResult:
        return self.result(session_id)

    def refund(self, *, provider_ref: str, amount_cents: int, idempotency_key: str) -> RefundResult:
        known = self._refunds.get(idempotency_key)
        if known is not None:
            return known
        if not provider_ref or amount_cents <= 0:
            return RefundResult("failed", message="no such payment")
        answer = self._post(
            "payment/refund", _refund_payload(self._outlet, provider_ref, amount_cents), retry=False
        )
        body = _body(answer)
        row = cast(Mapping[str, Any], body) if isinstance(body, Mapping) else {}
        if answer.status_code == 200 and _approved(row):
            done = RefundResult("refunded", str(row.get("TransactionID") or ""), amount_cents)
        else:
            _log.warning("instamed.refund_refused", status=answer.status_code)
            done = RefundResult(
                "failed", message="InstaMed did not approve the refund: check it in InstaMed"
            )
        self._refunds[idempotency_key] = done
        return done

    def verify_event(self, *, body: bytes, signature: str) -> PaymentEvent | None:
        return None
