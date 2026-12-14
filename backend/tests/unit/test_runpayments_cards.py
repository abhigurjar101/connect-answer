"""Run Payments' saved cards (decision P22, changed 30 November 2026) against a stand-in
of the shapes we guessed. UNPROVEN: none of these shapes was checked against Run; the
tests pin our side (the key rides on the charge, an unknown answer is looked up before a
resend, a number is never kept). Synthetic values only; no network call."""

from __future__ import annotations

import json
from typing import Any

import httpx

from connect.composition.billing.wiring import build_payment_provider, stored_card_port
from connect.integrations.payments.fake import FakePayments
from connect.integrations.payments.runpayments import (
    FixedKeys,
    RunPayments,
    card_session_id,
    charge_id_for,
)
from connect.integrations.ports import StoredCardPort
from connect.platform.config.settings import Settings

API = "https://javelin.runpayments.test/api/v1/"
REPORTING = "https://apps.runpayments.test/ords/sprint/api/3p/v1/"


class FakeRun:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.transactions: list[dict[str, Any]] = []
        self.charge_status = 200
        self.charge: dict[str, Any] = {"result": "approved", "trans_id": "T-9", "amount": 8000}
        self.timeout = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "report-token", "expires_in": 3600})
        if path.endswith("/transactions"):
            return httpx.Response(200, json={"items": self.transactions})
        if path.endswith("/hpp"):
            return httpx.Response(201, json={"url": "https://hpp.runpayments.test/save?c=syn"})
        if path.endswith("/charge"):
            if self.timeout:
                raise httpx.ReadTimeout("no answer")
            return httpx.Response(self.charge_status, json=self.charge)
        if request.method == "DELETE" and "/tokens/" in path:
            return httpx.Response(204)
        return httpx.Response(404, json={"error": "not_found"})


def _run(fake: FakeRun, *, stored_cards: bool = True) -> RunPayments:
    return RunPayments(
        keys=FixedKeys("key-1", ""),
        mid="SYNMID01",
        api_url=API,
        reporting_url=REPORTING,
        reporting_client_id="report-id",
        reporting_client_secret="report-secret",
        stored_cards=stored_cards,
        client=httpx.Client(transport=httpx.MockTransport(fake)),
        wait=lambda _seconds: None,
        clock=lambda: 1_800_000_000.0,
    )


def test_run_is_a_stored_card_port() -> None:
    assert isinstance(_run(FakeRun()), StoredCardPort)
    assert isinstance(FakePayments(), StoredCardPort)


def test_the_card_page_takes_no_money_and_names_our_session() -> None:
    fake = FakeRun()
    run = _run(fake)
    page = run.create_card_session(
        description="Synthetic DME", return_url="https://app.example.test/p", idempotency_key="k1"
    )
    assert page.id == card_session_id("k1") and page.url.startswith("https://hpp.")
    body = json.loads(fake.requests[0].content)
    assert body["amount"] == "0.00" and body["save_card"] is True
    assert {"name": "custom_01", "value": page.id, "is_readonly": True} in body["hpp_options"]
    # The same key gives the same page, without a second call.
    assert run.create_card_session(description="x", return_url="", idempotency_key="k1") == page
    assert len(fake.requests) == 1


def test_the_saved_card_is_read_from_run_and_a_card_number_is_never_kept() -> None:
    fake = FakeRun()
    run = _run(fake)
    sid = card_session_id("k1")
    assert run.saved_card(sid) is None
    fake.transactions = [{"custom_01": sid, "token": "4111111111111111", "last_four": "1111"}]
    assert run.saved_card(sid) is None  # a whole card number is refused
    fake.transactions = [
        {
            "custom_01": sid,
            "token": "tok_synthetic_1",
            "card_type": "Visa",
            "last_four": "1111",
            "exp_date": "1230",
        }
    ]
    card = run.saved_card(sid)
    assert card is not None
    assert (card.token, card.brand, card.last4, card.exp_month, card.exp_year) == (
        "tok_synthetic_1",
        "Visa",
        "1111",
        12,
        2030,
    )


def test_a_charge_carries_our_key_and_is_sent_once_per_key() -> None:
    fake = FakeRun()
    run = _run(fake)
    done = run.charge_token(
        token="tok_synthetic_1", amount_cents=8000, description="Payment", idempotency_key="c1"
    )
    assert (done.state, done.provider_ref, done.amount_cents) == ("approved", "T-9", 8000)
    [sent] = [r for r in fake.requests if r.url.path.endswith("/charge")]
    body = json.loads(sent.content)
    assert body["token"] == "tok_synthetic_1" and body["amount"] == 8000
    assert body["custom_01"] == charge_id_for("c1", 8000) == body["invoice_id"]
    again = run.charge_token(
        token="tok_synthetic_1", amount_cents=8000, description="Payment", idempotency_key="c1"
    )
    assert again == done
    assert len([r for r in fake.requests if r.url.path.endswith("/charge")]) == 1


def test_a_decline_and_an_unclear_answer_are_never_approvals() -> None:
    fake = FakeRun()
    run = _run(fake)
    fake.charge = {"result": "declined", "resp_code": "05", "trans_id": "T-10"}
    declined = run.charge_token(token="t", amount_cents=500, description="", idempotency_key="d")
    assert (declined.state, declined.code) == ("declined", "05")
    fake.charge = {"result": "approved", "trans_id": "T-11", "amount": 999}
    unclear = run.charge_token(token="t", amount_cents=500, description="", idempotency_key="u")
    assert unclear.state == "unknown"  # the amount does not match: a person looks
    fake.charge_status = 500
    fake.charge = {}
    broken = run.charge_token(token="t", amount_cents=500, description="", idempotency_key="b")
    assert broken.state == "unknown"


def test_a_charge_with_no_answer_is_looked_up_by_its_key_before_a_resend() -> None:
    fake = FakeRun()
    run = _run(fake)
    fake.timeout = True
    lost = run.charge_token(token="t", amount_cents=8000, description="", idempotency_key="c2")
    assert lost.state == "unknown"
    # Run did take it: the reporting rows carry our key.
    fake.transactions = [
        {
            "custom_01": charge_id_for("c2", 8000),
            "trans_id": "T-12",
            "trans_status_id": 1,
            "amount": 8000,
        }
    ]
    found = run.charge_result(idempotency_key="c2", amount_cents=8000)
    assert (found.state, found.provider_ref) == ("approved", "T-12")
    fake.transactions = []
    assert run.charge_result(idempotency_key="nothing", amount_cents=8000).state == "unknown"


def test_a_saved_card_is_removed_at_run() -> None:
    fake = FakeRun()
    assert _run(fake).delete_token("tok_synthetic_1") is True
    assert fake.requests[-1].method == "DELETE"
    assert fake.requests[-1].url.path.endswith("/tokens/tok_synthetic_1")


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_saved_cards_are_offered_only_once_switched_on() -> None:
    run = {
        "patient_payments_provider": "runpayments",
        "runpayments_api_key": "key",
        "runpayments_mid": "MID",
        "runpayments_reporting_client_id": "id",
        "runpayments_reporting_client_secret": "secret",
    }
    assert stored_card_port(build_payment_provider(_settings(env="dev", **run))) is None
    on = stored_card_port(
        build_payment_provider(_settings(env="dev", runpayments_stored_cards=True, **run))
    )
    assert isinstance(on, RunPayments)
    # No provider: nothing, and the patient link says payment is taken at setup.
    assert stored_card_port(build_payment_provider(_settings(env="dev"))) is None
    assert isinstance(
        stored_card_port(build_payment_provider(_settings(env="local"))), FakePayments
    )
