"""FluidPay adapter: the customer vault and sale transactions.

The browser sends card details straight to FluidPay through its Tokenizer and gets a
short-lived token. We exchange that token for a vault customer and charge the customer
by id. A card number never reaches this code.

Errors and logs name the failure and the HTTP status. They never include the API key,
the token, or FluidPay's response body.
"""

from typing import Any, cast

import httpx
import structlog

from connect.integrations.ports import ChargeOutcome, SavedCard
from connect.platform.common.errors import (
    IntegrationNotConfigured,
    ServiceUnavailableError,
    ValidationError,
)

_log = structlog.get_logger()

SANDBOX_BASE_URL = "https://sandbox.fluidpay.com"
_VAULT_TIMEOUT_SECONDS = 30.0
# FluidPay asks for at least 180 seconds on a transaction.
_CHARGE_TIMEOUT_SECONDS = 185.0
_APPROVED = 100
# A day, so a repeated call for the same invoice attempt cannot charge twice.
_IDEMPOTENCY_SECONDS = 86_400


def _dig(value: object, *path: str) -> object:
    for key in path:
        if not isinstance(value, dict):
            return None
        value = cast(dict[str, Any], value).get(key)
    return value


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


class FluidPayPayments:
    def __init__(
        self, *, api_key: str, base_url: str = SANDBOX_BASE_URL, client: httpx.Client | None = None
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    def _send(
        self, method: str, path: str, *, body: dict[str, object] | None, timeout: float
    ) -> httpx.Response:
        if not self.configured:
            raise IntegrationNotConfigured("Card payments are not set up yet")
        headers = {"Authorization": self._api_key, "Content-Type": "application/json"}
        url = f"{self._base_url}{path}"
        if self._client is not None:
            return self._client.request(method, url, json=body, headers=headers, timeout=timeout)
        with httpx.Client() as client:
            return client.request(method, url, json=body, headers=headers, timeout=timeout)

    def save_card(self, *, token: str, description: str, email: str) -> SavedCard:
        """Turn a Tokenizer token into a vault customer with one card."""
        body: dict[str, object] = {
            "description": description[:255],
            "default_payment": {"token": token},
            "default_billing_address": {"company": description[:100], "email": email},
        }
        try:
            response = self._send(
                "POST", "/api/vault/customer", body=body, timeout=_VAULT_TIMEOUT_SECONDS
            )
        except httpx.HTTPError as exc:
            _log.warning("fluidpay.save_card_unreachable", error=type(exc).__name__)
            raise ServiceUnavailableError(
                "We could not reach the payment provider. Try again in a minute"
            ) from exc
        if response.status_code in (400, 422):
            # A token that expired, or a card FluidPay would not accept.
            raise ValidationError("The card was not accepted. Check the details and try again")
        if response.status_code >= 300:
            _log.warning("fluidpay.save_card_failed", status=response.status_code)
            raise ServiceUnavailableError("The payment provider could not save the card")
        payload: object = response.json()
        customer_id = _text(_dig(payload, "data", "id"))
        customer = _dig(payload, "data", "data", "customer")
        method_id = _text(_dig(customer, "defaults", "payment_method_id"))
        if not customer_id or not method_id:
            _log.warning("fluidpay.save_card_unexpected_response")
            raise ServiceUnavailableError("The payment provider could not save the card")
        brand = last4 = expires = ""
        cards = _dig(customer, "payments", "cards")
        if isinstance(cards, list):
            for item in cast(list[object], cards):
                if _text(_dig(item, "id")) == method_id or not brand:
                    brand = _text(_dig(item, "card_type"))
                    last4 = _text(_dig(item, "masked_number"))[-4:]
                    expires = _text(_dig(item, "expiration_date"))
        return SavedCard(
            customer_id=customer_id,
            payment_method_id=method_id,
            brand=brand,
            last4=last4 if last4.isdigit() else "",
            expires=expires,
        )

    def forget_card(self, *, customer_id: str) -> None:
        """Remove a vault customer we no longer use. A failure is logged, not raised:
        the new card is already saved and the old record is harmless."""
        try:
            response = self._send(
                "DELETE", f"/api/vault/{customer_id}", body=None, timeout=_VAULT_TIMEOUT_SECONDS
            )
        except (httpx.HTTPError, IntegrationNotConfigured) as exc:
            _log.warning("fluidpay.forget_card_unreachable", error=type(exc).__name__)
            return
        if response.status_code >= 300:
            _log.warning("fluidpay.forget_card_failed", status=response.status_code)

    def charge(
        self,
        *,
        customer_id: str,
        payment_method_id: str,
        amount_cents: int,
        currency: str,
        reference: str,
        idempotency_key: str,
    ) -> ChargeOutcome:
        """Charge a saved card once.

        Returns the outcome when FluidPay gave a clear answer, approved or declined.
        Raises when the answer is missing or unclear, because the money may have moved:
        the caller must not charge again without a person checking.
        """
        body: dict[str, object] = {
            "type": "sale",
            "amount": amount_cents,
            "currency": currency,
            "order_id": reference,
            "description": "Connect Answer subscription",
            "idempotency_key": idempotency_key,
            "idempotency_time": _IDEMPOTENCY_SECONDS,
            "payment_method": {
                "customer": {
                    "id": customer_id,
                    "payment_method_id": payment_method_id,
                    "payment_method_type": "card",
                }
            },
        }
        try:
            response = self._send(
                "POST", "/api/transaction", body=body, timeout=_CHARGE_TIMEOUT_SECONDS
            )
        except httpx.HTTPError as exc:
            _log.error("fluidpay.charge_unreachable", error=type(exc).__name__)
            raise ServiceUnavailableError("the payment provider did not answer") from exc
        try:
            payload: object = response.json()
        except ValueError as exc:
            _log.error("fluidpay.charge_unreadable", status=response.status_code)
            raise ServiceUnavailableError("the payment provider gave no clear answer") from exc
        code = _dig(payload, "data", "response_code")
        transaction_id = _text(_dig(payload, "data", "id"))
        if not isinstance(code, int) or code == 0 or code == 99:
            # No code, "unknown", or "pending": not a clear yes or no.
            _log.error("fluidpay.charge_unclear", status=response.status_code)
            raise ServiceUnavailableError("the payment provider gave no clear answer")
        return ChargeOutcome(transaction_id=transaction_id, approved=code == _APPROVED, code=code)
