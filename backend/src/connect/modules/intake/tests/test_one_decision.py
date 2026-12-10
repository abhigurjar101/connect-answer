"""One authorization decision, one estimate, and no payer hopping while a check is pending."""

from __future__ import annotations

from connect.integrations.ports import EligibilityAnswer
from connect.modules.intake.application.ports import EligibilityOutcome
from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.rules import (
    Coverage,
    Payer,
    decide_authorization,
    patient_estimate,
    patient_share_cents,
)
from connect.modules.intake.tests.fakes import CPAP_FAX
from connect.modules.intake.tests.test_coverage_checks import CHECK, _world  # pyright: ignore[reportPrivateUsage]

ACTIVE = EligibilityAnswer(
    found=True,
    active=True,
    covered=True,
    in_network=True,
    coinsurance_percent=20.0,
    deductible_remaining_cents=0,
    plan_name="Sample plan",
    reference="SYN-1",
)
CHEAP = OrderItem("E0562", charge_cents=30000, authorization_required=False)
FLAGGED = OrderItem("E0601", charge_cents=90000, authorization_required=True)
NO_LINE = OrderItem("K0001")


# ---- 8a. the authorization decision ------------------------------------------------------


def test_the_payers_answer_comes_first_and_the_stricter_wins() -> None:
    # Unknown: the fee schedule and the $500 guard decide, as before.
    assert decide_authorization([CHEAP], 500).need == "not_needed"
    assert decide_authorization([NO_LINE], 500).need == "confirm"
    assert decide_authorization([CHEAP], 500, "unknown").why == ""
    # The payer says yes: needed, even when the fee schedule says no.
    yes = decide_authorization([CHEAP], 500, "yes", "Sample Reviews", "555-0100")
    assert yes.need == "needed" and yes.disagree
    assert "Sample Reviews (555-0100)" in yes.why
    # The payer says no, the fee schedule says yes: the stricter wins.
    assert decide_authorization([FLAGGED], 500, "no").need == "needed"
    # The payer says no, the fee schedule has no line: a person confirms.
    assert decide_authorization([NO_LINE], 500, "no").need == "confirm"
    agree = decide_authorization([CHEAP], 500, "no")
    assert agree.need == "not_needed" and not agree.disagree


async def test_a_payer_that_says_authorization_is_needed_is_followed() -> None:
    facts = {
        "eligibility.authorization_required": "yes",
        "eligibility.authorization_vendor": "Sample Reviews",
        "eligibility.authorization_vendor_phone": "555-0100",
    }
    world, _checks = _world(
        EligibilityOutcome("answered", ACTIVE, clear=True, check_id=CHECK, facts=facts)
    )
    # E0562 alone: the fee schedule says no authorization is needed.
    case = await world.one(CPAP_FAX.replace("E0601, E0562", "E0562").split("\f")[0])
    assert case.stage == "authorization"
    assert case.waiting_for == "authorization"
    assert any(
        "payer's eligibility answer says authorization is needed" in line
        for line in world.said(case)
    )


# ---- 8b. no payer hopping while one is pending -------------------------------------------


async def test_the_next_payer_is_not_tried_while_one_is_pending() -> None:
    world, checks = _world(EligibilityOutcome("pending", detail="The payer has not answered yet."))
    world.payer_list = [
        *world.payer_list,
        Payer("SHP02", "Sample Health Plan Two", ("Sample Health",), route="availity"),
    ]
    case = await world.one()
    assert len(checks.asked) == 1
    assert case.state == "waiting"


# ---- 8c. one estimate ----------------------------------------------------------------------


def test_one_estimate_uses_the_allowed_amount_when_known_and_says_so() -> None:
    coverage = Coverage("SHP01", True, True, coinsurance_percent=20.0, deductible_remaining_cents=0)
    billed = patient_estimate([FLAGGED], coverage)
    assert billed is not None
    assert (billed.basis, billed.patient_cents) == ("billed", 18000)
    assert "billed charge" in billed.basis_label
    allowed = patient_estimate([FLAGGED], coverage, {"E0601": 50000})
    assert allowed is not None
    assert (allowed.basis, allowed.patient_cents) == ("allowed", 10000)
    assert "allows" in allowed.basis_label
    # An allowed amount for only some items: the billed charge for all, labelled.
    mixed = patient_estimate([FLAGGED, CHEAP], coverage, {"E0601": 50000})
    assert mixed is not None and mixed.basis == "billed"
    # The amount the case keeps is the same function's.
    assert patient_share_cents([FLAGGED], coverage, {"E0601": 50000}) == 10000
    assert patient_share_cents([FLAGGED], coverage) == 18000
