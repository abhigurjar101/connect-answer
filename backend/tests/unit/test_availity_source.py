"""Availity as an eligibility source, against stand-ins built to the real structure of a
coverages answer: no network call is made, every answer is built here with synthetic members.
The token is kept and counted, every call (sign-in and polling too) takes one from the
budget, the request carries one `serviceType` per type and an ISO date-time, each status
code becomes its neutral state, an answer in progress says when to look again, a complete
answer is read whole into the neutral document with where each part came from (fields not
known are ignored), one request per service type is one check, and the payer list and a
payer's rules are read. The local stand-in shows every path, read by the same parser."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from connect.integrations.eligibility.availity_source import (
    AvailitySource,
    coverage_document,
    payers_of,
    reply_of,
    requirements_of,
)
from connect.integrations.eligibility.fake import SCENARIOS, FakeEligibilitySource, scenario_of
from connect.integrations.ports import CoverageAsk, NotConnected, OverBudget
from connect.modules.coverage.domain.document import document_of
from connect.modules.coverage.domain.verdict import OrderLine, VerdictInput, read_verdict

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
    service_types=("30", "DM"),
    key="check-1",
)

COMPLETE: dict[str, Any] = {
    "id": "-SYN-COV-1",
    "customerId": "000000",
    "controlNumber": "000000009",
    "status": "Complete",
    "statusCode": "4",
    "expirationDate": "2026-11-28T15:00:00.000+00:00",
    "asOfDate": "2026-11-27T00:00:00.000+00:00",
    "requestedServiceType": [{"code": "30", "value": "Health Benefit Plan Coverage"}],
    "somethingNew": {"kept": "in the raw answer only"},
    "patient": {
        "firstName": "SAM",
        "lastName": "SAMPLE",
        "birthDate": "1970-01-01",
        "memberId": "SYN000111",
        "subscriberRelationship": "Spouse",
        "subscriberRelationshipCode": "01",
        "updateYourRecords": True,
    },
    "subscriber": {"firstName": "ALEX", "lastName": "SAMPLE", "memberId": "SYN000111"},
    "payer": {
        "name": "Example Health Plan",
        "payerId": "SYNPAYER",
        "responseName": "Example Health Plan of Somewhere",
        "responsePayerId": "SYNPAYER2",
        "thirdPartyAdministrator": "Example Administrators",
    },
    "supplementalInformation": {"eligibleForCOB": True, "outOfArea": False, "hasThing": True},
    "plans": [
        {
            "status": "Active Coverage",
            "statusCode": "1",
            "groupNumber": "GRP-SYN-1",
            "planName": "Example Health Plan Blue PPO",
            "insuranceType": "Preferred Provider Organization (PPO)",
            "insuranceTypeCode": "PR",
            "coverageStartDate": "2026-01-01T00:00:00.000+00:00",
            "coverageEndDate": "9999-12-31T00:00:00.000+00:00",
            "eligibilityStartDate": "2025-01-01",
            "payerNotes": [{"type": "Disclaimer", "typeCode": "P", "message": "SYNTHETIC."}],
            "contacts": [
                {"type": "Payer", "typeCode": "PR", "contactInformation": [{"phone": "555-0100"}]}
            ],
            "additionalPayers": [
                {
                    "lastUpdateDate": "2026-03-01",
                    "payerNotes": ["MEMBER CONFIRMED NO OTHER COVERAGE"],
                }
            ],
            "benefits": [
                {
                    "name": "Durable Medical Equipment",
                    "type": "DM",
                    "statusCode": "1",
                    "statusDetails": {
                        "inNetwork": [{"status": "Active Coverage", "statusCode": "1"}]
                    },
                    "amounts": {
                        "coInsurance": {
                            "inNetwork": [
                                {"amount": "0", "units": "Percent", "payerNotes": ["DIABETIC"]},
                                {
                                    "amount": ".3",
                                    "units": "Percent",
                                    "authorizationRequired": True,
                                    "payerNotes": ["MOTORIZED WHEELCHAIRS"],
                                    "contacts": [
                                        {
                                            "type": "Vendor",
                                            "typeCode": "VN",
                                            "name": "Example Mobility Review",
                                            "contactInformation": [{"phone": "555-0142"}],
                                        }
                                    ],
                                },
                            ],
                            "outOfNetwork": [
                                {
                                    "amount": ".4",
                                    "units": "Percent",
                                    "payerNotes": ["AFTER DEDUCTIBLE"],
                                }
                            ],
                        },
                        "deductibles": {
                            "notApplicableNetwork": [
                                {"amount": "1500", "levelCode": "IND", "level": "Individual"}
                            ],
                            "noNetwork": [
                                {
                                    "amount": "400",
                                    "amountTimePeriod": "Remaining",
                                    "amountTimePeriodCode": "29",
                                    "levelCode": "IND",
                                }
                            ],
                        },
                    },
                    "limitations": {
                        "inNetwork": [
                            {
                                "quantity": "1",
                                "quantityQualifier": "Maximum",
                                "payerNotes": ["PER 5 YEARS"],
                            }
                        ]
                    },
                }
            ],
        }
    ],
}


class Recorder:
    def __init__(self, routes: Callable[[httpx.Request], httpx.Response]) -> None:
        self.routes = routes
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "synthetic-token", "expires_in": 300})
        return self.routes(request)


class Budget:
    def __init__(self, calls: int = 1000) -> None:
        self.left = calls
        self.taken = 0

    async def take(self, source: str) -> bool:
        if self.left <= 0:
            return False
        self.left -= 1
        self.taken += 1
        return True


def source(
    routes: Callable[[httpx.Request], httpx.Response],
    *,
    budget: Budget | None = None,
    mock: str = "",
    split: bool = False,
) -> tuple[AvailitySource, Recorder]:
    recorder = Recorder(routes)
    client = httpx.AsyncClient(transport=httpx.MockTransport(recorder.handler))
    found = AvailitySource(
        token_url="https://availity.test/availity/v1/token",
        coverages_url="https://availity.test/availity/v1/coverages",
        client_id="synthetic-client",
        client_secret="synthetic-secret",
        mock_scenario=mock,
        one_per_service_type=split,
        budget=budget,
        client=client,
    )
    return found, recorder


async def test_every_call_takes_from_the_budget_and_the_token_is_kept() -> None:
    budget = Budget()
    progress = {
        "id": "-SYN-COV-1",
        "statusCode": "0",
        "etaDate": "2026-11-27T15:00:30.000+00:00",
        "expirationDate": "2026-11-28T15:00:00.000+00:00",
    }
    answers = iter([progress, COMPLETE])
    found, recorder = source(
        lambda request: httpx.Response(
            202 if request.method == "POST" else 200, json=next(answers)
        ),
        budget=budget,
        mock="Coverages-InProgress-i",
    )
    first = await found.start(ASK)
    assert first.state == "in_progress" and first.reference == "-SYN-COV-1" and first.calls == 2
    assert first.eta == datetime(2026, 11, 27, 15, 0, 30, tzinfo=UTC)
    assert first.expires == datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
    second = await found.poll("-SYN-COV-1", ASK)
    assert second.state == "complete" and second.calls == 1 and second.document
    assert budget.taken == 3
    post = recorder.requests[1]
    assert post.headers["X-Api-Mock-Scenario-ID"] == "Coverages-InProgress-i"
    form = post.content.decode()
    assert "serviceType=30" in form and "serviceType=DM" in form
    assert "asOfDate=2026-11-27T00%3A00%3A00.000Z" in form and "payerId=SYNPAYER" in form
    assert "providerTaxId" not in form
    assert recorder.requests[2].url.path == "/availity/v1/coverages/-SYN-COV-1"


async def test_the_tax_id_and_submitter_id_are_sent_when_given() -> None:
    found, recorder = source(lambda _r: httpx.Response(200, json=COMPLETE))
    fields = {**ASK.fields, "provider_tax_id": "00-0000001", "submitter_id": "SUB-1"}
    await found.start(CoverageAsk(ASK.payer_id, fields, ASK.service_types))
    form = recorder.requests[1].content.decode()
    assert "providerTaxId=00-0000001" in form and "submitterId=SUB-1" in form


async def test_one_request_per_service_type_is_one_check() -> None:
    budget = Budget()

    def routes(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        code = "DM" if "serviceType=DM" in body else "30"
        plan = dict(COMPLETE["plans"][0])
        plan["benefits"] = [{"name": code, "type": code, "statusCode": "1"}]
        return httpx.Response(200, json={**COMPLETE, "id": f"ID-{code}", "plans": [plan]})

    found, recorder = source(routes, budget=budget, split=True)
    reply = await found.start(ASK)
    assert reply.state == "complete" and reply.reference == "ID-30|ID-DM"
    assert reply.calls == 3 and budget.taken == 3  # the token and one request per type
    assert len([r for r in recorder.requests if r.method == "POST"]) == 3
    document = document_of(reply.document)
    assert document is not None
    assert [b.service_type for b in document.plans[0].benefits] == ["30", "DM"]


async def test_no_budget_left_waits_and_says_how_many_calls_were_made() -> None:
    budget = Budget(calls=1)
    found, _recorder = source(lambda _r: httpx.Response(200, json=COMPLETE), budget=budget)
    with pytest.raises(OverBudget) as raised:
        await found.start(ASK)
    assert raised.value.calls == 1


async def test_a_429_is_never_retried_here() -> None:
    found, recorder = source(lambda _r: httpx.Response(429))
    with pytest.raises(OverBudget):
        await found.start(ASK)
    assert len(recorder.requests) == 2


async def test_refused_credentials_are_not_connected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    found = AvailitySource(
        token_url="https://availity.test/availity/v1/token",
        coverages_url="https://availity.test/availity/v1/coverages",
        client_id="x",
        client_secret="y",
        client=client,
    )
    with pytest.raises(NotConnected):
        await found.start(ASK)
    empty = AvailitySource(token_url="", coverages_url="", client_id="", client_secret="")
    assert not empty.configured
    with pytest.raises(NotConnected):
        await empty.start(ASK)


@pytest.mark.parametrize(
    ("code", "state"),
    [
        ("0", "in_progress"),
        ("R1", "in_progress"),
        ("3", "payer_error"),
        ("4", "complete"),
        ("6", "rejected"),
        ("7", "communication_error"),
        ("13", "communication_error"),
        ("14", "communication_error"),
        ("15", "maintenance"),
        ("18", "payer_error"),
        ("19", "rejected"),
        ("99", "payer_error"),
    ],
)
def test_each_status_code_becomes_its_state(code: str, state: str) -> None:
    body: dict[str, Any] = {"id": "SYN-COV-2", "statusCode": code, "plans": []}
    if code == "19":
        body["validationMessages"] = [
            {"field": "patientBirthDate", "code": "58", "errorMessage": "Sam Sample 1970"}
        ]
    found = reply_of(body, 1)
    assert found.state == state
    if code == "19":
        assert found.rejected_by == "request"
        assert [(p.field, p.code) for p in found.problems] == [("birth_date", "58")]
        # The provider's words, which repeat what was sent, are never kept as a problem.
        assert "Sam" not in json.dumps([p.field + p.code for p in found.problems])
    if code == "6":
        assert found.rejected_by == "payer"


@pytest.mark.parametrize("status", ["6", "19"])
@pytest.mark.parametrize("code", ["42", "80"])
def test_a_payer_that_cannot_answer_now_is_tried_again_later(status: str, code: str) -> None:
    body = {
        "id": "SYN-COV-3",
        "statusCode": status,
        "validationMessages": [{"code": code, "errorMessage": "Try later"}],
    }
    assert reply_of(body, 1).state == "payer_error"


def test_a_member_code_beside_a_payer_down_code_is_still_a_rejection() -> None:
    body = {
        "id": "SYN-COV-4",
        "statusCode": "6",
        "validationMessages": [{"code": "42"}, {"code": "75"}],
    }
    assert reply_of(body, 1).state == "rejected"


async def test_a_bad_request_names_its_fields() -> None:
    errors = {"errors": [{"field": "memberId", "code": "INVALID", "errorMessage": "SYN000111 bad"}]}
    found, _recorder = source(lambda _r: httpx.Response(400, json=errors))
    reply = await found.start(ASK)
    assert reply.state == "rejected" and reply.rejected_by == "request"
    assert [(p.field, p.code) for p in reply.problems] == [("member_id", "INVALID")]


def test_the_whole_answer_is_read_with_where_each_part_came_from() -> None:
    document = document_of(coverage_document(COMPLETE))
    assert document is not None
    assert document.reference == "-SYN-COV-1" and document.as_of == "2026-11-27"
    assert document.expires.startswith("2026-11-28T15:00")
    payer = document.payer
    assert (payer.payer_id, payer.response_payer_id) == ("SYNPAYER", "SYNPAYER2")
    assert payer.third_party_administrator == "Example Administrators"
    assert document.patient.relationship_code == "01" and document.patient.update_your_records
    assert document.subscriber.first_name == "ALEX"
    assert document.supplemental.eligible_for_cob is True
    assert ("hasThing", True) in document.supplemental.flags
    (plan,) = document.plans
    assert plan.dates.coverage_end == "9999-12-31" and plan.dates.eligibility_start == "2025-01-01"
    assert plan.notes[0].text == "SYNTHETIC." and plan.notes[0].where == "plans[0].payerNotes[0]"
    assert plan.payer_contacts[0].phone == "555-0100"
    (other,) = plan.additional_payers
    assert other.name == "" and other.notes == ("MEMBER CONFIRMED NO OTHER COVERAGE",)
    (benefit,) = plan.benefits
    assert benefit.service_type == "DM"
    coinsurance = benefit.of("coinsurance", "in")
    assert [e.amount for e in coinsurance] == ["0", ".3"]
    chair = coinsurance[1]
    assert chair.where == "plans[0].benefits[0].amounts.coInsurance.inNetwork[1]"
    assert chair.authorization_required is True and chair.notes == ("MOTORIZED WHEELCHAIRS",)
    assert chair.vendors[0].name == "Example Mobility Review"
    assert chair.vendors[0].phone == "555-0142"
    assert benefit.of("coinsurance", "out")[0].notes == ("AFTER DEDUCTIBLE",)
    deductibles = benefit.of("deductible")
    assert {(e.network, e.level, e.amount) for e in deductibles} == {
        ("not_applicable", "individual", "1500"),
        ("none", "individual", "400"),
    }
    (limit,) = benefit.of("limitation")
    assert limit.where == "plans[0].benefits[0].limitations.inNetwork[0]"
    assert limit.quantity == "1" and limit.notes == ("PER 5 YEARS",)
    # A field the adapter does not know is ignored here and stays in the raw answer.
    reply = reply_of(COMPLETE, 1)
    assert "somethingNew" in reply.raw and "somethingNew" not in json.dumps(reply.document)


def test_the_business_answers_from_the_real_shape() -> None:
    document = document_of(coverage_document(COMPLETE))
    assert document is not None
    found = read_verdict(
        VerdictInput(
            document=document,
            service_date=date(2026, 11, 27),
            service_types=("30", "DM"),
            sent=dict(ASK.fields),
            asked_payer_id="SYNPAYER",
            asked_payer_name="Example Health Plan",
            lines=(OrderLine("chair", "K0823", "purchase", allowed_cents=500000),),
        )
    )
    assert found.certainty("covered") == "yes"
    # Answered by another payer, and coordination flagged: a person confirms.
    assert found.certainty("payer") == "unknown"
    assert found.payer_order[0].payer_id == "SYNPAYER2"
    # The payer says its records differ.
    assert found.certainty("identity") == "no"
    (line,) = found.lines
    assert line.authorization == "yes" and line.vendor is not None
    assert line.vendor.phone == "555-0142"


def test_unknown_stays_unknown() -> None:
    document = document_of(coverage_document({"id": "SYN-COV-3", "statusCode": "4", "plans": []}))
    assert document is not None and document.plans == ()
    found = read_verdict(
        VerdictInput(document, date(2026, 11, 27), ("DM",), dict(ASK.fields), "SYNPAYER", "")
    )
    assert found.certainty("covered") == "unknown" and found.certainty("items") == "unknown"


def test_the_payer_list_and_a_payers_rules_are_read() -> None:
    listing = {
        "totalCount": 2,
        "payers": [
            {
                "payerId": "SYNPAYER",
                "payerName": "Synthetic Payer",
                "processingRoutes": [
                    {"transactionDescription": "Eligibility and Benefits Inquiry"}
                ],
            },
            {
                "payerId": "SYNCLM",
                "payerName": "Claims Only",
                "processingRoutes": [{"transactionDescription": "Claims"}],
            },
        ],
    }
    payers = payers_of(listing)
    assert [(p.payer_id, p.eligibility) for p in payers] == [("SYNPAYER", True), ("SYNCLM", False)]
    configuration = {
        "configurations": [
            {
                "type": "270",
                "payerId": "SYNPAYER",
                "elements": {
                    "payerId": {"required": True},
                    "memberId": {"required": True, "label": "Member ID", "maxLength": 20},
                    "patientBirthDate": {"required": True, "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
                    "serviceType": {"values": [{"code": "12"}, {"code": "30"}]},
                    "providerTaxId": {"required": True},
                    "planCode": {"required": True},
                },
                "requiredFieldCombinations": {
                    "patientSearchOption": [
                        ["memberId", "patientBirthDate"],
                        ["patientLastName", "patientFirstName", "patientBirthDate"],
                    ]
                },
            }
        ]
    }
    rules = requirements_of(configuration, "SYNPAYER")
    assert rules is not None
    by = {f.name: f for f in rules.fields}
    assert by["member_id"].required and by["member_id"].max_length == 20
    assert by["birth_date"].pattern
    assert by["provider_tax_id"].known and by["provider_tax_id"].required
    assert not by["planCode"].known
    assert rules.service_types == ("12", "30")
    assert rules.alternatives[0] == ("member_id", "birth_date")
    assert requirements_of({"configurations": []}, "SYNPAYER") is None


def test_a_real_270_configuration_is_read_into_the_payers_rules() -> None:
    """A trimmed copy of a live answer (28 November 2026, payer BCBSF)."""
    path = Path(__file__).parent / "availity_shapes" / "configuration-270.json"
    rules = requirements_of(json.loads(path.read_text(encoding="utf-8")), "BCBSF")
    assert rules is not None
    by = {f.name: f for f in rules.fields}
    assert by["submitter_id"].required and by["submitter_id"].known
    assert by["service_date"].required
    assert by["provider_npi"].pattern == "^[1-4][0-9]{9}$"
    assert not by["provider_tax_id"].required
    assert rules.service_types and "30" in rules.service_types
    assert rules.alternatives


async def test_the_payer_list_and_rules_are_fetched_and_counted() -> None:
    def routes(request: httpx.Request) -> httpx.Response:
        if "availity-payer-list" in request.url.path:
            return httpx.Response(
                200, json={"totalCount": 1, "payers": [{"payerId": "SYNP", "payerName": "Syn"}]}
            )
        assert request.url.params["type"] == "270"
        return httpx.Response(200, json={"configurations": [{"elements": {}}]})

    budget = Budget()
    found, _recorder = source(routes, budget=budget)
    listing = await found.payers()
    assert [p.payer_id for p in listing.payers] == ["SYNP"] and listing.calls == 2
    rules = await found.payer_rules("SYNP")
    assert rules.rules is not None and rules.calls == 1 and budget.taken == 3


async def test_the_local_stand_in_shows_every_path_in_the_real_shape() -> None:
    assert scenario_of("SYN-INACTIVE-1") == "inactive"
    assert scenario_of("SYN-ACTIVE-2") == "nosplit" and scenario_of("SYN-AUTH-2") == "network"
    assert scenario_of("ANY-OTHER") == scenario_of("ANY-OTHER")
    fake = FakeEligibilitySource(clock=lambda: datetime(2026, 11, 27, 15, 0, tzinfo=UTC))

    def ask(member: str, payer: str = "FAKE01") -> CoverageAsk:
        fields = {**ASK.fields, "member_id": member}
        return CoverageAsk(payer, fields, ("30", "DM", "12", "18"), key=member)

    states = {name: (await fake.start(ask(f"SYN-{name.upper()}-1"))).state for name in SCENARIOS}
    assert states == {
        "nosplit": "complete",
        "network": "complete",
        "supplement": "complete",
        "spouse": "complete",
        "nocob": "complete",
        "other": "complete",
        "replacing": "complete",
        "progress": "in_progress",
        "payererror": "payer_error",
        "inactive": "complete",
        "missing": "rejected",
    }
    slow = await fake.start(ask("SYN-PROGRESS-1"))
    assert slow.eta == datetime(2026, 11, 27, 15, 0, 3, tzinfo=UTC)
    polled = await fake.poll("FAKE-1", ask("SYN-PROGRESS-1"))
    assert polled.state == "complete" and polled.simulated

    async def verdict(name: str) -> Any:
        reply = await fake.start(ask(f"SYN-{name.upper()}-1"))
        document = document_of(reply.document)
        assert document is not None
        return read_verdict(
            VerdictInput(
                document,
                date(2026, 11, 27),
                ("30", "DM", "12", "18"),
                dict(ask(f"SYN-{name.upper()}-1").fields),
                "FAKE01",
                "Example Health Plan",
                lines=(
                    OrderLine("chair", "K0823", "purchase", allowed_cents=500000),
                    OrderLine("strips", "A4253", "purchase", allowed_cents=4000),
                ),
            )
        )

    plain = await verdict("nosplit")
    assert {q.code: q.certainty for q in plain.questions if q.code != "patient_owes"} == {
        "covered": "yes",
        "payer": "yes",
        "items": "yes",
        "before_delivery": "no",
        "in_network": "yes",
        "line_choice": "yes",
        "identity": "yes",
    }
    network = await verdict("network")
    chair = network.lines[0]
    assert chair.vendor is not None and chair.vendor.phone == "555-0142"
    assert network.certainty("in_network") == "unknown"
    assert (await verdict("supplement")).certainty("payer") == "no"
    assert (await verdict("nocob")).certainty("payer") == "yes"
    assert (await verdict("other")).certainty("payer") == "unknown"
    assert (await verdict("replacing")).payer_order[0].kind == "replacing"
    assert (await verdict("inactive")).certainty("covered") == "no"
    spouse = await verdict("spouse")
    assert spouse.certainty("identity") == "yes" and spouse.suggestions
    rules = await fake.payer_rules("FAKE03")
    assert rules.rules is not None and any(f.name == "group_number" for f in rules.rules.fields)
    listing = await fake.payers()
    assert any(p.eligibility is False for p in listing.payers)
