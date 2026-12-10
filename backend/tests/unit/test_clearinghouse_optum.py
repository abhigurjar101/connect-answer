"""Optum against recorded-shape stand-ins taken from its public documentation. Made-up
people, members and claims only; no network call."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from connect.integrations.clearinghouse.optum import (
    OptumClearinghouse,
    claim_body,
    control_number,
    status_body,
)
from connect.integrations.ports import (
    ClaimDetails,
    ClaimPerson,
    ClaimStatusChecker,
    ClaimStatusRequest,
    ClaimValidator,
    NotConnected,
    OutgoingClaim,
    OutgoingClaimLine,
    PostalAddress,
    ResponseFiles,
)
from connect.integrations.x12 import X12Translator

TOKEN = "https://sandbox-apigw.optum.test/apip/auth/v2/token"
BASE = "https://sandbox-apigw.optum.test/medicalnetwork/"
HOME = PostalAddress("1 Synthetic Way", "Testville", "TX", "75001")
SAM = ClaimPerson("Sample", "Sam", birth_date=date(1970, 1, 1), gender="M", address=HOME)
ALEX = ClaimPerson("Sample", "Alex", birth_date=date(2010, 5, 6), gender="F", address=HOME)
NOW = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)
X12_277 = (
    "ISA*00*          *00*          *ZZ*CLAIMSCH       *ZZ*SUB01          *261203*0800*^*00501*"
    "000000007*0*T*:~GS*HN*CLAIMSCH*SUB01*20261203*0800*7*X*005010X212~ST*277*0001*005010X212~"
    "SE*2*0001~GE*1*7~IEA*1*000000007~"
)


def _details(**more: Any) -> ClaimDetails:
    values: dict[str, Any] = {
        "patient": SAM,
        "subscriber": SAM,
        "billing_address": HOME,
        "payer_name": "Synthetic Plan",
        "submitter_id": "SUB01",
        "submitter_name": "Synthetic DME",
        "submitter_phone": "5550100100",
        **more,
    }
    return ClaimDetails(**values)


def _claim(number: str = "CLM-1", **more: Any) -> OutgoingClaim:
    line = OutgoingClaimLine(
        1, "E0601", 1, date(2026, 11, 1), date(2026, 11, 1), 90000, modifiers=("RR",)
    )
    values: dict[str, Any] = {
        "claim_number": number,
        "payer_id": "SYNPAYER",
        "frequency": "original",
        "billing_name": "Synthetic DME",
        "billing_npi": "1234567893",
        "billing_tax_id": "12-3456789",
        "member_id": "SYN000111",
        "patient_reference": "contact-1",
        "lines": (line,),
        "total_cents": 90000,
        "diagnoses": ("G47.33",),
        "details": _details(),
        **more,
    }
    return OutgoingClaim(**values)


class FakeOptum:
    def __init__(self, status: str = "SUCCESS") -> None:
        self.requests: list[httpx.Request] = []
        self.status = status
        self.tokens = 0
        self.reports = ["X3000001.AA", "R5000001.AB", "X3000002.AC"]
        self.processing: set[str] = set()
        self.claim_status: dict[str, Any] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url == TOKEN:
            self.tokens += 1
            return httpx.Response(
                200, json={"access_token": f"t-{self.tokens}", "expires_in": 3600}
            )
        if url == f"{BASE}reports/v2":
            return httpx.Response(200, json={"reports": self.reports, "meta": {}})
        if url.startswith(f"{BASE}reports/v2/"):
            name = url.rsplit("/", 1)[-1]
            if name in self.processing:
                return httpx.Response(413, json={})
            return httpx.Response(200, text=X12_277, headers={"content-type": "text/plain"})
        if url == f"{BASE}claimstatus/v2/":
            return httpx.Response(200, json=self.claim_status)
        body: dict[str, Any] = {
            "status": self.status,
            "controlNumber": "000000001",
            "claimReference": {"correlationId": "COR-1"},
            "editStatus": self.status,
        }
        if self.status != "SUCCESS":
            body["errors"] = [
                {"field": "subscriber.memberId", "description": "Invalid format", "code": "33"}
            ]
        return httpx.Response(200, json=body)


def _optum(fake: FakeOptum, **more: Any) -> OptumClearinghouse:
    return OptumClearinghouse(
        client_id="id",
        client_secret="secret",
        token_url=TOKEN,
        base_url=BASE,
        client=httpx.Client(transport=httpx.MockTransport(fake)),
        wait=lambda _seconds: None,
        clock=lambda: 0.0,
        now=lambda: NOW,
        **more,
    )


def test_optum_offers_the_optional_ports() -> None:
    house = _optum(FakeOptum())
    assert isinstance(house, ResponseFiles)
    assert isinstance(house, ClaimStatusChecker)
    assert isinstance(house, ClaimValidator)


def test_a_claim_is_only_checked_until_sending_is_switched_on() -> None:
    fake = FakeOptum()
    receipt = _optum(fake).submit(account="t", reference="BAT-1", claims=[_claim()])
    assert not receipt.accepted and "not sent to the payer" in receipt.message
    assert fake.requests[-1].url.path.endswith("/professionalclaims/v3/validation")
    body = json.loads(fake.requests[-1].content)
    assert body["claimInformation"]["claimChargeAmount"] == "900.00"
    assert body["subscriber"]["memberId"] == "SYN000111"
    assert body["subscriber"]["dateOfBirth"] == "19700101"
    assert body["billing"]["employerId"] == "123456789"
    assert "dependent" not in body

    sending = FakeOptum()
    house = _optum(sending, mode="submission")
    sent = house.submit(account="t", reference="BAT-2", claims=[_claim("CLM-1"), _claim("CLM-2")])
    assert sent.accepted
    assert len([r for r in sending.requests if r.url.path.endswith("/submission")]) == 2
    assert sending.tokens == 1
    # The same reference gives back the same receipt, nothing sent again.
    before = len(sending.requests)
    assert house.submit(account="t", reference="BAT-2", claims=[_claim()]) is sent
    assert len(sending.requests) == before


def test_a_refused_claim_fails_the_batch_with_optums_reason() -> None:
    receipt = _optum(FakeOptum(status="EDIT"), mode="submission").submit(
        account="t", reference="BAT-3", claims=[_claim()]
    )
    assert not receipt.accepted
    assert "CLM-1" in receipt.message and "Invalid format" in receipt.message


def test_a_claim_without_details_is_not_connected_for_that_claim() -> None:
    fake = FakeOptum()
    receipt = _optum(fake, mode="submission").submit(
        account="t", reference="B", claims=[_claim("CLM-1", details=None), _claim("CLM-2")]
    )
    assert not receipt.accepted
    assert "CLM-1 (not connected" in receipt.message
    assert len([r for r in fake.requests if r.url.path.endswith("/submission")]) == 1


def test_claims_with_unconfirmed_fields_are_held_back_when_sending() -> None:
    line = OutgoingClaimLine(
        1, "E0601", 1, date(2026, 11, 1), date(2026, 11, 30), 90000, authorization_number="A1"
    )
    fake = FakeOptum()
    receipt = _optum(fake, mode="submission").submit(
        account="t", reference="B", claims=[_claim(lines=(line,))]
    )
    assert not receipt.accepted
    assert "prior authorization number" in receipt.message
    assert "service date range" in receipt.message
    assert not any(r.url.path.endswith("/submission") for r in fake.requests)


def test_an_institutional_claim_goes_as_an_837i_to_the_raw_x12_endpoint() -> None:
    line = OutgoingClaimLine(
        1, "E0601", 1, date(2026, 11, 1), date(2026, 11, 1), 90000, revenue_code="0291"
    )
    claim = _claim(lines=(line,), details=_details(form="institutional", type_of_bill="0331"))
    fake = FakeOptum()
    receipt = _optum(fake, mode="submission").submit(account="t", reference="B", claims=[claim])
    assert receipt.accepted
    request = fake.requests[-1]
    assert request.url.path.endswith("/institutionalclaims/v1/raw-x12-submission")
    sent = json.loads(request.content)["x12"]
    assert receipt.sent_file == sent
    readout = X12Translator().read(sent)
    assert readout.kind == "837I" and readout.claims == 1
    assert "*ZZ*CLAIMSCH       *" in sent and "*T*:" in sent


def test_validation_returns_plain_problems() -> None:
    assert _optum(FakeOptum()).validate(account="t", claim=_claim()) == []
    problems = _optum(FakeOptum(status="EDIT")).validate(account="t", claim=_claim())
    assert problems == ["subscriber.memberId: Invalid format (33)"]
    assert _optum(FakeOptum()).validate(account="t", claim=_claim(details=None))


def test_reports_after_the_cursor_are_read_and_never_deleted() -> None:
    fake = FakeOptum()
    house = _optum(fake)
    files = house.responses(account="t", after="X3000001.AA")
    assert [f.name for f in files] == ["R5000001.AB", "X3000002.AC"]
    assert files[0].content.startswith("ISA") and files[0].received_at == NOW
    assert not any(r.method == "DELETE" for r in fake.requests)
    # A cursor that has left the mailbox gives every report (billing keeps each name once).
    assert len(house.responses(account="t", after="GONE")) == 3
    # A report still being made ends the pass, so nothing after it is skipped.
    fake.processing = {"R5000001.AB"}
    assert [f.name for f in house.responses(account="t", after="")] == ["X3000001.AA"]


def test_claim_status_is_asked_live_and_mapped() -> None:
    fake = FakeOptum()
    fake.claim_status = {
        "claims": [
            {
                "claimStatus": {
                    "amountPaid": "720",
                    "effectiveDate": "20261201",
                    "entityCode": "PR",
                    "statusCategoryCode": "F1",
                    "statusCategoryCodeValue": "Finalized/Payment",
                    "statusCode": "65",
                    "tradingPartnerClaimNumber": "PAYER-1001",
                }
            }
        ],
        "status": "success",
    }
    request = ClaimStatusRequest(
        claim_number="CLM-1",
        payer_id="SYNPAYER",
        billing_name="Synthetic DME",
        billing_npi="1234567893",
        member_id="SYN000111",
        subscriber=SAM,
        total_cents=90000,
        service_from=date(2026, 11, 1),
        service_to=date(2026, 11, 1),
        billing_tax_id="12-3456789",
        patient=ALEX,
    )
    (answer,) = _optum(fake).request_status(account="t", requests=[request])
    assert (answer.claim_number, answer.category, answer.status_code) == ("CLM-1", "F1", "65")
    assert answer.paid_cents == 72000 and answer.payer_claim_number == "PAYER-1001"
    assert answer.at == datetime(2026, 12, 1, tzinfo=UTC)
    body = json.loads(fake.requests[-1].content)
    assert body["encounter"] == {
        "beginningDateOfService": "20261101",
        "endDateOfService": "20261101",
    }
    assert body["dependent"]["firstName"] == "Alex"
    assert status_body(request, control="1")["providers"][0]["taxId"] == "123456789"


def test_reading_acknowledgements_and_remittances_goes_through_responses() -> None:
    house = _optum(FakeOptum())
    assert house.acknowledgements(account="t") == []
    assert house.remittances(account="t", after="") == []


def test_without_credentials_optum_is_not_connected() -> None:
    house = OptumClearinghouse(client_id="", client_secret="")
    assert not house.configured
    with pytest.raises(NotConnected):
        house.submit(account="t", reference="B", claims=[_claim()])
    with pytest.raises(NotConnected):
        house.responses(account="t", after="")


def test_the_token_is_kept_and_the_access_check_only_signs_in() -> None:
    fake = FakeOptum()
    _optum(fake).check_access()
    assert [str(r.url) for r in fake.requests] == [TOKEN]


def test_the_claim_body_maps_details_and_the_control_number_is_stable() -> None:
    assert control_number("BAT-1") == control_number("BAT-1")
    claim = _claim(
        frequency="corrected",
        original_reference="PAYER-778",
        prescriber_npi="1987654320",
        details=_details(
            patient=ALEX,
            relationship="19",
            note="Corrected",
            referring=ClaimPerson("Doctor", "Dana"),
            billing_taxonomy="332B00000X",
        ),
    )
    body = claim_body(claim, claim.details or _details(), control="000000009")
    info = body["claimInformation"]
    assert info["healthCareCodeInformation"] == [
        {"diagnosisTypeCode": "ABK", "diagnosisCode": "G4733"}
    ]
    assert info["claimFrequencyCode"] == "7"
    assert info["claimSupplementalInformation"] == {"claimControlNumber": "PAYER-778"}
    assert info["claimNote"] == {"additionalInformation": "Corrected"}
    assert info["serviceLines"][0]["professionalService"]["procedureModifiers"] == ["RR"]
    assert body["dependent"]["relationshipToSubscriberCode"] == "19"
    assert body["referring"]["lastName"] == "Doctor"
    assert body["billing"]["taxonomyCode"] == "332B00000X"
