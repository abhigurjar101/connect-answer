"""VGM fulfilment. Needs the owner's VGM account: VGM's order API is given to each partner
and is not published, so the shape below is ours.

TO CONFIRM WITH VGM WHEN THE ACCOUNT ARRIVES: every path, field and status word below is a
placeholder written so the rest of the product works end to end; change this adapter (only
this file) to VGM's real interface once VGM hands it over.

Every call sends `Authorization: Bearer {api_key}` and JSON. `base_url` is VGM's address for
the client's account.

    POST {base}/orders
        headers: Idempotency-Key: {key}       (the same key gives back the same order)
        body:    {"account": "...", "reference": "<the client's order number>",
                  "shipTo": {"name", "line1", "line2", "city", "state", "postalCode",
                             "country", "phone"},
                  "lines": [{"sku": "<item code>", "quantity": 1, "description": ""}]}
    GET  {base}/orders/{orderId}
    POST {base}/orders/{orderId}/cancel
        body:    {"reason": "..."}

    Every answer: {"orderId": "...", "status": "<word>", "carrier": "", "trackingNumber": "",
                   "message": ""}
    A cancel VGM refuses answers 409 (or 200 with a status other than cancelled), with the
    reason in "message".

Status words: accepted, received or open (accepted); backordered; on_hold or hold; shipped;
delivered; cancelled or canceled; rejected or error. Only the order number, the address and
the item codes and quantities are sent: no health detail. Nothing about the person is
logged.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import structlog

from connect.integrations.ports import (
    FulfilmentOrder,
    FulfilmentState,
    FulfilmentStatus,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
)
from connect.integrations.shipping.http import body_of, vendor_message

_log = structlog.get_logger()

NAME = "vgm"
_TIMEOUT_SECONDS = 30.0
_ATTEMPTS = 3
_RETRY = frozenset({429, 500, 502, 503, 504})
_STATES: dict[str, FulfilmentState] = {
    "accepted": "accepted",
    "received": "accepted",
    "open": "accepted",
    "backordered": "backordered",
    "on_hold": "on_hold",
    "hold": "on_hold",
    "shipped": "shipped",
    "delivered": "delivered",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "rejected": "rejected",
    "error": "rejected",
}


def state_of(word: str) -> FulfilmentState:
    return _STATES.get(word.strip().lower().replace(" ", "_"), "on_hold")


class VgmFulfilment:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        account: str,
        transport: httpx.BaseTransport | None = None,
        sleep: Any = time.sleep,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._key = api_key
        self._account = account
        self._http = httpx.Client(timeout=_TIMEOUT_SECONDS, transport=transport)
        self._sleep = sleep

    @property
    def configured(self) -> bool:
        return bool(self._base and self._key and self._account)

    def _call(
        self, method: str, path: str, what: str, body: object = None, key: str = ""
    ) -> httpx.Response:
        if not self.configured:
            raise NotConnected("VGM is not set up")
        headers = {"Authorization": f"Bearer {self._key}", "Accept": "application/json"}
        if key:
            headers["Idempotency-Key"] = key
        answer: httpx.Response | None = None
        for attempt in range(_ATTEMPTS):
            try:
                answer = self._http.request(
                    method, f"{self._base}{path}", json=body, headers=headers
                )
            except httpx.TimeoutException as error:
                raise NoAnswer(f"VGM did not answer {what} in time") from error
            except httpx.HTTPError as error:
                raise OutsideSystemError("VGM could not be reached") from error
            if answer.status_code in _RETRY and attempt + 1 < _ATTEMPTS:
                self._sleep(0.5 * (attempt + 1))
                continue
            break
        assert answer is not None
        _log.info("fulfilment_call", vendor=NAME, call=what, status=answer.status_code)
        if answer.status_code in (401, 403):
            raise NotConnected("VGM refused the account's key")
        if answer.status_code == 404:
            raise LookupError("VGM has no such order")
        if answer.status_code >= 500 or answer.status_code == 429:
            raise OutsideSystemError(f"VGM could not {what} just now")
        return answer

    @staticmethod
    def _status(answer: httpx.Response, partner_ref: str = "") -> FulfilmentStatus:
        body = body_of(answer)
        return FulfilmentStatus(
            state=state_of(str(body.get("status") or "")),
            partner_ref=str(body.get("orderId") or partner_ref),
            carrier=str(body.get("carrier") or "").lower(),
            tracking_number=str(body.get("trackingNumber") or ""),
            detail=str(body.get("message") or "")[:300],
        )

    def submit(self, order: FulfilmentOrder, *, idempotency_key: str) -> FulfilmentStatus:
        to = order.ship_to
        answer = self._call(
            "POST",
            "/orders",
            "take the order",
            {
                "account": self._account,
                "reference": order.reference,
                "shipTo": {
                    "name": to.name,
                    "line1": to.line1,
                    "line2": to.line2,
                    "city": to.city,
                    "state": to.state,
                    "postalCode": to.postal_code,
                    "country": to.country,
                    "phone": to.phone,
                },
                "lines": [
                    {"sku": line.code, "quantity": line.quantity, "description": line.description}
                    for line in order.lines
                ],
            },
            key=idempotency_key,
        )
        if answer.status_code in (400, 409, 422):
            return FulfilmentStatus(
                "rejected", "", detail=vendor_message(answer) or "VGM refused the order"
            )
        if answer.status_code not in (200, 201, 202):
            raise OutsideSystemError(f"VGM answered {answer.status_code} to a new order")
        found = self._status(answer)
        if not found.partner_ref:
            raise OutsideSystemError("VGM gave no order number")
        return found

    def status(self, *, partner_ref: str) -> FulfilmentStatus:
        answer = self._call("GET", f"/orders/{partner_ref}", "say where the order is")
        if answer.status_code != 200:
            raise OutsideSystemError(f"VGM answered {answer.status_code} about an order")
        return self._status(answer, partner_ref)

    def cancel(self, *, partner_ref: str, reason: str) -> FulfilmentStatus:
        answer = self._call(
            "POST", f"/orders/{partner_ref}/cancel", "cancel the order", {"reason": reason}
        )
        if answer.status_code in (409, 422, 400):
            current = self._status(answer, partner_ref)
            state: FulfilmentState = current.state if current.state != "cancelled" else "on_hold"
            return FulfilmentStatus(
                state,
                partner_ref,
                current.carrier,
                current.tracking_number,
                detail=vendor_message(answer) or "VGM would not cancel the order",
            )
        if answer.status_code not in (200, 202):
            raise OutsideSystemError(f"VGM answered {answer.status_code} to a cancel")
        return self._status(answer, partner_ref)
