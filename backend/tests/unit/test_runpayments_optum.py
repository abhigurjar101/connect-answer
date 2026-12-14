"""Run Payments and Optum against recorded-shape stand-ins taken from their public
documentation. Synthetic amounts, members and claims only; no network call."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

import httpx
import pytest

from connect.composition.billing import wiring as billing_host
from connect.composition.billing.wiring import build_clearinghouse, build_payment_provider
from connect.integrations.clearinghouse.fake import FakeClearinghouse
from connect.integrations.clearinghouse.optum import OptumClearinghouse
from connect.integrations.payments.fake import FakePayments
from connect.integrations.payments.runpayments import (
    FixedKeys,
    RunPayments,
    matches,
    session_id_for,
)
from connect.integrations.ports import NotConnected
from connect.platform.config.settings import Settings
from connect.platform.secrets.store import MemorySecretStore

API = "https://javelin.runpayments.test/api/v1/"
REPORTING = "https://apps.runpayments.test/ords/sprint/api/3p/v1/"


class FakeRun:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.transactions: list[dict[str, Any]] = []
        self.page_status = 201
        self.refund: dict[str, Any] = {"result": "approved", "trans_id": "RFD-1"}
        self.key_status = 200
        self.refused_keys: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        auth = request.headers.get("Authorization", "")
        if path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "report-token", "expires_in": 3600})
        if path.endswith("/transactions"):
            return httpx.Response(200, json={"items": self.transactions})
        if path.endswith("/api_keys/refresh"):
            return httpx.Response(
                self.key_status,
                json={
                    "api_key": "key-2",
                    "public_key": "pub",
                    "refresh_token": "refresh-2",
                    "api_key_expires_at": 1_900_000_000,
                    "refresh_token_expires_at": 1_900_000_000,
                },
            )
        if auth.removeprefix("Bearer ") in self.refused_keys:
            return httpx.Response(401, json={"error": "invalid_token"})
        if path.endswith("/hpp"):
            return httpx.Response(
                self.page_status,
                json={
                    "success": True,
                    "message": "HPP created successfully",
                    "url": "https://hpp.runpayments.test/payment?client_id=synthetic",
                },
            )
        if path.endswith("/void-or-refund"):
            return httpx.Response(200, json=self.refund)
        return httpx.Response(404, json={"error": "not_found"})


def _run(fake: FakeRun, *, refresh: str = "", secret: str = "") -> RunPayments:
    return RunPayments(
        keys=FixedKeys("key-1", refresh),
        mid="SYNMID01",
        api_url=API,
        reporting_url=REPORTING,
        reporting_client_id="report-id",
        reporting_client_secret="report-secret",
        webhook_secret=secret,
        client=httpx.Client(transport=httpx.MockTransport(fake)),
        wait=lambda _seconds: None,
        clock=lambda: 1_800_000_000.0,
    )


def test_a_payment_page_is_locked_to_the_amount_and_names_our_session() -> None:
    fake = FakeRun()
    run = _run(fake)
    session = run.create_session(
        amount_cents=12345,
        description="Intake",
        return_url="https://app.example.test/p/paid",
        idempotency_key="intake:case-1",
    )
    assert session.url.startswith("https://hpp.runpayments.test/")
    assert session.id == session_id_for("intake:case-1", 12345)
    [page] = fake.requests
    assert page.headers["Authorization"] == "Bearer key-1"
    body = json.loads(page.content)
    assert body["amount"] == "123.45" and body["lock_amount"] is True
    assert body["disable_after_payment"] is True and body["cc_mid"] == "SYNMID01"
    assert {"name": "custom_01", "value": session.id, "is_readonly": True} in body["hpp_options"]
    # The same key gives the same page without a second call.
    again = run.create_session(
        amount_cents=12345, description="Intake", return_url="", idempotency_key="intake:case-1"
    )
    assert again == session and len(fake.requests) == 1


def test_a_payment_is_recorded_only_when_its_amount_is_the_pages() -> None:
    fake = FakeRun()
    run = _run(fake)
    sid = session_id_for("k", 12345)
    assert run.result(sid).state == "pending"
    fake.transactions = [
        {"trans_id": "T-1", "custom_01": sid, "trans_status_id": 3, "amount": 12345}
    ]
    paid = run.result(sid)
    assert (paid.state, paid.provider_ref, paid.amount_cents) == ("paid", "T-1", 12345)
    fake.transactions[0]["amount"] = 123.45
    assert run.result(sid).state == "paid"
    fake.transactions[0]["amount"] = 50
    assert run.result(sid).state == "pending"
    fake.transactions = [{"trans_id": "T-2", "custom_01": sid, "trans_status_id": 4}]
    assert run.result(sid).state == "failed"
    # Another page's transaction is never taken for this one.
    fake.transactions = [{"trans_id": "T-3", "custom_01": "rp_x_1", "trans_status_id": 3}]
    assert run.result(sid).state == "pending"
    look = [r for r in fake.requests if r.url.path.endswith("/transactions")][-1]
    assert json.loads(look.url.params["q"]) == {"mid": "SYNMID01", "custom_01": sid}
    assert look.headers["Authorization"] == "Bearer report-token"
    assert matches("1.1", 110) and not matches("abc", 110)


def test_a_refund_is_sent_once_per_key_and_only_an_approval_counts() -> None:
    fake = FakeRun()
    run = _run(fake)
    done = run.refund(provider_ref="T-1", amount_cents=500, idempotency_key="r1")
    assert (done.state, done.provider_ref, done.amount_cents) == ("refunded", "RFD-1", 500)
    assert run.refund(provider_ref="T-1", amount_cents=500, idempotency_key="r1") == done
    sent = [r for r in fake.requests if r.url.path.endswith("/void-or-refund")]
    assert len(sent) == 1
    assert json.loads(sent[0].content) == {"trans_id": "T-1", "mid": "SYNMID01", "amount": 500}
    fake.refund = {"result": "declined"}
    unclear = run.refund(provider_ref="T-1", amount_cents=500, idempotency_key="r2")
    assert unclear.state == "failed" and "Run Merchant" in unclear.message


def test_an_expired_api_key_is_refreshed_once_with_the_refresh_token() -> None:
    fake = FakeRun()
    fake.refused_keys = {"key-1"}
    run = _run(fake, refresh="refresh-1")
    run.create_session(amount_cents=100, description="x", return_url="", idempotency_key="k")
    refresh = next(r for r in fake.requests if r.url.path.endswith("/api_keys/refresh"))
    assert refresh.headers["Authorization"] == "Bearer refresh-1"
    assert json.loads(refresh.content) == {"token": "key-1"}
    assert fake.requests[-1].headers["Authorization"] == "Bearer key-2"

    without = FakeRun()
    without.refused_keys = {"key-1"}
    with pytest.raises(NotConnected):
        _run(without).create_session(
            amount_cents=100, description="x", return_url="", idempotency_key="k"
        )


def test_a_notice_is_believed_only_with_its_signature_and_settles_nothing_itself() -> None:
    run = _run(FakeRun(), secret="hook-secret")
    sid = session_id_for("k", 100)
    body = json.dumps(
        {"event_type": "transaction.entered", "payload": {"invoice_id": sid}}
    ).encode()
    good = "sha256=" + hmac.new(b"hook-secret", body, hashlib.sha256).hexdigest()
    event = run.verify_event(body=body, signature=good)
    assert event is not None and event.session_id == sid and event.state == "pending"
    assert run.verify_event(body=body, signature="sha256=00") is None
    assert _run(FakeRun()).verify_event(body=body, signature=good) is None


def test_the_access_check_only_signs_in_to_reporting() -> None:
    fake = FakeRun()
    _run(fake).check_access()
    [token] = fake.requests
    assert token.url.path == "/ords/sprint/oauth/token"
    expected = base64.b64encode(b"report-id:report-secret").decode()
    assert token.headers["Authorization"] == f"Basic {expected}"


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_the_payment_provider_is_chosen_by_a_setting() -> None:
    run = {
        "patient_payments_provider": "runpayments",
        "runpayments_api_key": "key",
        "runpayments_mid": "MID",
        "runpayments_reporting_client_id": "id",
        "runpayments_reporting_client_secret": "secret",
    }
    assert isinstance(build_payment_provider(_settings(env="dev", **run)), RunPayments)
    assert build_payment_provider(_settings(env="dev")) is None
    assert isinstance(build_payment_provider(_settings(env="local")), FakePayments)
    half = {**run, "runpayments_mid": ""}
    assert build_payment_provider(_settings(env="dev", **half)) is None


# ---- the clearinghouse (Optum's own tests: test_clearinghouse_optum.py) -----------------


def test_the_clearinghouse_is_chosen_by_a_setting() -> None:
    optum = {"clearinghouse_provider": "optum", "optum_client_id": "id", "optum_client_secret": "s"}
    assert isinstance(build_clearinghouse(_settings(env="dev", **optum)), OptumClearinghouse)
    assert build_clearinghouse(_settings(env="dev")) is None
    assert isinstance(build_clearinghouse(_settings(env="local")), FakeClearinghouse)


def test_a_refreshed_key_pair_is_kept_in_the_secret_store_and_read_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = MemorySecretStore()
    monkeypatch.setattr(billing_host, "build_secret_store", lambda _settings: store)
    settings = _settings(runpayments_api_key="key-1", runpayments_refresh_token="refresh-1")
    keys = billing_host.SecretStoreKeys(settings)
    assert keys.load() == ("key-1", "refresh-1", 0.0)
    keys.keep("key-2", "refresh-2", 1_900_000_000.0)
    assert billing_host.SecretStoreKeys(settings).load() == ("key-2", "refresh-2", 1_900_000_000.0)
    # Without a refresh token the store is never read.
    monkeypatch.setattr(billing_host, "build_secret_store", lambda _settings: 1 / 0)
    plain = billing_host.SecretStoreKeys(_settings(runpayments_api_key="key-9"))
    assert plain.load() == ("key-9", "", 0.0)
