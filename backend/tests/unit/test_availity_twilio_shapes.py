"""Availity's coverage answers and Twilio's account checks against recorded-shape stand-ins
(from the providers' public documentation), and the opt-out and opt-in words. Synthetic
members and numbers only; no network call."""

from __future__ import annotations

import base64
import json
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from connect.composition.messaging.wiring import build_provider, keywords_of
from connect.integrations.eligibility.availity import (
    AvailityEligibility,
    PayerNotSupported,
    PayerRejected,
)
from connect.integrations.messaging.twilio import TwilioMessaging
from connect.integrations.ports import EligibilityRequest, NoAnswer, NotConnected
from connect.modules.messaging.domain.messages import Keywords, keyword
from connect.platform.config.settings import Settings

SHAPES = Path(__file__).parent / "availity_shapes"
TOKEN_URL = "https://availity.test/availity/v1/token"
COVERAGES_URL = "https://availity.test/availity/v1/coverages"
REQUEST = EligibilityRequest("SHP01", "SYN000111", "Sam", "Sample", "1970-01-01", ("E0601",))
COMPLETE = {
    "id": "SYN-COV-1",
    "status": "Complete",
    "statusCode": "4",
    "plans": [{"statusCode": "1", "planName": "Synthetic PPO", "benefits": []}],
}


class Recorder:
    def __init__(self, answers: list[httpx.Response], *, expires_in: int = 300) -> None:
        self.answers = answers
        self.requests: list[httpx.Request] = []
        self.tokens = 0
        self.expires_in = expires_in

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if str(request.url) == TOKEN_URL:
            self.tokens += 1
            return httpx.Response(
                200,
                json={
                    "token_type": "bearer",
                    "access_token": f"token-{self.tokens}",
                    "expires_in": self.expires_in,
                    "scope": "hipaa",
                },
            )
        return self.answers.pop(0)


def _availity(
    recorder: Recorder, *, now: list[float] | None = None, **more: Any
) -> AvailityEligibility:
    clock = now if now is not None else [0.0]
    return AvailityEligibility(
        token_url=TOKEN_URL,
        coverages_url=COVERAGES_URL,
        client_id="sample-client",
        client_secret="sample-secret",
        client=httpx.Client(transport=httpx.MockTransport(recorder)),
        wait=lambda _seconds: None,
        clock=lambda: clock[0],
        today=lambda: date(2026, 11, 27),
        **more,
    )


def test_a_created_coverage_201_is_read() -> None:
    recorder = Recorder([httpx.Response(201, json=COMPLETE)])
    assert _availity(recorder).check(REQUEST).active


def test_the_five_minute_token_is_reused_then_replaced_before_it_runs_out() -> None:
    now = [0.0]
    recorder = Recorder([httpx.Response(200, json=COMPLETE) for _ in range(3)])
    checker = _availity(recorder, now=now)
    checker.check(REQUEST)
    now[0] = 200.0
    checker.check(REQUEST)
    assert recorder.tokens == 1
    now[0] = 280.0
    checker.check(REQUEST)
    assert recorder.tokens == 2


def test_a_communication_error_is_retried_later_never_member_not_found() -> None:
    failed = {"id": "SYN-COV-2", "status": "Communication Error", "statusCode": "14"}
    with pytest.raises(PayerNotSupported, match="status 14"):
        _availity(Recorder([httpx.Response(200, json=failed)])).check(REQUEST)


def test_a_rate_limited_call_is_tried_again_a_bounded_number_of_times() -> None:
    recorder = Recorder([httpx.Response(429), httpx.Response(200, json=COMPLETE)])
    assert _availity(recorder).check(REQUEST).found
    with pytest.raises(NoAnswer, match="limit"):
        _availity(Recorder([httpx.Response(429) for _ in range(3)])).check(REQUEST)


def test_a_refusal_names_availitys_codes_but_not_its_words() -> None:
    refused = {
        "userMessage": "Sam Sample is not valid",
        "errors": [{"code": 17, "errorMessage": "Sam Sample", "field": "serviceType"}],
    }
    with pytest.raises(Exception) as caught:
        _availity(Recorder([httpx.Response(400, json=refused)])).check(REQUEST)
    assert "codes 17" in str(caught.value)
    assert "Sam" not in str(caught.value)


def test_a_demo_scenario_is_asked_for_by_its_header() -> None:
    recorder = Recorder([httpx.Response(200, json=COMPLETE)])
    _availity(recorder, mock_scenario="Coverages-Complete-i").check(REQUEST)
    assert recorder.requests[-1].headers["X-Api-Mock-Scenario-ID"] == "Coverages-Complete-i"


def _real(name: str) -> dict[str, Any]:
    """A trimmed copy of a real answer from a live plan (28 November 2026). Invented
    patient."""
    return json.loads((SHAPES / name).read_text(encoding="utf-8"))


def test_the_service_type_goes_as_serviceType_not_with_brackets() -> None:
    recorder = Recorder([httpx.Response(200, json=COMPLETE)])
    _availity(recorder, service_types=("30",)).check(REQUEST)
    form = parse_qs(recorder.requests[-1].content.decode())
    assert form["serviceType"] == ["30"]
    assert "serviceType[]" not in form


def test_a_request_error_from_the_payer_is_not_member_not_found() -> None:
    # Live: a 202 in progress, then status 19 with AAA code 50 (provider ineligible).
    accepted = _real("coverage-202-in-progress.json")
    rejected = _real("coverage-19-request-error.json")
    recorder = Recorder(
        [
            httpx.Response(202, json=accepted, headers={"Location": "x"}),
            httpx.Response(200, json=rejected),
        ]
    )
    with pytest.raises(PayerRejected) as raised:
        _availity(recorder).check(REQUEST)
    assert raised.value.codes == ("50",)
    assert "status 19, codes 50" in str(raised.value)
    assert "Provider Ineligible" not in str(raised.value)
    assert not isinstance(raised.value, (NoAnswer, NotConnected))


@pytest.mark.parametrize("code", ["75", "72", "73", "67"])
def test_a_rejection_with_a_member_code_is_member_not_found(code: str) -> None:
    rejected = _real("coverage-19-request-error.json")
    rejected["validationMessages"][0]["code"] = code
    answer = _availity(Recorder([httpx.Response(200, json=rejected)])).check(REQUEST)
    assert (answer.found, answer.reference) == (False, "9000000000000000001")


def test_a_payer_that_cannot_answer_now_is_tried_again_not_rejected() -> None:
    rejected = _real("coverage-19-request-error.json")
    rejected["validationMessages"][0]["code"] = "42"
    with pytest.raises(PayerNotSupported):
        _availity(Recorder([httpx.Response(200, json=rejected)])).check(REQUEST)


def test_still_in_progress_after_the_looks_is_no_answer() -> None:
    accepted = _real("coverage-202-in-progress.json")
    recorder = Recorder([httpx.Response(202, json=accepted) for _ in range(3)])
    with pytest.raises(NoAnswer):
        _availity(recorder).check(REQUEST)


def test_the_access_check_gets_a_token_and_nothing_else() -> None:
    recorder = Recorder([])
    _availity(recorder).check_access()
    assert [str(request.url) for request in recorder.requests] == [TOKEN_URL]


# ---- Twilio -------------------------------------------------------------------------


class TwilioRecorder:
    def __init__(self, status: int = 200, body: dict[str, Any] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.status = status
        self.body = body or {"sid": "ACsample", "status": "active", "type": "Full"}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, json=self.body)


def _twilio(recorder: TwilioRecorder, **more: Any) -> TwilioMessaging:
    values: dict[str, Any] = {
        "account_sid": "ACsample",
        "auth_token": "",
        "from_number": "+15550100100",
        **more,
    }
    return TwilioMessaging(client=httpx.Client(transport=httpx.MockTransport(recorder)), **values)


def test_an_api_key_signs_in_in_place_of_the_auth_token() -> None:
    recorder = TwilioRecorder(201, {"sid": "SMsample", "status": "queued"})
    twilio = _twilio(recorder, api_key_sid="SKsample", api_key_secret="key-secret")
    assert twilio.configured
    twilio.send(channel="text", to="5550100142", body="Hi", idempotency_key="k")
    [request] = recorder.requests
    assert request.url.path == "/2010-04-01/Accounts/ACsample/Messages.json"
    expected = base64.b64encode(b"SKsample:key-secret").decode()
    assert request.headers["Authorization"] == f"Basic {expected}"
    assert not _twilio(TwilioRecorder(), api_key_sid="SKsample").configured


def test_the_account_check_only_reads() -> None:
    recorder = TwilioRecorder()
    twilio = _twilio(recorder, auth_token="sample-token")
    found = twilio.check_account()
    assert found == {"account_status": "active", "account_type": "Full"}
    assert [r.method for r in recorder.requests] == ["GET"]
    assert recorder.requests[0].url.path == "/2010-04-01/Accounts/ACsample.json"

    numbers = TwilioRecorder(body={"incoming_phone_numbers": [{"sid": "PNsample"}]})
    assert _twilio(numbers, auth_token="t").check_number() == 1
    assert numbers.requests[0].method == "GET"
    assert numbers.requests[0].url.params["PhoneNumber"] == "+15550100100"

    with pytest.raises(NotConnected):
        _twilio(TwilioRecorder(401), auth_token="t").check_account()


# ---- opt-out and opt-in words --------------------------------------------------------


def test_the_owners_words_are_the_defaults() -> None:
    words = keywords_of(Settings(_env_file=None))  # type: ignore[call-arg]
    for word in ("dnd", "STOP", "stopall", "Unsubscribe."):
        assert keyword(word, words) == "stop"
    for word in ("hello", "Hi", "start", "subscribe", "unstop"):
        assert keyword(word, words) == "start"
    # The carriers' own opt-out words always stop, whatever the settings say.
    for word in ("cancel", "end", "quit", "optout", "revoke"):
        assert keyword(word, words) == "stop"
    assert keyword("hi there", words) is None
    assert keyword("help", words) == "help"


def test_the_words_are_settings() -> None:
    words = keywords_of(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            messaging_opt_out_words="halt",
            messaging_opt_in_words="go",
        )
    )
    assert keyword("halt", words) == "stop"
    assert keyword("go", words) == "start"
    assert keyword("hello", words) is None
    # An opt-out word is never also an opt-in word: stopping wins.
    both = Keywords.of(stop="stop,hi", start="hi,start")
    assert keyword("hi", both) == "stop"


def test_an_unconfigured_provider_stays_unconnected_outside_local() -> None:
    assert build_provider(Settings(_env_file=None, env="dev")) == (None, None)  # type: ignore[call-arg]
