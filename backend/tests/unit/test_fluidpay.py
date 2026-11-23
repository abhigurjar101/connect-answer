"""The FluidPay adapter against a fake HTTP server: what it sends, how it reads the
answers, and that it never guesses about a charge."""

import json

import httpx
import pytest

from connect.integrations.payments.fluidpay.client import FluidPayPayments
from connect.integrations.ports import ChargeOutcome
from connect.platform.common.errors import (
    IntegrationNotConfigured,
    ServiceUnavailableError,
    ValidationError,
)

KEY = "test-secret-key"
BASE = "https://sandbox.fluidpay.test"


class Server:
    def __init__(self, status: int = 200, body: object = None, error: bool = False) -> None:
        self.status = status
        self.body = body
        self.error = error
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error:
            raise httpx.ConnectTimeout("no answer")
        if isinstance(self.body, str):
            return httpx.Response(self.status, text=self.body)
        return httpx.Response(self.status, json=self.body)

    def payments(self) -> FluidPayPayments:
        return FluidPayPayments(
            api_key=KEY, base_url=BASE, client=httpx.Client(transport=httpx.MockTransport(self))
        )

    def sent(self) -> dict[str, object]:
        return json.loads(self.requests[-1].content)


CUSTOMER = {
    "status": "success",
    "data": {
        "id": "cus_abc",
        "data": {
            "customer": {
                "defaults": {"payment_method_id": "pm_abc", "payment_method_type": "card"},
                "payments": {
                    "cards": [
                        {
                            "id": "pm_abc",
                            "card_type": "visa",
                            "expiration_date": "12/30",
                            "masked_number": "411111******1111",
                        }
                    ]
                },
            }
        },
    },
}


def _charge(payments: FluidPayPayments) -> ChargeOutcome:
    return payments.charge(
        customer_id="cus_abc",
        payment_method_id="pm_abc",
        amount_cents=79900,
        currency="USD",
        reference="invoice-1",
        idempotency_key="11111111-1111-5111-8111-111111111111",
    )


def test_saving_a_card_exchanges_the_token_for_a_vault_customer() -> None:
    server = Server(body=CUSTOMER)
    saved = server.payments().save_card(
        token="tok_123", description="Example Clinic", email="owner@example.test"
    )
    request = server.requests[0]
    assert (request.method, str(request.url)) == ("POST", f"{BASE}/api/vault/customer")
    assert request.headers["authorization"] == KEY
    assert server.sent()["default_payment"] == {"token": "tok_123"}
    assert (saved.customer_id, saved.payment_method_id) == ("cus_abc", "pm_abc")
    assert (saved.brand, saved.last4, saved.expires) == ("visa", "1111", "12/30")


def test_a_refused_or_expired_token_is_the_customers_to_fix() -> None:
    with pytest.raises(ValidationError):
        Server(status=400, body={"status": "failed", "msg": "invalid token"}).payments().save_card(
            token="tok_old", description="Example Clinic", email="owner@example.test"
        )


def test_saving_a_card_fails_cleanly_when_fluidpay_is_down_or_odd() -> None:
    for server in (Server(error=True), Server(status=500, body={}), Server(body={"data": {}})):
        with pytest.raises(ServiceUnavailableError) as caught:
            server.payments().save_card(
                token="tok_123", description="Example Clinic", email="owner@example.test"
            )
        assert KEY not in caught.value.message
        assert "tok_123" not in caught.value.message


def test_an_approved_charge() -> None:
    server = Server(body={"status": "success", "data": {"id": "txn_1", "response_code": 100}})
    outcome = _charge(server.payments())
    assert (outcome.approved, outcome.transaction_id, outcome.code) == (True, "txn_1", 100)
    body = server.sent()
    assert str(server.requests[0].url) == f"{BASE}/api/transaction"
    assert (body["type"], body["amount"], body["currency"]) == ("sale", 79900, "USD")
    assert body["idempotency_key"] == "11111111-1111-5111-8111-111111111111"
    assert body["payment_method"] == {
        "customer": {
            "id": "cus_abc",
            "payment_method_id": "pm_abc",
            "payment_method_type": "card",
        }
    }


def test_a_declined_charge_is_a_clear_no() -> None:
    server = Server(body={"status": "success", "data": {"id": "txn_2", "response_code": 202}})
    outcome = _charge(server.payments())
    assert (outcome.approved, outcome.code) == (False, 202)


@pytest.mark.parametrize(
    "server",
    [
        Server(error=True),
        Server(status=502, body="<html>bad gateway</html>"),
        Server(body={"status": "success", "data": {"id": "txn_3"}}),
        Server(body={"status": "success", "data": {"id": "txn_3", "response_code": 0}}),
        Server(body={"status": "success", "data": {"id": "txn_3", "response_code": 99}}),
        Server(body={"status": "success", "data": {"response_code": "100"}}),
    ],
)
def test_an_unclear_answer_is_raised_never_guessed(server: Server) -> None:
    with pytest.raises(ServiceUnavailableError):
        _charge(server.payments())


def test_nothing_is_sent_without_a_key() -> None:
    server = Server(body=CUSTOMER)
    payments = FluidPayPayments(
        api_key="", base_url=BASE, client=httpx.Client(transport=httpx.MockTransport(server))
    )
    assert not payments.configured
    with pytest.raises(IntegrationNotConfigured):
        _charge(payments)
    with pytest.raises(IntegrationNotConfigured):
        payments.save_card(token="tok", description="x", email="a@example.test")
    payments.forget_card(customer_id="cus_abc")
    assert server.requests == []


def test_forgetting_a_card_never_raises() -> None:
    Server(error=True).payments().forget_card(customer_id="cus_abc")
    server = Server(status=404, body={})
    server.payments().forget_card(customer_id="cus_abc")
    assert (server.requests[0].method, str(server.requests[0].url)) == (
        "DELETE",
        f"{BASE}/api/vault/cus_abc",
    )
