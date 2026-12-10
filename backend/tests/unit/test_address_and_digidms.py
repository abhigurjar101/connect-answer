"""USPS address checks and Digidms eligibility against stand-ins built to each vendor's
published shapes: no network call is made, every answer is built here with invented
addresses and members. A USPS answer that needs an apartment is ambiguous, says whether mail
is delivered there and notes a vacant or business address; ZIP+4 is sent when given; the
local stand-in marks its answers simulated and says ambiguous for a bare "apt"; the address
check refuses what cannot be checked and turns a postal service that cannot answer into
"try again". Digidms's request carries the neutral fields and its answer becomes the
neutral coverage document that coverage reads. (The rest of the USPS address check is in
`test_carrier_adapters.py`; the shared checks in `test_order_shipping_parity.py`.)"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import httpx
import pytest

from connect.integrations.address.fake import FakeAddressCheck
from connect.integrations.address.usps import UspsAddressCheck
from connect.integrations.eligibility.digidms import DigidmsSource, request_of
from connect.integrations.ports import (
    AddressCheckResult,
    CityState,
    CoverageAsk,
    NoAnswer,
    NotConnected,
    PostalAddress,
)
from connect.modules.coverage.domain.document import document_of
from connect.modules.coverage.domain.verdict import OrderLine, VerdictInput, read_verdict
from connect.modules.orders.application.addresses import AddressChecks
from connect.platform.common.errors import ServiceUnavailableError, ValidationError

ASKED = PostalAddress(line1="12 example street", city="Sampleton", state="ZZ", postal_code="00001")


def _usps(answer: httpx.Response, calls: list[httpx.Request]) -> UspsAddressCheck:
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/oauth2/v3/token":
            return httpx.Response(200, json={"access_token": "t-1", "expires_in": 28800})
        return answer

    return UspsAddressCheck(
        client_id="id", client_secret="secret", transport=httpx.MockTransport(handle)
    )


def test_usps_says_ambiguous_deliverable_and_vacant_and_sends_zip_plus4() -> None:
    calls: list[httpx.Request] = []
    body = {
        "address": {
            "streetAddress": "12 EXAMPLE ST",
            "city": "SAMPLETON",
            "state": "ZZ",
            "ZIPCode": "00001",
        },
        "additionalInfo": {"DPVConfirmation": "D", "vacant": "Y", "business": "Y"},
        "matches": [{"code": "32", "text": "Default address"}],
    }
    usps = _usps(httpx.Response(200, json=body), calls)
    found = usps.check(
        PostalAddress("12 example street", "Sampleton", "ZZ", "00001-2345", line2="")
    )
    assert found.verdict == "ambiguous" and found.deliverable is False
    assert any("apartment or suite" in note for note in found.notes)
    assert any("vacant" in note for note in found.notes)
    assert any("business" in note for note in found.notes)
    lookup = next(c for c in calls if c.url.path == "/addresses/v3/address")
    assert lookup.url.params["ZIPCode"] == "00001"
    assert lookup.url.params["ZIPPlus4"] == "2345"
    confirmed = {
        "address": {
            "streetAddress": "12 EXAMPLE ST",
            "city": "SAMPLETON",
            "state": "ZZ",
            "ZIPCode": "00001",
            "ZIPPlus4": "2345",
        },
        "additionalInfo": {"DPVConfirmation": "Y"},
        "matches": [{"code": "31", "text": "Single Response - exact match"}],
    }
    same = _usps(httpx.Response(200, json=confirmed), []).check(
        PostalAddress("12 EXAMPLE ST", "SAMPLETON", "ZZ", "00001-2345")
    )
    assert same.verdict == "confirmed" and same.deliverable is True and not same.simulated


def test_the_local_stand_in_is_simulated_and_asks_for_the_apartment() -> None:
    fake = FakeAddressCheck()
    found = fake.check(ASKED)
    assert found.verdict == "corrected" and found.simulated and found.deliverable is True
    assert found.suggestion is not None and found.suggestion.line1 == "12 EXAMPLE ST"
    assert fake.check(PostalAddress("Example Street", "", "", "00001")).simulated
    bare = fake.check(PostalAddress("12 Example St Apt", "Chicago", "IL", "60601"))
    assert bare.verdict == "ambiguous" and bare.deliverable is None
    assert "the apartment or suite number is missing" in bare.notes


class _Silent:
    def city_state(self, *, postal_code: str) -> CityState | None:
        raise NoAnswer("no answer")

    def check(self, address: PostalAddress) -> AddressCheckResult:
        raise NoAnswer("no answer")


class _Refused(_Silent):
    def check(self, address: PostalAddress) -> AddressCheckResult:
        raise NotConnected("refused")


async def test_the_address_check_refuses_what_cannot_be_checked() -> None:
    checks = AddressChecks(FakeAddressCheck())
    nine = await checks.check(PostalAddress("12 Example St", "", "il", "606011234"))
    assert nine.suggestion is not None and nine.suggestion.state == "IL"
    for bad in (
        PostalAddress("", "", "", "00001"),
        PostalAddress("12 Example St", "", "", "1234"),
        PostalAddress("12 Example St", "", "Zed", "00001"),
        PostalAddress("12 Example St", "", "", ""),
    ):
        with pytest.raises(ValidationError):
            await checks.check(bad)
    with pytest.raises(ServiceUnavailableError, match="not answering"):
        await AddressChecks(_Silent()).check(ASKED)
    with pytest.raises(ServiceUnavailableError, match="not answering"):
        await AddressChecks(_Silent()).city_state("00001")
    with pytest.raises(ServiceUnavailableError, match="not set up"):
        await AddressChecks(_Refused()).check(ASKED)


# ---- Digidms ------------------------------------------------------------------------------

ASK = CoverageAsk(
    payer_id="SYNPAYER",
    fields={
        "member_id": "SYN000111",
        "first_name": "Sam",
        "last_name": "Sample",
        "birth_date": "1970-01-01",
        "provider_npi": "1234567893",
        "service_date": "2026-11-27",
    },
    service_types=("12",),
    key="check-1",
)

RESULT: dict[str, Any] = {
    "ExternalRequestId": "check-1",
    "InternalRequestId": 9001,
    "Status": "Completed",
    "Errors": [],
    "Data": {
        "Subscriber": {
            "MemberID": "SYN000111",
            "PayerName": "Example Health Plan",
            "PayerID": "SYNPAYER",
            "GroupID": "GRP-SYN-1",
            "SubscriberDemographic": {
                "FirstName": "SAM",
                "LastName": "SAMPLE",
                "Birthdate": "1970-01-01T00:00:00",
            },
        },
        "PlanEffectiveDate": "2026-01-01T00:00:00",
        "ActiveCoverage": "Y",
        "InsuTypeDescription": "Commercial",
        "Eligibilities": [
            {"BenefitInfo": "1", "ServiceTypeCode": "12", "ServiceType": "DME Purchase"},
            {
                "BenefitInfo": "A",
                "ServiceTypeCode": "12",
                "Percentage": ".2",
                "InPlanNetwork": "Y",
                "AuthorizationRequired": "N",
                "Message": ["ALL DME"],
            },
            {
                "BenefitInfo": "C",
                "ServiceTypeCode": "12",
                "Amount": "250",
                "CoverageLevel": "IND",
                "TimePeriodCode": "29",
                "InPlanNetwork": "Y",
            },
        ],
        "SomethingNew": {"kept": "in the raw answer only"},
    },
}


def _digidms(answer: Any, calls: list[httpx.Request]) -> DigidmsSource:
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/token":
            return httpx.Response(200, json={"access_token": "d-1", "expires_in": 3600})
        return answer

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return DigidmsSource(
        token_url="https://digidms.example.test/token",
        check_url="https://digidms.example.test/eligibility",
        username="user",
        password="pass",
        client=client,
    )


def test_a_digidms_request_carries_the_neutral_fields() -> None:
    body = request_of(ASK)
    assert body["ExternalRequestId"] == "check-1"
    assert body["Subscriber"] == {"MemberID": "SYN000111", "PayerID": "SYNPAYER"}
    assert body["Patient"]["Demographics"]["Birthdate"] == "1970-01-01"
    assert body["Options"] == {"EligibilityDate": "2026-11-27", "ServiceTypeCode": ["12"]}
    assert body["Provider"]["NPI"] == "1234567893"


async def test_a_digidms_answer_becomes_the_neutral_document() -> None:
    calls: list[httpx.Request] = []
    source = _digidms(httpx.Response(200, json=[RESULT]), calls)
    reply = await source.start(ASK)
    assert (reply.state, reply.reference, reply.calls) == ("complete", "9001", 2)
    assert calls[1].headers["Authorization"] == "Bearer d-1"
    assert json.loads(calls[1].content)[0]["ExternalRequestId"] == "check-1"
    assert reply.document is not None and "SomethingNew" in reply.raw
    document = document_of(reply.document)
    assert document is not None
    verdict = read_verdict(
        VerdictInput(
            document=document,
            service_date=date(2026, 11, 27),
            service_types=("12",),
            sent={
                "member_id": "SYN000111",
                "first_name": "Sam",
                "last_name": "Sample",
                "birth_date": "1970-01-01",
            },
            asked_payer_id="SYNPAYER",
            asked_payer_name="Example Health Plan",
            lines=(OrderLine("chair", "E0601", "purchase", allowed_cents=10000),),
        )
    )
    assert verdict.lines[0].terms[0].coinsurance_percent == 20
    assert (await source.payers()).payers == ()
    assert await source.cancel("9001") == 0


async def test_digidms_rejections_and_set_up() -> None:
    unknown = {**RESULT, "Data": {}, "Errors": [{"Section": "Subscriber", "Code": "72"}]}
    reply = await _digidms(httpx.Response(200, json=[unknown]), []).start(ASK)
    assert (reply.state, reply.rejected_by) == ("rejected", "payer")
    assert reply.problems[0].code == "72"
    down = {**RESULT, "Errors": [{"Code": "42"}]}
    assert (await _digidms(httpx.Response(200, json=[down]), []).start(ASK)).state == (
        "payer_error"
    )
    broken = await _digidms(httpx.Response(503, json={}), []).start(ASK)
    assert broken.state == "communication_error"
    not_set = DigidmsSource(token_url="", check_url="", username="", password="")
    assert not not_set.configured
    with pytest.raises(NotConnected):
        await not_set.start(ASK)
