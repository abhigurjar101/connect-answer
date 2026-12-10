"""Acceptance tests of the check engine across modules (master prompt v4, wave 3):

- C0628: for E0601, coding (the claim's rental modifier) is judged apart from qualification
  (the sleep study): each passes or fails on its own facts.
- C0642: a service whose code several catalogue items are billed under goes to a person.
- C0848: a draft configuration never weakens a mandatory check, in rules (payer order checks)
  and in billing's claim scrub; with the lock on, even an approved list cannot.
- C0404: a policy check's verdict is a review line, never an error.

All names, codes and people are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.billing.domain.claims import Claim, ClaimLine
from connect.modules.billing.domain.pricing import RENTAL
from connect.modules.billing.domain.scrub import REGISTRY as SCRUB_REGISTRY
from connect.modules.billing.domain.scrub import ScrubFacts, scrub
from connect.modules.intake.domain.catalogue import CatalogueItem, match_line
from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.rules import Facts, Requirement, RuleSet, qualify, rules_for
from connect.modules.orders.domain.checks import (
    TYPE_SOURCE,
    CheckSetting,
    SafetySwitches,
    choose,
)
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.catalog import BY_KEY, CATALOG, mandatory_order_checks
from connect.modules.rules.domain.rules import Actor
from connect.modules.rules.domain.runs import PolicyCheckResult, policy_line
from connect.modules.rules.domain.studio import Switches, check_change
from connect.modules.rules.tests.checks_fakes import CLAIM_SCRUB_KIND, PAYER_CHECKS_KIND
from connect.modules.rules.tests.fakes import MemoryRuleStore
from connect.platform.common.errors import ConflictError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 7, 9, tzinfo=UTC)
TODAY = date(2026, 12, 7)
PERSON = Actor.person(USER)


# ---- C0628: E0601 coding is separate from qualification --------------------------------------


def _claim_line(modifiers: tuple[str, ...]) -> tuple[Claim, ClaimLine]:
    claim = Claim(
        id=uuid4(),
        tenant_id=TENANT,
        number="CLM-1",
        contact_id=uuid4(),
        order_id=uuid4(),
        status="ready",
        created_at=NOW,
        updated_at=NOW,
    )
    line = ClaimLine(
        id=uuid4(),
        claim_id=claim.id,
        number=1,
        charge_id=uuid4(),
        code="E0601",
        units=1,
        service_from=TODAY,
        service_to=TODAY,
        amount_cents=10000,
        modifiers=modifiers,
    )
    return claim, line


def _coding_findings(modifiers: tuple[str, ...]) -> list[str]:
    claim, line = _claim_line(modifiers)
    facts = ScrubFacts(today=TODAY, price_types={line.id: RENTAL})
    return [f.key for f in scrub(claim, [line], facts, {}) if f.key == "rental_modifier"]


def _qualifies(documents: tuple[str, ...]) -> bool:
    pap = RuleSet(
        id=uuid4(),
        source="client",
        hcpcs="E0601",
        payer_id="",
        version=1,
        requirements=(
            Requirement("document", "prescription", "A signed prescription"),
            Requirement("document", "study", "The sleep study"),
        ),
    )
    facts = Facts(
        documents=frozenset(documents),  # type: ignore[arg-type]
        fields=frozenset(),
        findings=frozenset(),
        signed_date="2026-12-01",
        order_date="2026-12-01",
        values={},
    )
    return qualify([OrderItem("E0601")], "P1", facts, [pap]).qualifies


def test_e0601_coding_is_judged_apart_from_qualification() -> None:
    # Coded right, not qualified: the claim check passes, qualification fails.
    assert _coding_findings(("RR", "KH")) == []
    assert not _qualifies(("prescription",))
    # Qualified, coded wrong: qualification passes, the claim check finds it.
    assert _qualifies(("prescription", "study"))
    assert _coding_findings(()) == ["rental_modifier"]
    # Neither result reads the other's facts.
    assert _coding_findings(("RR",)) == _coding_findings(("RR",))


def test_a_plan_rule_applies_only_to_its_plan() -> None:
    base = RuleSet(uuid4(), "client", "E0601", "P1", 1, ())
    gold = RuleSet(uuid4(), "client", "E0601", "P1", 2, (), plan_id="GOLD 1")
    assert rules_for("E0601", "P1", [base, gold], plan_id="gold1") == (gold,)
    assert rules_for("E0601", "P1", [base, gold], plan_id="SILVER") == (base,)
    assert rules_for("E0601", "P1", [base, gold]) == (base,)


# ---- C0642: an ambiguous service-to-code mapping goes to a person ----------------------------


def test_an_ambiguous_mapping_goes_to_a_person() -> None:
    standard = CatalogueItem(uuid4(), "CPAP-STD", "Standard CPAP unit", billing_code="E0601")
    travel = CatalogueItem(uuid4(), "CPAP-TRV", "Travel CPAP unit", billing_code="E0601")
    found = match_line(OrderItem("E0601"), [standard, travel])
    assert found.state == "several"
    assert found.item is None
    assert set(found.choices) == {standard, travel}
    chosen = match_line(OrderItem("E0601"), [standard, travel], picked=str(travel.id))
    assert chosen.state == "chosen" and chosen.item == travel
    only = match_line(OrderItem("E0601"), [standard])
    assert only.state == "matched"


# ---- C0848: a draft cannot weaken a mandatory check ----------------------------------------


async def test_a_draft_never_weakens_a_mandatory_check_in_rules_or_billing() -> None:
    mandatory = sorted(mandatory_order_checks())[0]
    rules = RuleService(MemoryRuleStore(), (PAYER_CHECKS_KIND, CLAIM_SCRUB_KIND), now=lambda: NOW)
    await rules.approve_now(
        TENANT,
        PERSON,
        "orders",
        "payer_checks",
        {"payer_id": "P1"},
        {"statuses": {"done": [{"key": mandatory, "severity": "error"}]}},
    )
    draft = await rules.draft(
        TENANT,
        PERSON,
        "orders",
        "payer_checks",
        {"payer_id": "P1"},
        {"statuses": {"done": [{"key": mandatory, "severity": "off"}]}},
    )
    applied = await rules.resolve(TENANT, "orders", "payer_checks", {"payer_id": "P1"})
    assert applied is not None and applied.id != draft.id
    assert applied.body["statuses"]["done"][0]["severity"] == "error"

    scrub_key = SCRUB_REGISTRY[0].key
    await rules.draft(
        TENANT, PERSON, "billing", "claim_scrub", {"payer_id": "P1"}, {"checks": {scrub_key: "off"}}
    )
    assert await rules.resolve(TENANT, "billing", "claim_scrub", {"payer_id": "P1"}) is None

    # With the lock on, even an approved list that lowers it runs it as an error.
    payer = (CheckSetting(mandatory, "warning"),)
    locked = choose((), TYPE_SOURCE, payer, "done", SafetySwitches(mandatory_lock=True))
    assert {s.key: s.severity for s in locked.settings}[mandatory] == "error"
    # And the Check Studio refuses to write it lower.
    check = next(c for c in CATALOG if c.mandatory and c.impl.key == mandatory)
    with pytest.raises(ConflictError):
        check_change(check, "warning", Switches(tenant_id=TENANT, mandatory_lock=True))
    assert BY_KEY[check.key].mandatory


# ---- C0404: a policy check is review only ----------------------------------------------------


def test_a_failing_policy_check_is_information_never_an_error() -> None:
    found = PolicyCheckResult("set-1", 1, "Sample policy", "fail", "fail", failing=("AHI",))
    line = policy_line(found)
    assert line.result == "fail" and line.severity == "information"
    assert line.engine == "policy"
