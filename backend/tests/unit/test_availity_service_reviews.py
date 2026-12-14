"""Availity's Service Reviews adapter. The payer configuration and the refusals are trimmed
copies of real answers from a live plan (28 November 2026, payer BCBSF, invented patient);
the accepted and status answers are made up in the public reference's shape, since no review
was accepted live. None calls Availity. All patient data is invented."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from connect.composition.intake.wiring import AuthorizationRoutes, build_authorization
from connect.integrations.availity.configurations import (
    AvailityConfigurations,
    Configuration,
    configuration_of,
)
from connect.integrations.availity.connection import AvailityConnection
from connect.integrations.availity.service_reviews import (
    DEFAULT_AUTHORIZATION_DAYS,
    AvailityServiceReviews,
    read_review,
    request_body,
)
from connect.integrations.ports import (
    AuthorizationParty,
    AuthorizationRequest,
    AuthorizationStatus,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
    RequestIncomplete,
)
from connect.platform.config.settings import Settings

SHAPES = Path(__file__).parent / "availity_shapes"
URL = "https://availity.example.test/availity/v2/service-reviews"
CONFIGURATIONS = "https://availity.example.test/availity/v1/configurations"
TOKEN = {"access_token": "tok", "expires_in": 300}
TODAY = date(2026, 11, 29)


def _shape(name: str) -> dict[str, Any]:
    return json.loads((SHAPES / name).read_text(encoding="utf-8"))


SR_CONFIG = _shape("configuration-service-reviews-hs.json")


def _bcbsf() -> Configuration:
    found = configuration_of(SR_CONFIG)
    assert found is not None
    return found


REQUEST = AuthorizationRequest(
    route="availity",
    payer_id="BCBSF",
    member_id="ZZT0001234",
    first_name="Testa",
    last_name="Sampleton",
    birth_date="1957-03-04",
    hcpcs=("E0601", "A7030"),
    diagnoses=("G47.33", "R06.83"),
    provider_npi="1234567893",
    idempotency_key="key-1",
    units=(1,),
    from_date="2026-12-01",
    provider_name="Sample Medical Supply",
    provider_tax_id="12-3456789",
    provider_address_line1="100 Sample Way",
    provider_city="Sampletown",
    provider_state="fl",
    provider_zip="32099-0001",
    provider_taxonomy="332b00000x",
    submitter_id="12345",
    patient_condition="25",
)
BARE = replace(
    REQUEST,
    provider_address_line1="",
    provider_city="",
    provider_state="",
    provider_zip="",
    provider_taxonomy="",
    submitter_id="",
    patient_condition="",
)
"""What intake held before this change: the claim identity only."""


class Portal:
    """Answers the token call and the payer's configuration, then the answers given in turn;
    records every request."""

    def __init__(self, *answers: httpx.Response | Exception, config: Any = None) -> None:
        self.answers = list(answers)
        self.seen: list[httpx.Request] = []
        self.config: Any = SR_CONFIG if config is None else config

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json=TOKEN)
        if request.url.path.endswith("/configurations"):
            if isinstance(self.config, Exception):
                raise self.config
            if isinstance(self.config, httpx.Response):
                return self.config
            return httpx.Response(200, json=self.config)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def calls(self) -> list[tuple[str, str]]:
        return [(r.method, r.url.path) for r in self.seen if not r.url.path.endswith("/token")]

    def posts(self) -> list[httpx.Request]:
        return [r for r in self.seen if r.method == "POST" and not r.url.path.endswith("/token")]


def _reviews(portal: Portal, **more: Any) -> AvailityServiceReviews:
    connection = AvailityConnection(
        token_url="https://availity.example.test/availity/v1/token",
        client_id="id",
        client_secret="secret",
        client=httpx.Client(transport=httpx.MockTransport(portal)),
        wait=lambda _seconds: None,
    )
    values: dict[str, Any] = {
        "connection": connection,
        "service_reviews_url": URL,
        "configurations": AvailityConfigurations(
            connection=connection, configurations_url=CONFIGURATIONS
        ),
        "enabled": True,
        "today": lambda: TODAY,
        **more,
    }
    return AvailityServiceReviews(**values)


def _review(code: str, **more: Any) -> dict[str, Any]:
    return {"id": "SR-1", "statusCode": code, **more}


# ---- the payer's configuration ---------------------------------------------------------


def test_the_service_review_configuration_is_read_with_its_rules() -> None:
    config = _bcbsf()
    assert (config.kind, config.subtype, config.payer_id) == ("service-reviews", "HS", "BCBSF")
    submitter = config.element("requestingProvider.submitterId")
    assert submitter is not None and submitter.required and submitter.allowed
    taxonomy = config.element("requestingProvider.specialtyCode")
    # A code list Availity checks itself: no list is read, only its name.
    assert taxonomy is not None and taxonomy.required and taxonomy.choices == ()
    assert taxonomy.code_set == "GENALLPRV03"
    quantity = config.element("procedures.serviceQuantityTypeCode")
    assert quantity is not None and quantity.values == ("FL", "DY", "HS", "VS")
    assert ("FL", "Units") in quantity.choices and quantity.choices_when
    level = config.element("serviceLevelCode")
    assert level is not None and level.required and level.values == ("E", "03", "U")
    # Allowed and required only for some service types, DME purchase (12) among them.
    condition = config.element("patient.conditionCode")
    assert condition is not None and not condition.allowed and not condition.required
    assert "12" in condition.required_when[0].values
    assert condition.required_when[0].field == "serviceTypeCode"
    providers = config.element("renderingProviders")
    assert providers is not None and providers.kind == "ObjectArray"
    kinds = {kind.name: kind for kind in providers.entry_kinds}
    assert kinds["serviceProvider"].required and not kinds["facility"].required
    assert "FA" in kinds["facility"].field_values[0].values
    first_name = config.element("renderingProviders.firstName")
    assert first_name is not None and "SJ" in first_name.required_when[0].values
    # Local midnight given in UTC: read as the local day.
    start = config.element("fromDate")
    assert start is not None and (start.earliest, start.latest) == ("2025-11-28", "2027-11-28")
    assert config.element("additionalServiceTypes") is not None
    unsupported = config.element("additionalServiceTypes")
    assert unsupported is not None and not unsupported.allowed


def test_the_270_configuration_is_read_by_the_same_parser() -> None:
    config = configuration_of(_shape("configuration-270.json"))
    assert config is not None and config.kind == "270"
    submitter = config.element("submitterId")
    assert submitter is not None and submitter.required and submitter.max_length == 50
    as_of = config.element("asOfDate")
    assert as_of is not None and as_of.kind == "Date" and as_of.required
    assert config.combinations


# ---- the request, fitted to the payer --------------------------------------------------


def test_the_request_follows_the_payers_names_codes_and_allowed_fields() -> None:
    body = request_body(REQUEST, TODAY, _bcbsf())
    # Not wrapped in `serviceReview`; the payer id is sent though the configuration does
    # not list it.
    assert "serviceReview" not in body
    assert body["payer"] == {"id": "BCBSF"}
    assert (body["requestTypeCode"], body["serviceTypeCode"], body["placeOfServiceCode"]) == (
        "HS",
        "12",
        "12",
    )
    assert body["serviceLevelCode"] == "E"  # no default: elective
    assert (body["fromDate"], body["toDate"]) == ("2026-12-01", "2027-03-01")
    assert body["subscriber"] == {"memberId": "ZZT0001234"}
    assert body["patient"] == {
        "firstName": "Testa",
        "lastName": "Sampleton",
        "birthDate": "1957-03-04",
        "subscriberRelationshipCode": "18",
        "conditionCode": "25",
    }
    # Only what this payer allows: no tax id; the zip as digits, the state in capitals.
    assert body["requestingProvider"] == {
        "lastName": "Sample Medical Supply",
        "npi": "1234567893",
        "submitterId": "12345",
        "specialtyCode": "332B00000X",
        "addressLine1": "100 Sample Way",
        "city": "Sampletown",
        "stateCode": "FL",
        "zipCode": "320990001",
        "roleCode": "1P",
    }
    assert body["diagnoses"] == [
        {"qualifierCode": "ABK", "code": "G4733"},
        {"qualifierCode": "ABF", "code": "R0683"},
    ]
    # The line quantity under the payer's names, typed "Units" (FL), never UN.
    assert body["procedures"] == [
        {
            "qualifierCode": "HC",
            "code": code,
            "fromDate": "2026-12-01",
            "toDate": "2027-03-01",
            "serviceQuantity": "1",
            "serviceQuantityTypeCode": "FL",
        }
        for code in ("E0601", "A7030")
    ]
    # The supplier is the service provider and the facility. A service provider role that
    # needs a first name (SJ) is passed over for one an organization can fill (77).
    [servicing, facility] = body["renderingProviders"]
    assert servicing["roleCode"] == "77" and "firstName" not in servicing
    assert facility["roleCode"] == "FA"
    for entry in (servicing, facility):
        assert entry["npi"] == "1234567893" and entry["specialtyCode"] == "332B00000X"
        assert entry["addressLine1"] == "100 Sample Way" and entry["zipCode"] == "320990001"
    assert "supplementalInformation" not in body  # required, but nothing in it is allowed
    assert "quantity" not in body and "quantityTypeCode" not in body


def test_a_person_type_servicing_provider_takes_the_service_provider_role() -> None:
    person = AuthorizationParty(
        name="Doe",
        first_name="Jan",
        npi="1234567893",
        taxonomy="332B00000X",
        address_line1="1 Other Road",
        city="Sampletown",
        state="FL",
        zip="32099",
    )
    body = request_body(replace(REQUEST, servicing=person), TODAY, _bcbsf())
    servicing = body["renderingProviders"][0]
    assert (servicing["roleCode"], servicing["firstName"], servicing["lastName"]) == (
        "SJ",
        "Jan",
        "Doe",
    )


def test_the_end_date_is_the_requests_else_ninety_days_never_past_the_payers_last_day() -> None:
    body = request_body(replace(REQUEST, from_date=""), TODAY, _bcbsf())
    assert body["fromDate"] == "2026-11-29"
    assert body["toDate"] == "2027-02-27"
    assert DEFAULT_AUTHORIZATION_DAYS == 90
    body = request_body(replace(REQUEST, to_date="2027-11-30"), TODAY, _bcbsf())
    assert body["toDate"] == "2027-11-30"
    body = request_body(replace(REQUEST, to_date="2031-01-01"), TODAY, _bcbsf())
    assert body["toDate"] == "2028-11-28"  # the payer's last allowed day


def test_a_level_of_service_the_payer_lists_is_kept_and_one_it_does_not_is_replaced() -> None:
    assert (
        request_body(replace(REQUEST, service_level="U"), TODAY, _bcbsf())["serviceLevelCode"]
        == "U"
    )
    assert (
        request_body(replace(REQUEST, service_level="X"), TODAY, _bcbsf())["serviceLevelCode"]
        == "E"
    )


def test_what_intake_held_before_is_not_enough_and_names_exactly_what_is_missing() -> None:
    with pytest.raises(RequestIncomplete) as raised:
        request_body(BARE, TODAY, _bcbsf())
    assert raised.value.missing == (
        "submitter_id",
        "provider_taxonomy",
        "provider_address",
        "provider_city",
        "provider_state",
        "provider_zip",
        "patient_condition",
    )
    # Keys only, never a value.
    assert "Sample" not in str(raised.value) and "1234567893" not in str(raised.value)
    assert not isinstance(raised.value, NoAnswer)


def test_a_value_the_payer_does_not_take_counts_as_missing() -> None:
    wrong = replace(REQUEST, provider_zip="3209", patient_condition="ZZ", provider_state="XX")
    with pytest.raises(RequestIncomplete) as raised:
        request_body(wrong, TODAY, _bcbsf())
    assert set(raised.value.missing) == {"provider_zip", "provider_state", "patient_condition"}


def _with_quantity_types(choices: list[dict[str, str]], default: Any = None) -> Configuration:
    body = json.loads(json.dumps(SR_CONFIG))
    procedure = body["configurations"][0]["elements"]["procedures"]["elements"]
    spec = procedure["serviceQuantityTypeCode"]
    spec["values"] = choices
    spec.pop("valuesWhen", None)
    if default is not None:
        spec["defaultValue"] = default
    found = configuration_of(body)
    assert found is not None
    return found


def test_the_quantity_type_is_units_else_the_payers_default_else_the_request_stops() -> None:
    days = {"code": "DY", "value": "Days"}
    visits = {"code": "VS", "value": "Visits"}
    with_default = _with_quantity_types([days, visits], {"code": "VS", "value": "Visits"})
    body = request_body(REQUEST, TODAY, with_default)
    assert {p["serviceQuantityTypeCode"] for p in body["procedures"]} == {"VS"}
    with pytest.raises(RequestIncomplete) as raised:
        request_body(REQUEST, TODAY, _with_quantity_types([days, visits]))
    assert raised.value.missing == ("payer:procedures.serviceQuantityTypeCode",)


# ---- reading answers -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("review", "state"),
    [
        (_review("A4"), "pending"),
        (_review("0"), "pending"),
        (_review("BR"), "pending"),
        (_review("A3"), "denied"),
        (_review("A2"), "review"),
        (_review("A6"), "review"),
        (_review("CT"), "review"),
        (_review("NA"), "review"),
        (_review("C"), "review"),
        (_review("ZZ", status="Something new"), "review"),
    ],
)
def test_each_status_code_is_read_and_anything_unplaced_goes_to_a_person(
    review: dict[str, Any], state: str
) -> None:
    assert read_review(review).state == state


def test_an_approval_carries_its_number_dates_and_units() -> None:
    status = read_review(
        _review(
            "A1",
            certificationNumber="AUTH-123",
            certificationEffectiveDate="2026-12-01T00:00:00.000+0000",
            certificationExpirationDate="2027-11-30",
            procedures=[{"code": "E0601", "statusCode": "A1", "serviceQuantity": "1"}],
        )
    )
    assert status == AuthorizationStatus(
        "approved", "SR-1", number="AUTH-123", starts="2026-12-01", expires="2027-11-30", units=1
    )


def test_an_approval_with_a_line_not_certified_goes_to_a_person() -> None:
    status = read_review(
        _review(
            "A1",
            certificationNumber="AUTH-123",
            procedures=[
                {"code": "E0601", "statusCode": "A1"},
                {"code": "A7030", "statusCode": "A3"},
            ],
        )
    )
    assert status.state == "review"
    assert "Not every item was approved" in status.detail


def test_a_denial_keeps_the_payers_reasons_and_notes() -> None:
    status = read_review(
        _review(
            "A3",
            statusReasons=[{"code": "35", "value": "Medical necessity not met"}],
            payerNotes=[{"message": "Send the sleep study."}],
        )
    )
    assert status.state == "denied"
    assert status.detail == "Medical necessity not met (35) Send the sleep study."


# ---- submitting ------------------------------------------------------------------------


def test_a_submission_reads_the_rules_then_is_followed_until_the_payer_decides() -> None:
    portal = Portal(
        httpx.Response(202, json=_review("0"), headers={"Location": f"{URL}/SR-1"}),
        httpx.Response(202, json=_review("0")),
        httpx.Response(200, json=_review("A1", certificationNumber="AUTH-9")),
    )
    status = _reviews(portal).submit(REQUEST)
    assert (status.state, status.reference, status.number) == ("approved", "SR-1", "AUTH-9")
    assert portal.calls() == [
        ("GET", "/availity/v1/configurations"),
        ("POST", "/availity/v2/service-reviews"),
        ("GET", "/availity/v2/service-reviews/SR-1"),
        ("GET", "/availity/v2/service-reviews/SR-1"),
    ]
    asked = portal.seen[1].url.params
    assert (asked["type"], asked["subtypeId"], asked["payerId"]) == (
        "service-reviews",
        "HS",
        "BCBSF",
    )
    assert "X-Api-Mock-Scenario-ID" not in portal.seen[1].headers
    sent = json.loads(portal.posts()[0].content)
    assert sent["subscriber"] == {"memberId": "ZZT0001234"}
    assert sent["requestingProvider"]["submitterId"] == "12345"


def test_the_configuration_is_kept_between_submissions() -> None:
    portal = Portal(
        httpx.Response(202, json=_review("A4"), headers={"Location": f"{URL}/SR-1"}),
        httpx.Response(202, json=_review("A4"), headers={"Location": f"{URL}/SR-2"}),
    )
    reviews = _reviews(portal)
    reviews.submit(REQUEST)
    reviews.submit(replace(REQUEST, idempotency_key="key-2"))
    configs = [c for c in portal.calls() if c[1].endswith("/configurations")]
    assert len(configs) == 1


def test_an_incomplete_request_is_never_sent() -> None:
    portal = Portal()
    with pytest.raises(RequestIncomplete) as raised:
        _reviews(portal).submit(BARE)
    assert "provider_address" in raised.value.missing
    assert portal.posts() == []
    assert portal.calls() == [("GET", "/availity/v1/configurations")]


@pytest.mark.parametrize(
    "config",
    [httpx.Response(503), httpx.Response(500), httpx.ReadTimeout("slow"), httpx.Response(429)],
)
def test_unread_rules_stop_the_submission_and_it_is_tried_again_later(config: Any) -> None:
    portal = Portal(config=config)
    with pytest.raises(OutsideSystemError) as raised:
        _reviews(portal).submit(REQUEST)
    # Nothing was sent, so it is safe to try again: never "not known".
    assert not isinstance(raised.value, (NoAnswer, NotConnected, RequestIncomplete))
    assert portal.posts() == []


def test_a_payer_without_a_configuration_is_not_connected() -> None:
    for config in (httpx.Response(404, json={}), {"configurations": []}):
        portal = Portal(config=config)
        with pytest.raises(NotConnected):
            _reviews(portal).submit(REQUEST)
        assert portal.posts() == []


def test_a_timeout_after_sending_is_not_known_and_not_sent_again() -> None:
    portal = Portal(httpx.ReadTimeout("slow"))
    with pytest.raises(NoAnswer):
        _reviews(portal).submit(REQUEST)
    assert len(portal.posts()) == 1


def test_a_server_error_after_sending_is_not_known_and_not_retried() -> None:
    portal = Portal(httpx.Response(502))
    with pytest.raises(NoAnswer) as raised:
        _reviews(portal).submit(REQUEST)
    assert not isinstance(raised.value, NotConnected)
    assert len(portal.posts()) == 1  # a POST is never sent twice by the adapter


def test_taken_without_a_reference_is_not_known() -> None:
    portal = Portal(httpx.Response(202))
    with pytest.raises(NoAnswer):
        _reviews(portal).submit(REQUEST)


def test_a_payer_without_a_configuration_still_skips_nothing_on_status() -> None:
    portal = Portal(httpx.Response(200, json=_review("A4")), config=httpx.Response(404))
    # A status check needs no configuration.
    assert _reviews(portal).status(route="availity", reference="SR-1").state == "pending"


def test_a_real_refusal_names_no_words_and_may_be_tried_again() -> None:
    for name in (
        "service-review-400-first-try.json",
        "service-review-400-wrapped.json",
        "service-review-400-condition-code.json",
    ):
        portal = Portal(httpx.Response(400, json=_shape(name)))
        with pytest.raises(OutsideSystemError) as raised:
            _reviews(portal).submit(REQUEST)
        assert not isinstance(raised.value, (NoAnswer, RequestIncomplete))
        assert "(400)" in str(raised.value)
        assert "Patient Condition" not in str(raised.value)


def test_a_refused_request_names_codes_but_not_words() -> None:
    refusal = {
        "validationMessages": [
            {"field": "patient.birthDate", "code": "43", "errorMessage": "Testa is wrong"}
        ]
    }
    portal = Portal(httpx.Response(400, json=refusal))
    with pytest.raises(OutsideSystemError) as raised:
        _reviews(portal).submit(REQUEST)
    assert "codes 43" in str(raised.value) and "Testa" not in str(raised.value)


def test_the_call_limit_before_sending_is_safe_to_try_again() -> None:
    portal = Portal(httpx.Response(429), httpx.Response(429), httpx.Response(429))
    with pytest.raises(OutsideSystemError) as raised:
        _reviews(portal).submit(REQUEST)
    assert not isinstance(raised.value, NoAnswer)


def test_a_plan_without_service_reviews_is_not_connected() -> None:
    portal = Portal(httpx.Response(403, json={}))
    with pytest.raises(NotConnected):
        _reviews(portal).submit(REQUEST)


def test_switched_off_it_calls_nothing() -> None:
    portal = Portal()
    reviews = _reviews(portal, enabled=False)
    assert not reviews.configured
    with pytest.raises(NotConnected):
        reviews.submit(REQUEST)
    assert portal.seen == []


def test_a_status_check_reads_the_review_and_a_payer_down_is_tried_later() -> None:
    portal = Portal(
        httpx.Response(200, json=_review("A3", statusReasons=[{"value": "Not covered"}])),
        httpx.Response(504, json={}),
        httpx.Response(504, json={}),
        httpx.Response(504, json={}),
        httpx.Response(200, json=_review("A4")),
    )
    reviews = _reviews(portal)
    status = reviews.status(route="availity", reference="SR-1")
    assert (status.state, status.detail) == ("denied", "Not covered")
    # A payer that is down: looked at three times, then left for the next check.
    with pytest.raises(OutsideSystemError):
        reviews.status(route="availity", reference="SR-1")
    # Pended by the payer: one look, no quick second one.
    calls = len(portal.calls())
    assert reviews.status(route="availity", reference="SR-1").state == "pending"
    assert len(portal.calls()) == calls + 1


def test_the_demo_scenario_header_is_still_sent_when_set() -> None:
    # A demo plan reads it; a live plan ignores it (seen 28 November 2026).
    portal = Portal(httpx.Response(200, json=_review("A4")))
    _reviews(portal, mock_scenario="SR-GetComplete-i").status(route="availity", reference="SR-1")
    assert portal.seen[-1].headers["X-Api-Mock-Scenario-ID"] == "SR-GetComplete-i"


class Recording:
    def __init__(self, name: str) -> None:
        self.name = name
        self.routes: list[str] = []

    def submit(self, request: AuthorizationRequest) -> AuthorizationStatus:
        self.routes.append(request.route)
        return AuthorizationStatus("pending", self.name)

    def status(self, *, route: str, reference: str) -> AuthorizationStatus:
        self.routes.append(route)
        return AuthorizationStatus("pending", self.name)


def test_each_route_goes_to_its_own_system_and_the_rest_to_the_fallback() -> None:
    availity, simulator = Recording("availity"), Recording("simulator")
    routes = AuthorizationRoutes({"availity": availity}, simulator)

    assert routes.submit(REQUEST).reference == "availity"
    assert routes.submit(replace(REQUEST, route="portal")).reference == "simulator"
    assert routes.status(route="availity", reference="x").reference == "availity"
    with pytest.raises(NotConnected):
        AuthorizationRoutes({"availity": availity}).submit(replace(REQUEST, route="portal"))


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def _connection() -> AvailityConnection:
    return AvailityConnection(
        token_url="https://availity.example.test/token", client_id="id", client_secret="s"
    )


def test_the_hosts_switch_availity_on_only_when_the_plan_has_it() -> None:
    # Outside a developer's machine: nothing until the plan has service reviews.
    assert build_authorization(_settings(env="dev"), _connection()) is None
    on = build_authorization(
        _settings(env="dev", availity_service_reviews_enabled=True), _connection()
    )
    assert isinstance(on, AuthorizationRoutes)
    # Only the availity route is connected there; a portal payer is a person's task.
    with pytest.raises(NotConnected):
        on.submit(replace(REQUEST, route="portal"))
    # On a developer's machine the simulator answers every route.
    local = build_authorization(_settings(env="local"), _connection())
    assert local is not None
    assert local.submit(REQUEST).state == "pending"
