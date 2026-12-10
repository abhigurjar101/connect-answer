"""The adapters intake uses for outside systems, each against a fake of that system:
Azure Document Intelligence, Availity's Coverages API and Twilio's Messages API.
All data here is invented."""

import base64
import json
from datetime import date
from typing import Any
from urllib.parse import parse_qsl

import httpx
import pytest

from connect.integrations.documents.azure import AzureDocumentReader
from connect.integrations.eligibility.availity import AvailityEligibility, read_coverage
from connect.integrations.messaging.twilio import TwilioMessaging, e164
from connect.integrations.ports import (
    DocumentReadError,
    EligibilityRequest,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
)

# ---- Azure Document Intelligence

ENDPOINT = "https://sample.cognitiveservices.azure.com"
OPERATION = f"{ENDPOINT}/documentintelligence/documentModels/prebuilt-layout/analyzeResults/op-1"
LAYOUT: dict[str, Any] = {
    "status": "succeeded",
    "analyzeResult": {
        "pages": [
            {
                "pageNumber": 2,
                "width": 8.5,
                "height": 11,
                "lines": [{"content": "SLEEP STUDY", "polygon": [1, 1, 3, 1, 3, 1.2, 1, 1.2]}],
            },
            {
                "pageNumber": 1,
                "width": 8.5,
                "height": 11,
                "lines": [
                    {
                        "content": "Patient: Testa Sampleton",
                        "polygon": [0.85, 1.1, 4.25, 1.1, 4.25, 1.32, 0.85, 1.32],
                    },
                    {"content": "  ", "polygon": [1, 2, 2, 2, 2, 2.1, 1, 2.1]},
                    {"content": "no box", "polygon": [1, 2]},
                ],
            },
        ]
    },
}


class FakeReader:
    def __init__(self, answers: list[dict[str, Any]], start: int = 202) -> None:
        self.answers = answers
        self.start = start
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "POST":
            return httpx.Response(self.start, headers={"Operation-Location": OPERATION})
        return httpx.Response(200, json=self.answers.pop(0))


def _reader(
    fake: FakeReader, endpoint: str = ENDPOINT, *, barcodes: bool = False
) -> AzureDocumentReader:
    return AzureDocumentReader(
        endpoint=endpoint,
        headers=lambda: {"Ocp-Apim-Subscription-Key": "sample-key"},
        client=httpx.Client(transport=httpx.MockTransport(fake)),
        wait=lambda _seconds: None,
        max_polls=3,
        barcodes=barcodes,
    )


def test_the_layout_becomes_pages_of_lines_with_their_place_on_the_page() -> None:
    fake = FakeReader([{"status": "running"}, LAYOUT])
    text = _reader(fake).read(data=b"%PDF-synthetic", content_type="application/pdf")
    assert [page.number for page in text.pages] == [1, 2]
    [line] = text.pages[0].lines
    assert line.text == "Patient: Testa Sampleton"
    assert (
        round(line.box.left, 3),
        round(line.box.top, 3),
        round(line.box.right, 3),
        round(line.box.bottom, 3),
    ) == (
        0.1,
        0.1,
        0.5,
        0.12,
    )
    sent = fake.requests[0]
    assert sent.url.path == "/documentintelligence/documentModels/prebuilt-layout:analyze"
    assert sent.url.params["api-version"] == "2024-11-30"
    assert sent.headers["Ocp-Apim-Subscription-Key"] == "sample-key"
    assert (
        base64.b64decode(httpx.Response(200, content=sent.content).json()["base64Source"])
        == b"%PDF-synthetic"
    )
    assert len(fake.requests) == 3


def test_each_line_carries_the_lowest_confidence_of_its_words() -> None:
    text_of_page = "Member ID: ZZT0001234\nDOB: 03/04/1957\nNo words here"
    layout: dict[str, Any] = {
        "status": "succeeded",
        "analyzeResult": {
            "content": text_of_page,
            "pages": [
                {
                    "pageNumber": 1,
                    "width": 8.5,
                    "height": 11,
                    "words": [
                        {
                            "content": "Member",
                            "span": {"offset": 0, "length": 6},
                            "confidence": 0.99,
                        },
                        {"content": "ID:", "span": {"offset": 7, "length": 3}, "confidence": 0.97},
                        {
                            "content": "ZZT0001234",
                            "span": {"offset": 11, "length": 10},
                            "confidence": 0.62,
                        },
                        {
                            "content": "DOB:",
                            "span": {"offset": 22, "length": 4},
                            "confidence": 0.95,
                        },
                        {
                            "content": "03/04/1957",
                            "span": {"offset": 27, "length": 10},
                            "confidence": 0.91,
                        },
                        # A word with no score, and one with no span, are ignored.
                        {"content": "No", "span": {"offset": 38, "length": 2}},
                        {"content": "words", "confidence": 0.1},
                    ],
                    "lines": [
                        {
                            "content": "Member ID: ZZT0001234",
                            "polygon": [1, 1, 4, 1, 4, 1.2, 1, 1.2],
                            "spans": [{"offset": 0, "length": 21}],
                        },
                        {
                            "content": "DOB: 03/04/1957",
                            "polygon": [1, 2, 4, 2, 4, 2.2, 1, 2.2],
                            "spans": [{"offset": 22, "length": 15}],
                        },
                        {
                            "content": "No words here",
                            "polygon": [1, 3, 4, 3, 4, 3.2, 1, 3.2],
                            "spans": [{"offset": 38, "length": 13}],
                        },
                    ],
                }
            ],
        },
    }
    text = _reader(FakeReader([layout])).read(
        data=b"%PDF-synthetic", content_type="application/pdf"
    )
    assert [line.confidence for line in text.pages[0].lines] == [0.62, 0.91, None]
    # A layout with no word scores at all leaves every line without one.
    plain = _reader(FakeReader([LAYOUT])).read(data=b"x", content_type="application/pdf")
    assert all(line.confidence is None for page in plain.pages for line in page.lines)


def test_a_document_that_cannot_be_read_says_so_and_nothing_is_assumed() -> None:
    with pytest.raises(DocumentReadError, match="could not read"):
        _reader(FakeReader([{"status": "failed"}])).read(data=b"x", content_type="application/pdf")
    with pytest.raises(DocumentReadError, match="too long"):
        _reader(FakeReader([{"status": "running"}] * 3)).read(
            data=b"x", content_type="application/pdf"
        )
    with pytest.raises(DocumentReadError, match="no pages"):
        _reader(FakeReader([{"status": "succeeded", "analyzeResult": {"pages": []}}])).read(
            data=b"x", content_type="application/pdf"
        )
    with pytest.raises(NotConnected):
        _reader(FakeReader([], start=401)).read(data=b"x", content_type="application/pdf")
    with pytest.raises(NotConnected):
        _reader(FakeReader([]), endpoint="").read(data=b"x", content_type="application/pdf")


# ---- Availity

TOKEN_URL = "https://api.availity.example/v1/token"
COVERAGES_URL = "https://api.availity.example/v1/coverages"
REQUEST = EligibilityRequest(
    payer_id="SHP01",
    member_id="ZZT0001234",
    first_name="Testa",
    last_name="Sampleton",
    birth_date="1957-03-04",
    hcpcs=("E0601",),
    provider_npi="1444444440",
)
COVERAGE: dict[str, Any] = {
    "id": "7701",
    "statusCode": "4",
    "plans": [
        {"statusCode": "6", "planName": "Old plan"},
        {
            "statusCode": "1",
            "planName": "Sample PPO",
            "benefits": [
                {"type": "30", "statusCode": "1", "amounts": {}},
                {
                    "type": "12,18",
                    "statusCode": "1",
                    "inPlanNetwork": "Yes",
                    "amounts": {
                        "outOfPocket": {
                            "inNetwork": [{"level": "Individual", "remaining": "1,200.00"}]
                        },
                        "coInsurance": {"inNetwork": [{"level": "Individual", "amount": "0.2"}]},
                        "coPayment": {"inNetwork": [{"level": "Individual", "amount": "25"}]},
                        "deductibles": {
                            "inNetwork": [
                                {"level": "Family", "total": "3000", "remaining": "900.00"},
                                {"level": "Individual", "total": "1500", "remaining": "250.50"},
                            ],
                            "outOfNetwork": [{"level": "Individual", "remaining": "5000"}],
                        },
                    },
                },
            ],
        },
    ],
}


class FakeAvaility:
    def __init__(self, answers: list[httpx.Response]) -> None:
        self.answers = answers
        self.requests: list[httpx.Request] = []
        self.tokens = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if str(request.url) == TOKEN_URL:
            self.tokens += 1
            return httpx.Response(200, json={"access_token": f"token-{self.tokens}"})
        return self.answers.pop(0)


def _availity(fake: FakeAvaility) -> AvailityEligibility:
    return AvailityEligibility(
        token_url=TOKEN_URL,
        coverages_url=COVERAGES_URL,
        client_id="sample-client",
        client_secret="sample-secret",
        client=httpx.Client(transport=httpx.MockTransport(fake)),
        wait=lambda _seconds: None,
        today=lambda: date(2026, 11, 23),
    )


def test_an_active_plan_gives_the_benefits_for_the_requested_service_type() -> None:
    fake = FakeAvaility([httpx.Response(200, json=COVERAGE)])
    answer = _availity(fake).check(REQUEST)
    assert (answer.found, answer.active, answer.covered) == (True, True, True)
    assert (answer.coinsurance_percent, answer.copay_cents, answer.deductible_remaining_cents) == (
        20.0,
        2500,
        25050,
    )
    assert (answer.plan_name, answer.reference) == ("Sample PPO", "7701")
    assert (answer.in_network, answer.out_of_pocket_remaining_cents) == (True, 120000)
    # The whole answer is kept as it came, for a person to read.
    assert json.loads(answer.raw) == COVERAGE
    token, check = fake.requests
    assert dict(parse_qsl(token.content.decode()))["scope"] == "hipaa"
    form = parse_qsl(check.content.decode())
    assert ("payerId", "SHP01") in form and ("asOfDate", "2026-11-23") in form
    assert [value for name, value in form if name == "serviceType"] == ["12", "18", "30"]
    assert check.headers["Authorization"] == "Bearer token-1"


def test_a_payer_that_has_not_answered_is_asked_again_then_reported() -> None:
    waiting = httpx.Response(202, json={"id": "7701", "statusCode": "0"})
    fake = FakeAvaility([waiting, httpx.Response(200, json=COVERAGE)])
    assert _availity(fake).check(REQUEST).active
    assert fake.requests[-1].url.path.endswith("/coverages/7701")

    still = [httpx.Response(202, json={"id": "7701", "statusCode": "0"}) for _ in range(3)]
    with pytest.raises(NoAnswer, match="not answered yet"):
        _availity(FakeAvaility(still)).check(REQUEST)


def test_a_timeout_is_a_payer_that_did_not_answer() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json={"access_token": "token-1"})
        raise httpx.ReadTimeout("too slow", request=request)

    checker = AvailityEligibility(
        token_url=TOKEN_URL,
        coverages_url=COVERAGES_URL,
        client_id="sample-client",
        client_secret="sample-secret",
        client=httpx.Client(transport=httpx.MockTransport(slow)),
    )
    with pytest.raises(NoAnswer):
        checker.check(REQUEST)


def test_an_expired_token_is_replaced_once_and_a_bad_request_means_not_found() -> None:
    fake = FakeAvaility([httpx.Response(401), httpx.Response(200, json=COVERAGE)])
    assert _availity(fake).check(REQUEST).found
    assert fake.tokens == 2
    unknown = {"userMessage": "x", "errors": [{"field": "memberId", "errorMessage": "x"}]}
    assert not _availity(FakeAvaility([httpx.Response(400, json=unknown)])).check(REQUEST).found
    with pytest.raises(OutsideSystemError):
        _availity(FakeAvaility([httpx.Response(503) for _ in range(3)])).check(REQUEST)
    empty = AvailityEligibility(token_url="", coverages_url="", client_id="", client_secret="")
    with pytest.raises(NotConnected):
        empty.check(REQUEST)


def test_a_bad_request_that_is_not_about_the_member_is_not_read_as_not_found() -> None:
    # A request Availity cannot take (a bad service type, a missing NPI) is our problem:
    # reading it as "subscriber not found" would send the patient a wrong answer.
    ours = {"userMessage": "x", "errors": [{"field": "providerNpi", "errorMessage": "x"}]}
    for answer in (
        httpx.Response(400, json=ours),
        httpx.Response(400, json={"userMessage": "x"}),
        httpx.Response(400, text="<html>bad gateway</html>"),
    ):
        with pytest.raises(OutsideSystemError, match="refused the coverage check"):
            _availity(FakeAvaility([answer])).check(REQUEST)


def test_an_answer_that_is_not_json_is_an_outside_error_not_a_crash() -> None:
    for answer in (
        httpx.Response(200, text="<html>proxy</html>"),
        httpx.Response(202, text="not json"),
    ):
        with pytest.raises(OutsideSystemError, match="could not be read"):
            _availity(FakeAvaility([answer])).check(REQUEST)
    # Twilio took the text but its answer cannot be read: it counts as sent, never resent.
    took = FakeTwilio(httpx.Response(201, text="<html>ok</html>"))
    assert _twilio(took).send(channel="text", to="5550100142", body="Hi", idempotency_key="k") == ""
    refused = FakeTwilio(httpx.Response(502, text="<html>bad gateway</html>"))
    with pytest.raises(OutsideSystemError, match=r"\(502\)"):
        _twilio(refused).send(channel="text", to="5550100142", body="Hi", idempotency_key="k")


def test_refusals_keep_no_patient_contact_in_their_words() -> None:
    refused = FakeTwilio(
        httpx.Response(
            400, json={"code": 21211, "message": "The 'To' number +15550100142 is not valid."}
        )
    )
    with pytest.raises(OutsideSystemError) as caught:
        _twilio(refused).send(channel="text", to="5550100142", body="Hi", idempotency_key="k")
    assert str(caught.value) == "Twilio refused the text (400, code 21211)."

    class Failing:
        def send(self, *, to: str, subject: str, body: str) -> str:
            raise RuntimeError(f"mailbox {to} is full")

    with pytest.raises(OutsideSystemError) as mailed:
        _twilio(refused, email=Failing()).send(
            channel="email", to="patient@example.test", body="Hi", idempotency_key="k"
        )
    assert "patient@example.test" not in str(mailed.value)
    assert str(mailed.value) == "The email was not sent (RuntimeError)."


def test_how_plan_statuses_are_read() -> None:
    assert not read_coverage({"id": "1", "plans": []}, ["12"]).found
    known = read_coverage({"plans": [{"statusCode": "6"}]}, ["12"])
    assert (known.found, known.active) == (True, False)
    plain = read_coverage({"plans": [{"statusCode": "3", "groupName": "Group A"}]}, ["12"])
    assert (plain.active, plain.covered, plain.plan_name) == (True, None, "Group A")
    assert (plain.in_network, plain.out_of_pocket_remaining_cents) == (None, None)
    outside = read_coverage(
        {"plans": [{"statusCode": "1", "benefits": [{"type": "12", "inPlanNetwork": "No"}]}]},
        ["12"],
    )
    assert outside.in_network is False
    refused = read_coverage(
        {"plans": [{"statusCode": "1", "benefits": [{"type": "12", "statusCode": "6"}]}]}, ["12"]
    )
    assert refused.covered is False


# ---- Twilio


class FakeTwilio:
    def __init__(self, answer: httpx.Response) -> None:
        self.answer = answer
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answer


def _twilio(fake: FakeTwilio, **more: Any) -> TwilioMessaging:
    return TwilioMessaging(
        account_sid="ACsample",
        auth_token="sample-token",
        from_number="+15550100100",
        client=httpx.Client(transport=httpx.MockTransport(fake)),
        **more,
    )


def test_a_text_is_sent_to_the_number_in_the_form_twilio_wants() -> None:
    fake = FakeTwilio(httpx.Response(201, json={"sid": "SM123"}))
    sent = _twilio(fake).send(
        channel="text", to="(555) 010-0142", body="Hello", idempotency_key="k"
    )
    assert sent == "SM123"
    [request] = fake.requests
    assert request.url.path == "/2010-04-01/Accounts/ACsample/Messages.json"
    assert dict(parse_qsl(request.content.decode())) == {
        "To": "+15550100142",
        "Body": "Hello",
        "From": "+15550100100",
    }
    assert request.headers["Authorization"].startswith("Basic ")
    assert e164("1-555-010-0142") == "+15550100142"


def test_a_refused_text_is_explained_and_a_stop_is_respected() -> None:
    stopped = FakeTwilio(httpx.Response(400, json={"code": 21610, "message": "unsubscribed"}))
    with pytest.raises(OutsideSystemError, match="replied STOP"):
        _twilio(stopped).send(channel="text", to="5550100142", body="Hi", idempotency_key="k")
    with pytest.raises(OutsideSystemError, match="10-digit"):
        _twilio(stopped).send(channel="text", to="12345", body="Hi", idempotency_key="k")
    with pytest.raises(NotConnected):
        _twilio(FakeTwilio(httpx.Response(401))).send(
            channel="text", to="5550100142", body="Hi", idempotency_key="k"
        )
    with pytest.raises(NotConnected):
        TwilioMessaging(account_sid="", auth_token="").send(
            channel="text", to="5550100142", body="Hi", idempotency_key="k"
        )
    with pytest.raises(NotConnected):
        _twilio(stopped).send(channel="email", to="a@example.test", body="Hi", idempotency_key="k")


def test_an_email_goes_through_the_platforms_own_sender() -> None:
    class Mailer:
        def __init__(self) -> None:
            self.sent: list[tuple[str, str]] = []

        def send(self, *, to: str, subject: str, body: str) -> str:
            self.sent.append((to, subject))
            return "mail-1"

    mailer = Mailer()
    sender = _twilio(FakeTwilio(httpx.Response(500)), email=mailer)
    assert (
        sender.send(channel="email", to="a@example.test", body="Hi", idempotency_key="k")
        == "mail-1"
    )
    assert mailer.sent == [("a@example.test", "A message about your order")]


# ---- batch 3: barcodes, delivery states and attachments


def test_the_reader_asks_for_barcodes_on_the_same_call_and_returns_their_values() -> None:
    with_codes: dict[str, Any] = {
        "status": "succeeded",
        "analyzeResult": {
            "pages": [
                {**LAYOUT["analyzeResult"]["pages"][0], "barcodes": [{"value": " OS-AAAA-BBBB "}]},
                {**LAYOUT["analyzeResult"]["pages"][1], "barcodes": [{"kind": "QRCode"}]},
            ]
        },
    }
    fake = FakeReader([with_codes])
    text = _reader(fake, barcodes=True).read(data=b"%PDF-synthetic", content_type="application/pdf")
    assert fake.requests[0].url.params["features"] == "barcodes"
    assert text.barcodes == ("OS-AAAA-BBBB",)
    plain = _reader(FakeReader([LAYOUT])).read(data=b"x", content_type="application/pdf")
    assert plain.barcodes == ()


def test_the_paid_barcodes_add_on_is_not_asked_for_by_default() -> None:
    fake = FakeReader([LAYOUT])
    text = _reader(fake).read(data=b"%PDF-synthetic", content_type="application/pdf")
    assert "features" not in fake.requests[0].url.params
    assert text.barcodes == ()


def test_twilio_says_what_it_did_with_a_text_when_it_took_it() -> None:
    sender = _twilio(FakeTwilio(httpx.Response(201, json={"sid": "SM9", "status": "queued"})))
    assert sender.send(channel="text", to="5550100142", body="Hi", idempotency_key="k") == "SM9"
    assert sender.delivery_state("SM9") == "queued"
    assert sender.delivery_state("SM-unknown") is None
    silent = _twilio(FakeTwilio(httpx.Response(201, json={"sid": "SM10"})))
    silent.send(channel="text", to="5550100142", body="Hi", idempotency_key="k")
    assert silent.delivery_state("SM10") is None


def test_microsoft_365_email_carries_an_attachment() -> None:
    from connect.integrations.email.graph import GraphEmailSender
    from connect.integrations.ports import Attachment

    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "oauth2" in request.url.path:
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        return httpx.Response(202)

    sender = GraphEmailSender(
        tenant_id="tenant",
        client_id="client",
        client_secret="secret",
        sender="intake@example.test",
        client=httpx.Client(transport=httpx.MockTransport(answer)),
    )
    sender.send_with_attachment(
        to="5550100199@fax.example",
        subject="Documents needed",
        body="Body",
        attachment=Attachment("order-status-OS-AAAA-BBBB.pdf", "application/pdf", b"%PDF-1"),
    )
    message = httpx.Response(200, content=seen[-1].content).json()["message"]
    [attached] = message["attachments"]
    assert attached["name"] == "order-status-OS-AAAA-BBBB.pdf"
    assert attached["contentType"] == "application/pdf"
    assert base64.b64decode(attached["contentBytes"]) == b"%PDF-1"
