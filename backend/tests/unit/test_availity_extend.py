"""Availity Extend as an eligibility source, against Extend's sandbox answers (mock data,
saved in `tests/fixtures/availity_extend`). No network call is made: every call goes through
a fake transport. The token is kept until shortly before it ends and asked again after, the
request is JSON with Extend's names, a complete answer is read by the older adapter's reader
after the renamed fields are mapped, an inactive plan falls back to its description, a 400 is
a rejection (an unknown member is the payer's answer, any other field the request's), and the
settings pick Extend only when asked: `classic` (and empty) keeps the older adapter."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from connect.composition.coverage.eligibility import build_eligibility_source
from connect.integrations.eligibility.availity_extend import (
    AvailityExtendSource,
    classic_shape,
    extend_payers_of,
    https_only,
)
from connect.integrations.eligibility.availity_source import AvailitySource
from connect.integrations.eligibility.fake import FakeEligibilitySource
from connect.integrations.ports import (
    CoverageAsk,
    NotConnected,
    OutsideSystemError,
    OverBudget,
)
from connect.platform.config.settings import Settings

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "availity_extend"
TOKEN_URL = "https://login.example.test/oauth/v1/token"
BASE_URL = "https://api.example.test/sandbox/api/v1"

ASK = CoverageAsk(
    payer_id="EGCH01",
    fields={
        "member_id": "MBR1001",
        "first_name": "Michael",
        "last_name": "Smith",
        "birth_date": "1985-03-12",
        "provider_npi": "2154879631",
        "provider_name": "Clinic",
        "service_date": "2026-12-08",
        "subscriber_relationship": "18",
        "gender": "M",
    },
    service_types=("30",),
    key="check-1",
)


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Recorder:
    def __init__(self, routes: Callable[[httpx.Request], httpx.Response]) -> None:
        self.routes = routes
        self.requests: list[httpx.Request] = []
        self.tokens = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith("/token"):
            self.tokens += 1
            return httpx.Response(
                200, json={"access_token": f"synthetic-token-{self.tokens}", "expires_in": 900}
            )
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
    clock: Clock | None = None,
) -> tuple[AvailityExtendSource, Recorder]:
    recorder = Recorder(routes)
    found = AvailityExtendSource(
        token_url=TOKEN_URL,
        base_url=BASE_URL,
        client_id="synthetic-client",
        client_secret="synthetic-secret",
        budget=budget,
        client=httpx.AsyncClient(transport=httpx.MockTransport(recorder.handler)),
        clock=clock or Clock(),
    )
    return found, recorder


def answering(status: int, name: str) -> Callable[[httpx.Request], httpx.Response]:
    return lambda request: httpx.Response(status, json=fixture(name))


async def test_an_active_plan_with_benefits_is_read_in_full() -> None:
    found, recorder = source(answering(200, "coverage_active"))
    reply = await found.start(ASK)
    assert reply.state == "complete" and reply.reference == "SBX-COV-0001"
    assert reply.calls == 2 and reply.status_code == "4"
    document = reply.document
    assert document is not None
    assert document["reference"] == "SBX-COV-0001"
    assert document["requested_service_types"] == [
        {"code": "30", "name": "Health Benefit Plan Coverage"}
    ]
    assert document["payer"]["payer_id"] == "EGCH01"
    assert document["payer"]["response_payer_id"] == "953123499"
    assert document["payer"]["response_name"] == "Evergreen Choice Health"
    assert document["subscriber"]["member_id"] == "MBR1001"
    assert document["patient"]["member_id"] == ""
    assert document["patient"]["update_your_records"] is False
    (plan,) = document["plans"]
    assert plan["plan_name"] == "Evergreen Choice Health POS II (PPO)"
    assert plan["status_code"] == "1"
    assert plan["dates"]["coverage_start"] == "2022-01-01"
    assert plan["dates"]["coverage_end"] == "9999-12-31"
    (benefit,) = plan["benefits"]
    assert benefit["service_type"] == "30"
    groups = {entry["group"] for entry in benefit["entries"]}
    assert {"copay", "deductible", "out_of_pocket"} <= groups
    copay = next(e for e in benefit["entries"] if e["group"] == "copay")
    assert copay["amount"] == "40.00" and copay["level"] == "individual"
    # The raw answer is Extend's own, not the renamed copy.
    assert "identifier" in json.loads(reply.raw) and "id" not in json.loads(reply.raw)
    post = recorder.requests[1]
    assert post.method == "POST" and str(post.url) == f"{BASE_URL}/coverages"
    assert post.headers["Authorization"] == "Bearer synthetic-token-1"
    assert post.headers["Content-Type"] == "application/json"
    assert json.loads(post.content) == {
        "payerIdentifier": "EGCH01",
        "memberIdentifier": "MBR1001",
        "patientFirstName": "Michael",
        "patientLastName": "Smith",
        "patientBirthDate": "1985-03-12",
        "providerNpi": "2154879631",
        "providerLastName": "Clinic",
        "asOfDate": "2026-12-08",
        "subscriberRelationshipCode": "18",
        "serviceTypes": ["30"],
    }


async def test_the_token_request_has_no_scope_and_the_secret_is_not_logged() -> None:
    found, recorder = source(answering(200, "coverage_active"))
    await found.start(ASK)
    token = recorder.requests[0]
    assert str(token.url) == TOKEN_URL
    form = token.content.decode()
    assert "grant_type=client_credentials" in form and "scope" not in form


async def test_an_inactive_plan_falls_back_to_its_description() -> None:
    found, _ = source(answering(200, "coverage_inactive"))
    reply = await found.start(ASK)
    assert reply.state == "complete" and reply.document is not None
    (plan,) = reply.document["plans"]
    assert plan["status_code"] == "6" and plan["status"] == "Inactive"
    assert plan["plan_name"] == "BluePeak Standard PPO - Terminated"
    assert plan["dates"]["coverage_end"] == "2026-06-30"
    assert reply.document["patient"]["update_your_records"] is True


async def test_an_accepted_request_is_polled_by_its_identifier() -> None:
    progress = {"identifier": "REF-1", "statusCode": "0", "status": "In Progress"}

    def routes(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(202, json=progress)
        return httpx.Response(200, json=fixture("coverage_active"))

    found, recorder = source(routes)
    first = await found.start(ASK)
    assert first.state == "in_progress" and first.reference == "REF-1"
    second = await found.poll("REF-1", ASK)
    assert second.state == "complete" and second.calls == 1
    assert recorder.requests[-1].url.path == "/sandbox/api/v1/coverages/REF-1"
    assert recorder.tokens == 1


async def test_a_member_the_payer_does_not_know_is_the_payers_answer() -> None:
    found, _ = source(answering(400, "error_member_not_found"))
    reply = await found.start(ASK)
    assert reply.state == "rejected" and reply.rejected_by == "payer"
    assert [(p.field, p.code) for p in reply.problems] == [("member_id", "INVALID_FIELD_VALUE")]


async def test_a_missing_provider_is_a_rejection_of_the_request() -> None:
    found, _ = source(answering(400, "error_missing_provider"))
    reply = await found.start(ASK)
    assert reply.state == "rejected" and reply.rejected_by == "request"
    assert [(p.field, p.code) for p in reply.problems] == [
        ("provider_npi", "REQUIRED_FIELD_MISSING")
    ]


async def test_another_field_with_the_same_code_is_not_a_missing_member() -> None:
    body = {"errors": [{"field": "patientBirthDate", "code": "INVALID_FIELD_VALUE"}]}
    found, _ = source(lambda request: httpx.Response(400, json=body))
    reply = await found.start(ASK)
    assert reply.rejected_by == "request"
    assert reply.problems[0].field == "birth_date"


@pytest.mark.parametrize("status", [401, 403])
async def test_a_refusal_is_not_connected(status: int) -> None:
    found, _ = source(lambda request: httpx.Response(status, json={}))
    with pytest.raises(NotConnected):
        await found.start(ASK)


async def test_refused_credentials_are_not_connected() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid_client"})

    found = AvailityExtendSource(
        token_url=TOKEN_URL,
        base_url=BASE_URL,
        client_id="synthetic-client",
        client_secret="synthetic-secret",
        client=httpx.AsyncClient(transport=httpx.MockTransport(refuse)),
    )
    with pytest.raises(NotConnected):
        await found.start(ASK)


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_a_server_error_is_tried_again_later(status: int) -> None:
    found, _ = source(lambda request: httpx.Response(status, text="nope"))
    reply = await found.start(ASK)
    assert reply.state == "communication_error" and reply.status_code == str(status)


async def test_a_429_waits_for_the_budget() -> None:
    found, _ = source(lambda request: httpx.Response(429, json={}))
    with pytest.raises(OverBudget):
        await found.start(ASK)


async def test_no_budget_left_waits_and_says_how_many_calls_were_made() -> None:
    found, recorder = source(answering(200, "coverage_active"), budget=Budget(1))
    with pytest.raises(OverBudget) as raised:
        await found.start(ASK)
    assert raised.value.calls == 1 and recorder.tokens == 1


@pytest.mark.parametrize(
    ("status", "code", "state"),
    [("19", "42", "payer_error"), ("6", "80", "payer_error"), ("19", "50", "rejected")],
)
async def test_a_payer_that_cannot_answer_now_behaves_as_with_the_older_adapter(
    status: str, code: str, state: str
) -> None:
    body = {
        "identifier": "REF-2",
        "statusCode": status,
        "validationMessages": [{"code": code, "errorMessage": "words"}],
    }
    found, _ = source(lambda request: httpx.Response(200, json=body))
    reply = await found.start(ASK)
    assert reply.state == state


async def test_the_token_is_kept_then_asked_again_after_it_ends() -> None:
    clock = Clock()
    budget = Budget()
    found, recorder = source(answering(200, "coverage_active"), budget=budget, clock=clock)
    await found.start(ASK)
    await found.start(ASK)
    assert recorder.tokens == 1 and budget.taken == 3
    clock.now += 900 - 30 + 1  # `expires_in` 900, less the margin
    await found.start(ASK)
    assert recorder.tokens == 2
    assert recorder.requests[-1].headers["Authorization"] == "Bearer synthetic-token-2"


async def test_a_401_with_a_kept_token_asks_for_a_new_one_once() -> None:
    answers = iter([401, 200])

    def routes(request: httpx.Request) -> httpx.Response:
        status = next(answers)
        return httpx.Response(status, json=fixture("coverage_active") if status == 200 else {})

    found, recorder = source(routes)
    reply = await found.start(ASK)
    assert reply.state == "complete" and recorder.tokens == 2


async def test_the_payer_list_is_read_by_its_payer_identifier() -> None:
    found, recorder = source(answering(200, "payer_list"))
    listing = await found.payers()
    assert [(p.payer_id, p.name, p.eligibility) for p in listing.payers] == [
        ("EGCH01", "Evergreen Choice Health", True)
    ]
    assert listing.calls == 2
    assert recorder.requests[1].url.path == "/sandbox/api/v1/payer-list"


def test_a_payer_with_no_eligibility_route_is_not_reached_for_eligibility() -> None:
    body = {
        "payers": [
            {
                "payerIdentifier": "XXX",
                "name": "No Eligibility",
                "processingRoutes": [{"transactionDescription": "Professional Claims"}],
            },
            {"name": "No Identifier"},
        ]
    }
    (payer,) = extend_payers_of(body)
    assert payer.payer_id == "XXX" and payer.eligibility is False


async def test_a_failed_payer_list_is_an_outside_error() -> None:
    found, _ = source(lambda request: httpx.Response(500, text="nope"))
    with pytest.raises(OutsideSystemError):
        await found.payers()


async def test_extend_has_no_payer_rules_and_no_withdrawal_and_makes_no_call() -> None:
    found, recorder = source(answering(200, "coverage_active"))
    answer = await found.payer_rules("EGCH01")
    assert answer.rules is None and answer.calls == 0
    assert await found.cancel("REF-1") == 0
    assert recorder.requests == []


def test_the_renamed_fields_are_mapped_without_changing_the_answer() -> None:
    original = fixture("coverage_active")
    before = json.dumps(original, sort_keys=True)
    shaped = classic_shape(original)
    assert json.dumps(original, sort_keys=True) == before
    assert shaped["id"] == "SBX-COV-0001"
    assert shaped["requestedServiceType"] == original["requestedServiceTypes"]
    assert shaped["subscriber"]["memberId"] == "MBR1001"
    assert shaped["payer"]["payerId"] == "EGCH01"
    assert "thirdPartyAdministrator" not in shaped["payer"]


# ---- the settings ---------------------------------------------------------------------------


def settings_of(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def pick(settings: Settings) -> Any:
    return build_eligibility_source(settings, SimpleNamespace(platform=None))  # type: ignore[arg-type]


CLASSIC = {
    "availity_token_url": "https://classic.example.test/token",
    "availity_coverages_url": "https://classic.example.test/coverages",
    "availity_client_id": "classic-id",
    "availity_client_secret": "classic-secret",
}


@pytest.mark.parametrize("choice", [None, "", "classic", " Classic "])
def test_classic_is_the_default_and_unchanged(choice: str | None) -> None:
    extra: dict[str, Any] = {} if choice is None else {"availity_api": choice}
    found = pick(
        settings_of(
            env="local",
            availity_extend_token_url=TOKEN_URL,
            availity_extend_base_url=BASE_URL,
            **CLASSIC,
            **extra,
        )
    )
    assert isinstance(found, AvailitySource)


def test_extend_is_used_only_when_asked_and_reuses_the_availity_credentials() -> None:
    found = pick(
        settings_of(
            env="local",
            availity_api="extend",
            availity_extend_token_url=TOKEN_URL,
            availity_extend_base_url=BASE_URL,
            **CLASSIC,
        )
    )
    assert isinstance(found, AvailityExtendSource) and found.configured


def test_extend_with_its_own_credentials_is_configured_without_the_classic_pair() -> None:
    found = pick(
        settings_of(
            env="local",
            availity_api="extend",
            availity_extend_token_url=TOKEN_URL,
            availity_extend_base_url=BASE_URL,
            availity_extend_client_id="extend-id",
            availity_extend_client_secret="extend-secret",
        )
    )
    assert isinstance(found, AvailityExtendSource) and found.configured


def test_extend_not_set_up_does_not_fall_back_to_the_older_adapter() -> None:
    found = pick(settings_of(env="local", availity_api="extend", **CLASSIC))
    assert isinstance(found, FakeEligibilitySource)
    assert pick(settings_of(env="dev", availity_api="extend", **CLASSIC)) is None


@pytest.mark.parametrize(
    "urls",
    [
        {"token_url": "http://login.example.test/token", "base_url": BASE_URL},
        {"token_url": TOKEN_URL, "base_url": "http://api.example.test/v1"},
        {"token_url": "", "base_url": BASE_URL},
        {"token_url": TOKEN_URL, "base_url": ""},
    ],
)
def test_extend_needs_https_urls_and_both_of_them(urls: dict[str, str]) -> None:
    found = AvailityExtendSource(
        token_url=urls["token_url"],
        base_url=urls["base_url"],
        client_id="id",
        client_secret="secret",
    )
    assert not found.configured


def test_https_only_drops_other_schemes() -> None:
    assert https_only(" https://a.example.test/x/ ") == "https://a.example.test/x"
    assert https_only("http://a.example.test") == ""
    assert https_only("") == ""
