"""Payer contracts, the readiness list and fee schedules narrowed to a plan (t_0095): a
contract's versions, restricted terms hidden without the rates permission, missing and
expired contracts, codes no schedule prices, payers with no route, a branch's schedule,
overlapping and expired schedule versions, and a plan's schedule found only when the plan is
named. All names and numbers are invented."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest

from connect.modules.billing.application.contracts import ContractService
from connect.modules.billing.application.ports import PolicyFacts
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.domain.contracts import Contract, ReadinessPayer
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import FeeLine, PriceAsk
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    KnownBranches,
    KnownCoverage,
    KnownOrders,
    MemoryPricingStore,
)
from connect.modules.billing.tests.routing_fakes import (
    KnownChannels,
    KnownOpenOrders,
    KnownReadinessPayers,
    MemoryContractStore,
)
from connect.platform.common.errors import ValidationError

TODAY = NOW.date()
CONTACT = uuid4()
BRANCH = uuid4()


def contract(payer: str = "P1", **kw: object) -> Contract:
    values: dict[str, object] = {
        "id": uuid4(),
        "tenant_id": TENANT,
        "family_id": uuid4(),
        "version": 1,
        "payer_id": payer,
        "name": "Main contract",
        "effective_from": date(2026, 1, 1),
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(kw)
    return Contract(**values)  # type: ignore[arg-type]


class Rig:
    def __init__(self) -> None:
        self.prices = MemoryPricingStore()
        self.orders = KnownOrders()
        self.coverage = KnownCoverage()
        self.pricing = PricingService(
            self.prices,
            orders=self.orders,
            coverage=self.coverage,
            branches=KnownBranches({BRANCH}),
            now=lambda: NOW,
        )
        self.payers = KnownReadinessPayers(
            [
                ReadinessPayer("P1", "Acme Health", eligibility_route=True, claims_route=True),
                ReadinessPayer("P2", "Beta Care"),
                ReadinessPayer("MCR", "Medicare", eligibility_route=True, medicare=True),
            ]
        )
        self.open = KnownOpenOrders()
        self.channels = KnownChannels()
        self.store = MemoryContractStore()
        self.service = ContractService(
            self.store,
            self.prices,
            payers=self.payers,
            pricing=self.pricing,
            orders=self.open,
            channels=self.channels,
            now=lambda: NOW,
        )


async def test_a_contract_has_versions_and_restricted_terms_are_hidden() -> None:
    rig = Rig()
    first = await rig.service.add(
        TENANT, USER, contract(restricted=True, terms="110% of the allowable"), sees_rates=True
    )
    shown = await rig.service.contracts(TENANT, sees_rates=False)
    assert shown[0].terms == "" and shown[0].restricted
    assert (await rig.service.contracts(TENANT, sees_rates=True))[0].terms.startswith("110%")
    with pytest.raises(ValidationError, match="contract rates"):
        await rig.service.add(TENANT, USER, contract(restricted=True), sees_rates=False)
    second = await rig.service.new_version(
        TENANT,
        USER,
        first.contract.id,
        contract(payer="IGNORED", effective_from=date(2027, 1, 1), terms=""),
        sees_rates=False,
    )
    assert second.contract.version == 2 and second.contract.family_id == first.contract.family_id
    assert second.contract.payer_id == "P1"
    # Without the rates permission the restricted terms were carried over unseen.
    kept = rig.store.kept[second.contract.id]
    assert kept.restricted and kept.terms == "110% of the allowable"
    with pytest.raises(ValidationError, match="your payers"):
        await rig.service.add(TENANT, USER, contract(payer="NOPE"), sees_rates=True)


async def test_overlapping_contracts_are_a_warning_not_a_refusal() -> None:
    rig = Rig()
    await rig.service.add(TENANT, USER, contract(), sees_rates=True)
    second = await rig.service.add(
        TENANT, USER, contract(name="Side letter", effective_from=date(2026, 6, 1)), sees_rates=True
    )
    assert len(second.overlaps) == 1


async def test_readiness_lists_missing_and_expired_contracts_and_routes() -> None:
    rig = Rig()
    await rig.service.add(TENANT, USER, contract(effective_to=date(2026, 6, 30)), sees_rates=True)
    found = await rig.service.readiness(TENANT)
    kinds = {(i.kind, i.payer_id) for i in found.issues}
    assert ("expired_contract", "P1") in kinds
    assert ("missing_contract", "P2") in kinds
    assert ("no_eligibility_route", "P2") in kinds and ("no_claim_route", "P2") in kinds
    assert not any(payer == "MCR" and kind.endswith("contract") for kind, payer in kinds)
    assert ("no_claim_route", "P1") not in kinds
    rig.channels.every_payer = True
    again = {(i.kind, i.payer_id) for i in (await rig.service.readiness(TENANT)).issues}
    assert ("no_claim_route", "P2") not in again


async def test_a_contract_ending_soon_is_listed_as_information() -> None:
    rig = Rig()
    await rig.service.add(TENANT, USER, contract(effective_to=date(2026, 12, 15)), sees_rates=True)
    issues = (await rig.service.readiness(TENANT)).issues
    soon = [i for i in issues if i.kind == "expiring_contract"]
    assert soon and soon[0].severity == "info"


async def test_readiness_lists_a_code_no_schedule_prices() -> None:
    rig = Rig()
    schedule = await rig.pricing.add_schedule(TENANT, USER, name="Default")
    await rig.pricing.add_version(TENANT, USER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])
    order = BillingOrder(
        id=uuid4(),
        tenant_id=TENANT,
        contact_id=CONTACT,
        number="ORD-1",
        status="open",
        items=(OrderLine(uuid4(), "A7030"), OrderLine(uuid4(), "E0999")),
        order_date=TODAY,
    )
    rig.orders.orders[order.id] = order
    rig.open.ids.append(order.id)
    found = await rig.service.readiness(TENANT)
    unmapped = [i for i in found.issues if i.kind == "unmapped_code"]
    assert [i.code for i in unmapped] == ["E0999"] and found.orders_checked == 1


async def test_a_branch_schedule_wins_for_its_branch() -> None:
    rig = Rig()
    general = await rig.pricing.add_schedule(TENANT, USER, name="Acme", payer_id="P1")
    branch = await rig.pricing.add_schedule(
        TENANT, USER, name="Acme north", payer_id="P1", branch_id=BRANCH
    )
    await rig.pricing.add_version(TENANT, USER, general.id, [FeeLine(uuid4(), "A7030", 4000)])
    await rig.pricing.add_version(TENANT, USER, branch.id, [FeeLine(uuid4(), "A7030", 3500)])
    ask = PriceAsk(code="A7030", day=TODAY)
    at_branch = await rig.pricing.price(TENANT, [ask], payer_id="P1", branch_id=BRANCH)
    elsewhere = await rig.pricing.price(TENANT, [ask], payer_id="P1", branch_id=uuid4())
    assert (at_branch[0].charge_cents, at_branch[0].reason) == (3500, "payer_branch")
    assert (elsewhere[0].charge_cents, elsewhere[0].reason) == (4000, "payer")


async def test_schedule_versions_by_date_of_service_and_an_expired_line() -> None:
    rig = Rig()
    schedule = await rig.pricing.add_schedule(TENANT, USER, name="Acme", payer_id="P1")
    await rig.pricing.add_version(
        TENANT,
        USER,
        schedule.id,
        [
            FeeLine(uuid4(), "A7030", 4000),
            FeeLine(uuid4(), "A7031", 900, ends_on=date(2026, 3, 31)),
        ],
    )
    await rig.pricing.add_version(
        TENANT,
        USER,
        schedule.id,
        [
            FeeLine(uuid4(), "A7030", 4400),
            FeeLine(uuid4(), "A7031", 900, ends_on=date(2026, 3, 31)),
        ],
        effective_from=date(2026, 12, 1),
    )
    early = await rig.pricing.price(
        TENANT, [PriceAsk(code="A7030", day=date(2026, 11, 30))], payer_id="P1"
    )
    late = await rig.pricing.price(
        TENANT, [PriceAsk(code="A7030", day=date(2026, 12, 2))], payer_id="P1"
    )
    expired = await rig.pricing.price(
        TENANT, [PriceAsk(code="A7031", day=date(2026, 6, 1))], payer_id="P1"
    )
    assert (early[0].charge_cents, early[0].version) == (4000, 1)
    assert (late[0].charge_cents, late[0].version) == (4400, 2)
    assert not expired[0].found


async def test_a_plan_schedule_is_found_only_when_the_plan_is_named() -> None:
    rig = Rig()
    payer = await rig.pricing.add_schedule(TENANT, USER, name="Acme", payer_id="P1")
    plan = await rig.pricing.add_schedule(
        TENANT, USER, name="Acme Gold", payer_id="P1", plan_id="gold-1"
    )
    assert plan.plan_id == "GOLD-1"
    await rig.pricing.add_version(TENANT, USER, payer.id, [FeeLine(uuid4(), "A7030", 4000)])
    await rig.pricing.add_version(TENANT, USER, plan.id, [FeeLine(uuid4(), "A7030", 3000)])
    ask = PriceAsk(code="A7030", day=TODAY)
    unnamed = await rig.pricing.price(TENANT, [ask], payer_id="P1")
    named = await rig.pricing.price(TENANT, [ask], payer_id="P1", plan_id="GOLD-1")
    assert (unnamed[0].charge_cents, unnamed[0].reason) == (4000, "payer")
    assert (named[0].charge_cents, named[0].reason) == (3000, "payer_plan")
    with pytest.raises(ValidationError, match="names the plan's payer"):
        await rig.pricing.add_schedule(TENANT, USER, name="Orphan", plan_id="X")
    # An order whose primary policy writes the plan number is priced by the plan's schedule.
    rig.coverage.policies.append(
        PolicyFacts(
            id=uuid4(),
            contact_id=CONTACT,
            level="P",
            payer_id="P1",
            active=True,
            plan_number="GOLD-1",
        )
    )
    order = BillingOrder(
        id=uuid4(),
        tenant_id=TENANT,
        contact_id=CONTACT,
        number="ORD-2",
        status="open",
        items=(OrderLine(uuid4(), "A7030"),),
        order_date=TODAY,
    )
    rig.orders.orders[order.id] = order
    _order, _payer, priced = await rig.pricing.quote_order(TENANT, order.id)
    assert priced[0].quote.charge_cents == 3000
