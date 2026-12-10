"""Prior authorization when the portal's answer is not plain: a payer's answer code cannot
place goes to a person, a submission whose result is not known is never sent twice, and a
refused one may be tried again. All data is invented."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from connect.integrations.ports import (
    AuthorizationRequest,
    AuthorizationStatus,
    NoAnswer,
    OutsideSystemError,
    RequestIncomplete,
)
from connect.modules.intake.domain.authorization import (
    Authorization,
    missing_details,
    request_ends,
)
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.infrastructure.simulators import SimulatedAuthorization
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World


@dataclass
class Failing(SimulatedAuthorization):
    """Fails the first submissions with the errors given, then works as the simulator."""

    errors: list[Exception] = field(default_factory=list[Exception])
    tries: int = 0

    def submit(self, request: AuthorizationRequest) -> AuthorizationStatus:
        self.tries += 1
        if self.errors:
            raise self.errors.pop(0)
        return SimulatedAuthorization.submit(self, request)


def _auths(world: World, case: Case) -> list[Authorization]:
    return [a for a in world.auth_store.rows.values() if a.case_id == case.id]


async def _settle(world: World, case: Case, action: str, **values: str) -> Case:
    item = world.open_item(case)
    return await world.engine.resolve(TENANT, item.id, Resolution(action, values), by=USER)


async def test_an_answer_code_cannot_place_goes_to_a_person() -> None:
    world = World()
    case = await world.one(CPAP_FAX.replace("ZZT0001234", "REVIEW0001"))
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert (case.stage, case.reason) == ("authorization", "authorization_review")
    assert "not with a plain yes or no" in case.detail
    assert "Approved in part" in case.detail
    [auth] = _auths(world, case)
    assert auth.status == "pending"  # never approved or denied by a guess
    item = world.open_item(case)
    assert [c.key for c in item.choices] == ["approved", "record_call", "check_again", "close"]
    log = [line.result for line in world.auth_store.log if line.case_id == case.id]
    assert log[-1] == "Portal check: The payer's answer needs a person."
    # "Check again" asks the portal again; the same answer comes back to a person.
    case = await _settle(world, case, "check_again")
    case = world.case(case)
    assert case.reason == "authorization_review"
    assert world.authorization.checks == 2
    case = await _settle(world, case, "approved", number="A-55", expires="12/31/2027")
    assert case.stage == "registration"
    [auth] = _auths(world, case)
    assert (auth.status, auth.number, auth.ends) == ("approved", "A-55", "2027-12-31")


async def test_a_submission_without_an_answer_is_never_sent_twice() -> None:
    portal = Failing(errors=[NoAnswer("Availity did not answer in time.")])
    world = World(authorization=portal)
    case = await world.one()
    assert case.state == "waiting"  # tried again later, as any outside failure
    world.later(minutes=5)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert (case.stage, case.reason) == ("authorization", "authorization_not_submitted")
    assert "do not know whether the authorization request reached" in case.detail
    assert portal.tries == 1  # not sent again
    item = world.open_item(case)
    assert [c.key for c in item.choices] == ["sent_by_hand", "approved", "record_call", "close"]
    # The person finds it in the portal and records it with its reference.
    case = await _settle(
        world, case, "sent_by_hand", channel="portal", reference="AV-77", submitted_at=""
    )
    [auth] = _auths(world, case)
    assert (auth.status, auth.reference) == ("submitted", "AV-77")
    assert portal.tries == 1


async def test_a_refused_submission_may_be_tried_again() -> None:
    portal = Failing(errors=[OutsideSystemError("Availity refused the request (400).")])
    world = World(authorization=portal)
    case = await world.one()
    assert case.state == "waiting"
    world.later(minutes=5)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert portal.tries == 2  # nothing was at the payer, so it was sent again
    [auth] = _auths(world, case)
    assert auth.status == "pending"
    assert case.waiting_for == "authorization"


async def test_the_request_carries_units_dates_and_the_billing_provider() -> None:
    world = World()
    await world.one()
    [request] = world.authorization.submitted.values()
    assert len(request.units) == len(request.hcpcs) and all(u >= 1 for u in request.units)
    assert request.from_date == "2026-11-23"  # the client's own day (New York)
    assert request.provider_npi and request.provider_name
    assert request.route  # the payer's route decides the system


async def test_an_incomplete_request_asks_a_person_and_is_not_sent_again() -> None:
    missing = ("provider_address", "provider_taxonomy", "submitter_id")
    portal = Failing(errors=[RequestIncomplete("details missing", missing=missing)])
    world = World(authorization=portal)
    case = await world.one()
    case = world.case(case)
    assert (case.stage, case.reason) == ("authorization", "authorization_not_submitted")
    assert "was not sent" in case.detail
    assert "street address and taxonomy code of the default billing branch" in case.detail
    assert "Availity submitter ID in Eligibility settings" in case.detail
    item = world.open_item(case)
    assert [c.key for c in item.choices] == ["sent_by_hand", "retry", "record_call", "close"]
    # Never retried in a loop: later passes leave it with the person.
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.reason == "authorization_not_submitted"
    assert portal.tries == 1
    [auth] = _auths(world, case)
    assert auth.status == "drafted"  # nothing is at the payer
    # Once the details are added, "Try again" submits afresh.
    case = await _settle(world, case, "retry")
    case = world.case(case)
    assert portal.tries == 2
    [auth] = _auths(world, case)
    assert auth.status == "pending"


def test_the_words_for_missing_details_name_where_to_add_them() -> None:
    words = missing_details(
        ("provider_zip", "submitter_id", "patient_condition", "payer:transportDistance")
    )
    assert words == (
        "Add the ZIP code of the default billing branch. Add the organization's Availity "
        "submitter ID in Eligibility settings. The payer also needs the patient's condition "
        "code (this payer asks for one for DME) and the payer's field transportDistance."
    )


def test_the_request_runs_for_the_length_of_need_else_the_adapter_decides() -> None:
    start = date(2026, 1, 31)
    assert request_ends(start, 13) == "2027-02-28"
    assert request_ends(start, None) == ""
    assert request_ends(start, 99) == ""  # lifetime
    assert request_ends(start, 0) == ""
