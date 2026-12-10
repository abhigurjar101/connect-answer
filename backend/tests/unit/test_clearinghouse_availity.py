"""Availity batch claims (CAQH CORE Phase II HTTP MIME multipart) and REST claim statuses,
against stand-ins built from the public CORE rule and Availity's API guide. Made-up people
and claims only; no network call."""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime
from email import message_from_bytes
from typing import Any

import httpx
import pytest

from connect.integrations.availity.connection import AvailityConnection
from connect.integrations.clearinghouse.availity_claims import AvailityClaims
from connect.integrations.ports import (
    ClaimDetails,
    ClaimPerson,
    ClaimStatusChecker,
    ClaimStatusRequest,
    NotConnected,
    OutgoingClaim,
    OutgoingClaimLine,
    PostalAddress,
    ResponseFiles,
)
from connect.integrations.x12 import X12Translator

CORE = "https://core.availity.test/core"
TOKEN = "https://api.availity.test/availity/v1/token"
STATUS = "https://api.availity.test/availity/v1/claim-statuses"
HOME = PostalAddress("1 Synthetic Way", "Testville", "TX", "75001")
SAM = ClaimPerson("Sample", "Sam", birth_date=date(1970, 1, 1), gender="M", address=HOME)
NOW = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)
FILE_999 = (
    "ISA*00*          *00*          *01*030240928      *ZZ*SUB01          *261203*0800*^*00501*"
    "000000009*0*T*:~GS*FA*030240928*SUB01*20261203*0800*9*X*005010X231A1~"
    "ST*999*0001*005010X231A1~AK1*HC*1*005010X222A1~AK9*A*1*1*1~SE*4*0001~GE*1*9~"
    "IEA*1*000000009~"
)


def _claim(number: str = "CLM-1", **more: Any) -> OutgoingClaim:
    details = ClaimDetails(
        patient=SAM,
        subscriber=SAM,
        billing_address=HOME,
        payer_name="Synthetic Plan",
        submitter_id="SUB01",
        submitter_name="Synthetic DME",
    )
    line = OutgoingClaimLine(1, "E0601", 1, date(2026, 11, 1), date(2026, 11, 1), 90000)
    values: dict[str, Any] = {
        "claim_number": number,
        "payer_id": "SYNPAYER",
        "frequency": "original",
        "billing_name": "Synthetic DME",
        "billing_npi": "1234567893",
        "billing_tax_id": "123456789",
        "member_id": "SYN000111",
        "patient_reference": "contact-1",
        "lines": (line,),
        "total_cents": 90000,
        "diagnoses": ("G47.33",),
        "details": details,
        **more,
    }
    return OutgoingClaim(**values)


def _fields(request: httpx.Request) -> dict[str, str]:
    raw = b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n"
    message = message_from_bytes(raw + request.content)
    found: dict[str, str] = {}
    for part in message.walk():
        name = part.get_param("name", header="content-disposition")
        if isinstance(name, str):
            body = part.get_payload(decode=True)
            found[name] = body.decode() if isinstance(body, bytes) else ""
    return found


def _multipart(fields: dict[str, str]) -> httpx.Response:
    boundary = "core-boundary"
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
        for key, value in fields.items()
    ]
    body = "".join(parts) + f"--{boundary}--\r\n"
    return httpx.Response(
        200,
        content=body.encode(),
        headers={"content-type": f"multipart/form-data; boundary={boundary}"},
    )


class FakeCore:
    def __init__(self, code: str = "Success") -> None:
        self.code = code
        self.sent: list[dict[str, str]] = []
        self.waiting: dict[str, list[tuple[str, str]]] = {
            "X12_999_RetrievalRequest_005010X231A1": [("P-999-1", FILE_999)],
            "X12_835_Request_005010X221A1": [],
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        fields = _fields(request)
        self.sent.append(fields)
        kind = fields["PayloadType"]
        if kind.startswith(("X12_837_", "X12_276_")):
            return _multipart(
                {
                    "PayloadType": "X12_BatchReceiptConfirmation",
                    "ProcessingMode": "Batch",
                    "PayloadID": fields["PayloadID"],
                    "ErrorCode": self.code,
                    "ErrorMessage": "",
                }
            )
        queue = self.waiting.get(kind, [])
        if queue:
            ident, content = queue.pop(0)
            return _multipart(
                {"PayloadType": "X12_999_Response_005010X231A1", "PayloadID": ident,
                 "ErrorCode": "Success", "Payload": content}
            )  # fmt: skip
        return _multipart(
            {"PayloadType": "X12_005010_Response_NoBatchResultsFile", "ErrorCode": "Success"}
        )


def _availity(fake: FakeCore, **more: Any) -> AvailityClaims:
    values: dict[str, Any] = {
        "core_url": CORE,
        "username": "edi-user",
        "password": "edi-password",
        "submitter_id": "SUB01",
        "client": httpx.Client(transport=httpx.MockTransport(fake)),
        "wait": lambda _seconds: None,
        "now": lambda: NOW,
        **more,
    }
    return AvailityClaims(**values)


def test_a_batch_goes_as_an_837_in_a_core_envelope() -> None:
    fake = FakeCore()
    house = _availity(fake)
    assert isinstance(house, ResponseFiles) and isinstance(house, ClaimStatusChecker)
    receipt = house.submit(account="t", reference="BAT-1", claims=[_claim(), _claim("CLM-2")])
    assert receipt.accepted
    (sent,) = fake.sent
    assert sent["PayloadType"] == "X12_837_Request_005010X222A1"
    assert sent["ProcessingMode"] == "Batch"
    assert sent["CORERuleVersion"] == "2.2.0"
    assert sent["SenderID"] == "SUB01" and sent["ReceiverID"] == "030240928"
    assert sent["UserName"] == "edi-user"
    assert sent["TimeStamp"] == "2026-12-03T08:00:00Z"
    payload = sent["Payload"]
    assert sent["PayloadLength"] == str(len(payload.encode()))
    assert sent["Checksum"] == hashlib.sha1(payload.encode()).hexdigest()
    assert receipt.sent_file == payload
    readout = X12Translator().read(payload)
    assert readout.kind == "837P" and readout.claims == 2 and readout.problems == ()
    assert "*01*030240928     " in payload and "*T*:" in payload
    # The same reference is not sent again.
    assert house.submit(account="t", reference="BAT-1", claims=[_claim()]) is receipt
    assert len(fake.sent) == 1


def test_a_refused_batch_and_missing_details_are_not_accepted() -> None:
    refused = _availity(FakeCore(code="PayloadIDMissing")).submit(
        account="t", reference="B", claims=[_claim()]
    )
    assert not refused.accepted and "PayloadIDMissing" in refused.message
    fake = FakeCore()
    missing = _availity(fake).submit(account="t", reference="B", claims=[_claim(details=None)])
    assert not missing.accepted and "CLM-1" in missing.message
    assert fake.sent == []


def test_response_files_are_picked_up_until_none_is_waiting() -> None:
    fake = FakeCore()
    files = _availity(fake).responses(account="t", after="")
    assert [f.name for f in files] == ["availity-999-P-999-1"]
    assert X12Translator().read(files[0].content).functional[0].state == "accepted"
    kinds = [sent["PayloadType"] for sent in fake.sent]
    assert kinds == [
        "X12_999_RetrievalRequest_005010X231A1",
        "X12_999_RetrievalRequest_005010X231A1",
        "X12_277CA_Request_Batch_Results_005010X214E1_2",
        "X12_835_Request_005010X221A1",
        "X12_005010_Request_Batch_Results_277",
    ]


def test_without_settings_availity_claims_are_not_connected() -> None:
    house = AvailityClaims(core_url="", username="", password="", submitter_id="")
    assert not house.configured
    with pytest.raises(NotConnected, match="not connected yet"):
        house.submit(account="t", reference="B", claims=[_claim()])
    with pytest.raises(NotConnected):
        house.responses(account="t", after="")


def _request() -> ClaimStatusRequest:
    return ClaimStatusRequest(
        claim_number="CLM-1",
        payer_id="SYNPAYER",
        billing_name="Synthetic DME",
        billing_npi="1234567893",
        member_id="SYN000111",
        subscriber=SAM,
        total_cents=90000,
        service_from=date(2026, 11, 1),
        service_to=date(2026, 11, 1),
    )


def test_without_the_rest_api_status_requests_go_as_a_276_batch() -> None:
    fake = FakeCore()
    assert _availity(fake).request_status(account="t", requests=[_request()]) == []
    (sent,) = fake.sent
    assert sent["PayloadType"] == "X12_276_Request_005010X212"
    assert X12Translator().read(sent["Payload"]).kind == "276"


class FakeStatuses:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.polls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url == TOKEN:
            return httpx.Response(200, json={"access_token": "t", "expires_in": 300})
        if request.method == "POST":
            return httpx.Response(
                202,
                json={"id": "CS-1", "statusCode": "0", "status": "In Progress"},
                headers={"location": f"{STATUS}/CS-1"},
            )
        self.polls += 1
        return httpx.Response(
            200,
            json={
                "id": "CS-1",
                "statusCode": "4",
                "claimStatuses": [
                    {
                        "patientControlNumber": "CLM-1",
                        "claimControlNumber": "PAYER-1001",
                        "statusDetails": [
                            {
                                "category": "Finalized/Payment",
                                "categoryCode": "F1",
                                "statusCode": "65",
                                "effectiveDate": "2026-12-01",
                                "paymentAmount": "720.00",
                            }
                        ],
                    }
                ],
            },
        )


def test_claim_status_through_the_rest_api_is_polled_until_complete() -> None:
    fake = FakeStatuses()
    client = httpx.Client(transport=httpx.MockTransport(fake))
    connection = AvailityConnection(
        token_url=TOKEN, client_id="id", client_secret="s", client=client, wait=lambda _s: None
    )
    house = _availity(FakeCore(), status_url=STATUS, connection=connection)
    (answer,) = house.request_status(account="t", requests=[_request()])
    assert (answer.claim_number, answer.category, answer.status_code) == ("CLM-1", "F1", "65")
    assert answer.paid_cents == 72000 and answer.payer_claim_number == "PAYER-1001"
    assert answer.at == datetime(2026, 12, 1, tzinfo=UTC)
    post = next(r for r in fake.requests if r.method == "POST" and str(r.url) == STATUS)
    assert post.headers["X-HTTP-Method-Override"] == "GET"
    form = dict(httpx.QueryParams(post.content.decode()))
    assert form["payer.id"] == "SYNPAYER" and form["subscriber.memberId"] == "SYN000111"
    assert form["fromDate"] == "2026-11-01"
    assert fake.polls == 1
