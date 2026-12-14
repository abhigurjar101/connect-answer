"""The eFax and Faxage adapters against `httpx.MockTransport` answers, and how a client's fax
route picks the adapter. Every request and answer shape here is UNPROVEN: no real account
has been called. Synthetic data only."""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs
from uuid import UUID

import httpx
import pytest

from connect.composition.intake.connections import FaxVendors, NoFaxAccount
from connect.integrations.fax.credentials import (
    EfaxAccount,
    FaxageAccount,
    SecretStoreFaxAccounts,
    fax_secret_name,
)
from connect.integrations.fax.efax import EfaxFax
from connect.integrations.fax.faxage import FaxageFax
from connect.integrations.fax.simulator import SimulatedFaxVendor
from connect.integrations.ports import (
    Attachment,
    FaxMarksHandled,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
)
from connect.modules.intake.domain.connections import Connections
from connect.platform.config.settings import Settings
from connect.platform.secrets.store import LocalSecretStore

BASE = "https://efax.test/v1"
NOW = datetime(2026, 11, 29, 15, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
EFAX = EfaxAccount(client_id="client-1", client_secret="test-secret-1", user_id="user-1")
FAXAGE = FaxageAccount(username="worker", company="12345", password="test-password-1")
PDF = b"%PDF-1.4 synthetic"
FORM = Attachment("request.pdf", "application/pdf", PDF)


class Recorder:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answer(request)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def _token(request: httpx.Request) -> httpx.Response | None:
    if request.url.path.endswith("/tokens"):
        return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
    return None


def _efax(answer: Any) -> tuple[EfaxFax, Recorder]:
    def answering(request: httpx.Request) -> httpx.Response:
        return _token(request) or answer(request)

    recorder = Recorder(answering)
    return EfaxFax(
        base_url=BASE, account=EFAX, transport=recorder.transport(), clock=lambda: NOW
    ), recorder


# ---- eFax ----------------------------------------------------------------------------------


def test_efax_lists_received_faxes_page_by_page_downloads_and_marks_handled() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/faxes"):
            if request.url.params.get("page_token") == "p2":
                return httpx.Response(
                    200,
                    json={
                        "faxes": [
                            {
                                "fax_id": "F2",
                                "completed_timestamp": "2026-11-29T15:05:00Z",
                                "originating_fax_number": "+15550100199",
                                "pages": 2,
                            },
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "faxes": [
                        {
                            "fax_id": "F1",
                            "completed_timestamp": "2026-11-29T15:01:00Z",
                            "originating_fax_number": "+15550100198",
                            "pages": 1,
                        },
                        {"fax_id": "OLD", "completed_timestamp": "2026-11-29T14:00:00Z"},
                    ],
                    "next_page_token": "p2",
                },
            )
        if request.url.path.endswith("/faxes/F1/image"):
            return httpx.Response(200, content=PDF, headers={"content-type": "application/pdf"})
        if request.url.path.endswith("/faxes/F2/image"):
            return httpx.Response(
                200, json={"image": base64.b64encode(PDF).decode(), "type": "pdf"}
            )
        if request.method == "PATCH":
            return httpx.Response(204)
        return httpx.Response(404)

    fax, recorder = _efax(answer)
    mails = fax.fetch(after=NOW, limit=10)
    assert [(m.message_id, m.subject) for m in mails] == [
        ("efax:F1", "Fax from 5550100198"),
        ("efax:F2", "Fax from 5550100199"),
    ]
    listed = next(r for r in recorder.requests if r.url.path.endswith("/faxes"))
    assert listed.url.params["direction"] == "INBOUND"
    assert listed.headers["Authorization"] == "Bearer tok-1"
    assert listed.headers["user-id"] == "user-1"
    assert fax.files(mails[0])[0].data == PDF
    assert fax.files(mails[1])[0].data == PDF
    fax.mark_handled(mails[0])
    patched = recorder.requests[-1]
    assert (patched.method, json.loads(patched.content)) == ("PATCH", {"viewed": True})
    # One sign-in for all of it.
    assert sum(1 for r in recorder.requests if r.url.path.endswith("/tokens")) == 1
    assert isinstance(fax, FaxMarksHandled)


def test_efax_sends_with_our_key_looks_a_send_up_and_reads_delivery() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/faxes"):
            return httpx.Response(200, json={"fax_id": "S1"})
        if (
            request.url.path.endswith("/faxes")
            and request.url.params.get("direction") == "OUTBOUND"
        ):
            key = request.url.params["client_reference"]
            return httpx.Response(200, json={"faxes": [{"fax_id": "S1"}] if key == "k-1" else []})
        if request.url.path.endswith("/faxes/S1/status"):
            return httpx.Response(200, json={"fax_status": "SENT"})
        return httpx.Response(404)

    fax, recorder = _efax(answer)
    sent = fax.send(
        to_number="(555) 010-0199",
        subject="Order",
        body="Words",
        idempotency_key="k-1",
        attachment=FORM,
    )
    assert sent == "S1"
    body = json.loads(
        next(
            r for r in recorder.requests if r.method == "POST" and r.url.path.endswith("/faxes")
        ).content
    )
    assert body["destinations"] == [{"to_number": "+15550100199"}]
    assert body["client_data"] == {"client_reference": "k-1"}
    assert base64.b64decode(body["documents"][0]["document_content"]) == PDF
    # The engine's "never send twice" guard asks eFax by our key.
    assert fax.sent_reference("k-1") == "S1"
    assert fax.sent_reference("k-2") is None
    assert fax.delivery_state("S1") == "delivered"


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, NotConnected),
        (403, NotConnected),
        (503, NoAnswer),
        (429, NoAnswer),
        (422, OutsideSystemError),
    ],
)
def test_efax_errors_map_to_the_port(status: int, error: type[Exception]) -> None:
    fax, _r = _efax(lambda request: httpx.Response(status, json={"error_code": "E1"}))
    with pytest.raises(error):
        fax.fetch(after=NOW, limit=5)


def test_efax_timeout_is_no_answer_and_a_missing_account_is_not_connected() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    fax, _r = _efax(answer)
    with pytest.raises(NoAnswer):
        fax.send(to_number="5550100199", subject="s", body="b", idempotency_key="k")
    empty = EfaxFax(base_url="", account=EFAX)
    with pytest.raises(NotConnected):
        empty.fetch(after=NOW, limit=1)


# ---- Faxage --------------------------------------------------------------------------------


def _faxage(answer: Any) -> tuple[FaxageFax, Recorder]:
    recorder = Recorder(answer)
    return FaxageFax(account=FAXAGE, transport=recorder.transport()), recorder


def _op(request: httpx.Request) -> dict[str, list[str]]:
    return parse_qs(request.content.decode())


def test_faxage_lists_downloads_and_never_claims_to_mark_handled() -> None:
    listing = (
        "501\t2026-11-29 15:02:00\tCSID\t5550100199\t5550100100\t2\n"
        "400\t2026-11-29 14:00:00\tCSID\t5550100111\t5550100100\t1\n"
    )

    def answer(request: httpx.Request) -> httpx.Response:
        op = _op(request)["operation"][0]
        if op == "listfax":
            return httpx.Response(200, text=listing, headers={"content-type": "text/plain"})
        if op == "getfax":
            return httpx.Response(200, content=PDF, headers={"content-type": "application/pdf"})
        return httpx.Response(200, text="ERR99: unknown", headers={"content-type": "text/plain"})

    fax, recorder = _faxage(answer)
    mails = fax.fetch(after=NOW, limit=10)
    assert [(m.message_id, m.subject) for m in mails] == [("faxage:501", "Fax from 5550100199")]
    first = _op(recorder.requests[0])
    assert (first["username"], first["company"]) == (["worker"], ["12345"])
    assert fax.files(mails[0])[0].data == PDF
    assert _op(recorder.requests[-1])["faxid"] == ["501"]
    calls = len(recorder.requests)
    fax.mark_handled(mails[0])
    assert len(recorder.requests) == calls  # no request: Faxage documents no "mark read"


def test_faxage_sends_a_pdf_reads_the_job_and_cannot_look_a_send_up() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        op = _op(request)["operation"][0]
        if op == "sendfax":
            return httpx.Response(200, text="JOBID: 9876", headers={"content-type": "text/plain"})
        if op == "status":
            line = "9876\t1\tOrder\t5550100199\tsuccess\tSent OK\t\t\t"
            return httpx.Response(200, text=line, headers={"content-type": "text/plain"})
        return httpx.Response(500)

    fax, recorder = _faxage(answer)
    assert (
        fax.send(
            to_number="1-555-010-0199",
            subject="Order",
            body="b",
            idempotency_key="k",
            attachment=FORM,
        )
        == "9876"
    )
    sent = _op(recorder.requests[0])
    assert sent["faxno"] == ["5550100199"]
    assert base64.b64decode(sent["faxfiledata[]"][0]) == PDF
    assert fax.delivery_state("9876") == "delivered"
    # No lookup by key: the engine asks a person instead of sending blindly again.
    assert getattr(fax, "sent_reference", None) is None


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("ERR02: Login incorrect", NotConnected),
        ("ERR01: Database error", NoAnswer),
        ("ERR08: Bad number", OutsideSystemError),
    ],
)
def test_faxage_error_lines_map_to_the_port(text: str, error: type[Exception]) -> None:
    fax, _r = _faxage(
        lambda request: httpx.Response(200, text=text, headers={"content-type": "text/plain"})
    )
    with pytest.raises(error):
        fax.send(to_number="5550100199", subject="s", body="b", idempotency_key="k")


def test_faxage_http_failures_map_to_the_port() -> None:
    fax, _r = _faxage(lambda request: httpx.Response(502))
    with pytest.raises(NoAnswer):
        fax.fetch(after=NOW, limit=1)


# ---- the route picks the adapter -----------------------------------------------------------


def _settings(tmp: Path, **values: Any) -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        secret_store="local",
        local_secret_store_path=str(tmp / "con1_secrets.json"),
        **values,
    )


def test_the_route_picks_the_vendor_with_the_clients_account(tmp_path: Path) -> None:
    vendor = Connections(tenant_id=TENANT, fax_route="faxage", fax_started_at=NOW)
    mailbox = Connections(tenant_id=TENANT)
    off = FaxVendors(_settings(tmp_path, env="dev"))
    assert off.sender(TENANT, mailbox) is None and off.inbox(TENANT, vendor) is None
    # A vendor chosen while vendors are off here: sends say "not connected", nothing is read.
    blocked = off.sender(TENANT, vendor)
    assert isinstance(blocked, NoFaxAccount)
    with pytest.raises(NotConnected, match="Faxage"):
        blocked.send(to_number="5550100199", subject="s", body="b", idempotency_key="k")

    on = _settings(tmp_path, env="dev", intake_fax_vendors_enabled=True, intake_efax_base_url=BASE)
    assert FaxVendors(on).inbox(TENANT, vendor) is None  # no account yet
    store = LocalSecretStore(tmp_path / "con1_secrets.json")
    SecretStoreFaxAccounts(store).put(TENANT, FAXAGE)
    SecretStoreFaxAccounts(store).put(TENANT, EFAX)
    assert "faxage" in fax_secret_name(TENANT, "faxage")
    vendors = FaxVendors(on)
    assert vendors.has_account(TENANT, "faxage") and vendors.has_account(TENANT, "efax")
    assert isinstance(vendors.inbox(TENANT, vendor), FaxageFax)
    assert isinstance(vendors.sender(TENANT, replace(vendor, fax_route="efax")), EfaxFax)


def test_on_a_developers_machine_the_simulator_stands_in(tmp_path: Path) -> None:
    vendor = Connections(tenant_id=TENANT, fax_route="efax", fax_started_at=NOW)
    local = FaxVendors(_settings(tmp_path, env="local"))
    sender = local.sender(TENANT, vendor)
    assert isinstance(sender, SimulatedFaxVendor)
    first = sender.send(to_number="5550100199", subject="s", body="b", idempotency_key="k-local")
    assert (
        sender.send(to_number="5550100199", subject="s", body="b", idempotency_key="k-local")
        == first
    )
    assert sender.sent_reference("k-local") == first
    inbox = local.inbox(TENANT, vendor)
    assert isinstance(inbox, SimulatedFaxVendor)
    inbox.put(
        vendor_id="sim-1", received_at=NOW + timedelta(minutes=1), from_number="5550100199", pdf=PDF
    )
    mail = inbox.fetch(after=NOW, limit=5)[-1]
    assert inbox.files(mail)[0].data == PDF
