"""C0287: the live postal check behind the `address_deliverable` order check. It is a
warning, off until chosen, "not connected" with no postal account, and never changes the
address. Tested with the fake postal service."""

from __future__ import annotations

from connect.integrations.address.fake import FakeAddressCheck
from connect.integrations.ports import PostalAddress
from connect.modules.orders.domain.checks import BY_KEY
from connect.modules.orders.domain.delivery_checks import postal_gaps
from connect.modules.orders.tests.test_checks_wave3_delivery import (
    TENANT,
    FakeFulfilment,
    Rig,
)
from connect.modules.orders.tests.test_checks_wave3_delivery import (
    _by_key as by_key,  # pyright: ignore[reportPrivateUsage]
)


def _gaps_from_fake(line1: str, zip_code: str) -> tuple[str, ...]:
    result = FakeAddressCheck().check(
        PostalAddress(line1=line1, city="Exampleton", state="OH", postal_code=zip_code)
    )
    return postal_gaps(result.verdict, result.changed, result.notes)


def test_the_check_is_registered_as_available_not_mandatory() -> None:
    check = BY_KEY["address_deliverable"]
    assert check.available and not check.mandatory and not check.medical_only


def test_the_postal_answer_is_put_in_words() -> None:
    assert postal_gaps("confirmed", (), ()) == ()
    assert (
        "differently (city, postal code)"
        in postal_gaps("corrected", ("city", "postal_code"), ())[0]
    )
    assert (
        "needs more: the apartment or suite number is missing"
        in postal_gaps("ambiguous", (), ("the apartment or suite number is missing",))[0]
    )
    assert "does not know this address" in postal_gaps("not_found", (), ())[0]


def test_the_fake_postal_service_answers_are_turned_into_gaps() -> None:
    assert "does not know this address" in _gaps_from_fake("nowhere", "44101")[0]
    assert "needs more" in _gaps_from_fake("12 AMBIGUOUS RD", "44101")[0]


async def test_no_postal_account_shows_not_connected_and_a_warning_never_blocks() -> None:
    rig = Rig(FakeFulfilment(postal=None))
    order_id = await rig.order()
    await rig.choose("warning", "address_deliverable")
    outcome = await rig.service.run_checks(TENANT, order_id)
    shown = by_key(outcome.results)
    assert shown["address_deliverable"].state == "failed"
    assert shown["address_deliverable"].detail == "not connected"
    assert not outcome.blocked


async def test_a_confirmed_address_passes_and_a_doubtful_one_says_why() -> None:
    rig = Rig(FakeFulfilment(postal=()))
    order_id = await rig.order()
    await rig.choose("warning", "address_deliverable")
    shown = by_key((await rig.service.run_checks(TENANT, order_id)).results)
    assert shown["address_deliverable"].state == "passed"

    rig = Rig(FakeFulfilment(postal=("the postal service does not know this address",)))
    order_id = await rig.order()
    await rig.choose("warning", "address_deliverable")
    outcome = await rig.service.run_checks(TENANT, order_id)
    result = by_key(outcome.results)["address_deliverable"]
    assert result.state == "failed" and "does not know" in result.detail
    assert not outcome.blocked
