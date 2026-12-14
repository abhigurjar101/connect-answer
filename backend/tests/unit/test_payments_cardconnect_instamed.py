"""CardConnect and InstaMed behind the payment port, against a mock transport only: no
request leaves the machine. Every value is invented."""

from __future__ import annotations

import json

import httpx
import pytest

from connect.composition.billing.wiring import build_payment_provider, payment_provider_name
from connect.integrations.payments.cardconnect import CardConnectPayments, cents_of
from connect.integrations.payments.instamed import InstaMedPayments
from connect.integrations.ports import NotConnected
from connect.platform.config.settings import Settings


def _cardconnect(handler: httpx.MockTransport) -> CardConnectPayments:
    return CardConnectPayments(
        gateway_url="https://sample-uat.cardconnect.com/cardconnect/rest",
        username="sample-user",
        password="sample-pass",
        merchant_id="000000000001",
        page_url="https://sample.securepayments.cardpointe.com/pay",
        client=httpx.Client(transport=handler),
        wait=lambda _s: None,
    )


def test_cardconnect_page_result_and_refund() -> None:
    seen: list[httpx.Request] = []
    state = {"respstat": "", "amount": "25.00"}

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.headers["Authorization"].startswith("Basic ")
        if request.url.path.endswith("/refund"):
            body = json.loads(request.content)
            assert body["amount"] == "10.00" and body["retref"] == "R1"
            return httpx.Response(200, json={"respstat": "A", "retref": "R2"})
        if not state["respstat"]:
            return httpx.Response(404)
        return httpx.Response(
            200, json=[{"respstat": state["respstat"], "retref": "R1", "amount": state["amount"]}]
        )

    pay = _cardconnect(httpx.MockTransport(answer))
    session = pay.create_session(
        amount_cents=2500,
        description="Balance",
        return_url="https://example.test/back",
        idempotency_key="k1",
    )
    assert session.url.startswith("https://sample.securepayments.cardpointe.com/pay?total=25.00")
    assert (
        pay.create_session(amount_cents=2500, description="", return_url="", idempotency_key="k1")
        == session
    )
    assert not seen, "making the page calls nothing"
    assert pay.result(session.id).state == "pending"
    state["respstat"] = "A"
    paid = pay.result(session.id)
    assert (paid.state, paid.provider_ref, paid.amount_cents) == ("paid", "R1", 2500)
    state["amount"] = "2400"
    assert pay.result(session.id).state == "pending", (
        "an amount that does not match waits for a person"
    )
    state.update(respstat="C", amount="25.00")
    assert pay.result(session.id).state == "failed"
    refund = pay.refund(provider_ref="R1", amount_cents=1000, idempotency_key="r1")
    assert refund.state == "refunded"
    assert pay.refund(provider_ref="R1", amount_cents=1000, idempotency_key="r1") is refund
    assert pay.verify_event(body=b"{}", signature="x") is None
    assert cents_of("12.34") == 1234 and cents_of("1234") == 1234 and cents_of("") is None


def test_instamed_page_result_and_refund() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.headers["api-key"] == "sample-key"
        body = json.loads(request.content)
        if request.url.path.endswith("/ssotoken"):
            assert body["Amount"] == "40.00"
            return httpx.Response(200, json={"relayState": "relay-1"})
        if request.url.path.endswith("/payment/search"):
            return httpx.Response(
                200,
                json={
                    "Transactions": [
                        {"TransactionStatus": "C", "TransactionID": "T1", "Amount": "40.00"}
                    ]
                },
            )
        return httpx.Response(200, json={"TransactionStatus": "D"})

    pay = InstaMedPayments(
        api_key="sample-key",
        api_secret="sample-secret",
        outlet_id="OUT1",
        client=httpx.Client(transport=httpx.MockTransport(answer)),
        wait=lambda _s: None,
    )
    session = pay.create_session(
        amount_cents=4000,
        description="",
        return_url="https://example.test/back",
        idempotency_key="k2",
    )
    assert session.url.endswith("relayState=relay-1")
    paid = pay.result(session.id)
    assert (paid.state, paid.provider_ref) == ("paid", "T1")
    assert pay.refund(provider_ref="T1", amount_cents=100, idempotency_key="r").state == "failed"


def test_a_provider_not_set_up_is_not_offered() -> None:
    bare = CardConnectPayments(
        gateway_url="", username="", password="", merchant_id="", page_url=""
    )
    assert not bare.configured
    with pytest.raises(NotConnected):
        bare.create_session(amount_cents=100, description="", return_url="", idempotency_key="k")
    named = Settings(env="dev", patient_payments_provider="cardconnect")  # pyright: ignore[reportCallIssue]
    assert build_payment_provider(named) is None
    ready = Settings(  # pyright: ignore[reportCallIssue]
        env="dev",
        patient_payments_provider="instamed",
        instamed_api_key="sample-key",
        instamed_api_secret="sample-secret",
        instamed_outlet_id="OUT1",
    )
    assert payment_provider_name(build_payment_provider(ready)) == "instamed"
