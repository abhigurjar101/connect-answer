"""Pricing: which schedule and line price an item and why, versions by day, overlaps
refused, rental months and modifiers, Intake's screen kept whole, and the patient share
estimate with its inputs. All names and numbers are invented."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.billing.application.ports import EligibilityFacts, PolicyFacts
from connect.modules.billing.application.pricing import IntakeLine, PricingService
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import (
    FeeLine,
    ShareInputs,
    ShareRule,
    check_lines,
    clean_share_rules,
    patient_share,
)
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    KnownBranches,
    KnownContacts,
    KnownCoverage,
    KnownOrders,
    KnownShareRules,
    MemoryPricingStore,
    PriceTypeList,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

CONTACT = uuid4()
BRANCH = uuid4()
TODAY = NOW.date()


def line(code: str, cents: int, **kw: object) -> FeeLine:
    return FeeLine(id=uuid4(), code=code, charge_cents=cents, **kw)  # pyright: ignore[reportArgumentType]


class Rig:
    def __init__(self) -> None:
        self.store = MemoryPricingStore()
        self.orders = KnownOrders()
        self.coverage = KnownCoverage()
        self.contacts = KnownContacts()
        self.rules = KnownShareRules()
        self.pricing = PricingService(
            self.store,
            orders=self.orders,
            coverage=self.coverage,
            contacts=self.contacts,
            rules=self.rules,
            branches=KnownBranches({BRANCH}),
            lists=PriceTypeList(),
            now=lambda: NOW,
        )

    async def schedule(
        self, payer: str, lines: list[FeeLine], *, branch: UUID | None = None, region: str = ""
    ) -> UUID:
        made = await self.pricing.add_schedule(
            TENANT, USER, name=payer or "Default", payer_id=payer, branch_id=branch, region=region
        )
        await self.pricing.add_version(TENANT, USER, made.id, lines)
        return made.id

    def order(self, *items: OrderLine, self_pay: bool = False) -> UUID:
        order = BillingOrder(
            id=uuid4(),
            tenant_id=TENANT,
            contact_id=CONTACT,
            number="ORD-1",
            status="open",
            items=items,
            branch_id=BRANCH,
            self_pay=self_pay,
            delivered_on=TODAY,
        )
        self.orders.orders[order.id] = order
        return order.id

    def insured(self, payer: str = "PAYER1") -> None:
        self.coverage.policies.append(
            PolicyFacts(
                id=uuid4(),
                contact_id=CONTACT,
                level="P",
                payer_id=payer,
                active=True,
                member_id_given=True,
            )
        )


async def test_the_payer_schedule_prices_first_and_the_default_answers_the_rest() -> None:
    rig = Rig()
    await rig.schedule("", [line("E0601", 90000), line("A7030", 4000)])
    await rig.schedule("PAYER1", [line("E0601", 80000, allowed_cents=70000)])
    rig.insured()
    order_id = rig.order(OrderLine(uuid4(), "E0601"), OrderLine(uuid4(), "A7030", quantity=2))
    _order, payer, priced = await rig.pricing.quote_order(TENANT, order_id)
    assert payer == "PAYER1"
    cpap, mask = (p.quote for p in priced)
    assert (cpap.charge_cents, cpap.allowed_cents, cpap.reason) == (80000, 70000, "payer")
    assert (mask.charge_cents, mask.total_cents, mask.reason) == (4000, 8000, "default")
    assert mask.why == "the default schedule: the payer's schedule has no line for this code"


async def test_self_pay_uses_the_default_schedule_and_branch_beats_region() -> None:
    rig = Rig()
    await rig.schedule("", [line("E0601", 90000)])
    await rig.schedule("", [line("E0601", 85000)], branch=BRANCH)
    await rig.schedule("", [line("E0601", 88000)], region="TX")
    rig.contacts.regions[CONTACT] = "TX"
    rig.insured()
    order_id = rig.order(OrderLine(uuid4(), "E0601"), self_pay=True)
    _o, payer, priced = await rig.pricing.quote_order(TENANT, order_id)
    assert payer == ""
    assert (priced[0].quote.charge_cents, priced[0].quote.reason) == (85000, "default_branch")
    assert priced[0].quote.why.endswith("the order is self pay")


async def test_no_line_anywhere_is_said_plainly() -> None:
    rig = Rig()
    order_id = rig.order(OrderLine(uuid4(), "E0601"))
    _o, _p, priced = await rig.pricing.quote_order(TENANT, order_id)
    assert (priced[0].quote.found, priced[0].quote.reason) == (False, "none")


async def test_a_version_applies_from_its_day_and_never_changes() -> None:
    rig = Rig()
    schedule = await rig.schedule("", [line("E0601", 90000)])
    later = TODAY + timedelta(days=30)
    version, _lines = await rig.pricing.add_version(
        TENANT, USER, schedule, [line("E0601", 95000)], effective_from=later
    )
    assert version.number == 2
    order_id = rig.order(OrderLine(uuid4(), "E0601"))
    _o, _p, now = await rig.pricing.quote_order(TENANT, order_id)
    _o, _p, then = await rig.pricing.quote_order(TENANT, order_id, day=later)
    assert (now[0].quote.charge_cents, now[0].quote.version) == (90000, 1)
    assert (then[0].quote.charge_cents, then[0].quote.version) == (95000, 2)
    first, kept = await rig.pricing.version(TENANT, schedule, 1)
    assert first.number == 1 and kept[0].charge_cents == 90000


def test_overlapping_lines_are_refused_and_rental_months_split() -> None:
    with pytest.raises(ValidationError, match="overlap"):
        check_lines([line("E0601", 1), line("E0601", 2)])
    with pytest.raises(ValidationError, match="only a rental line"):
        check_lines([line("E0601", 1, price_type="PUR", rental_month_from=1)])
    months = check_lines(
        [
            line("E0601", 9000, price_type="RENT", rental_month_from=1, rental_month_to=3),
            line("E0601", 7000, price_type="RENT", rental_month_from=4, rental_month_to=13),
            line("E0601", 90000, price_type="PUR"),
            line("E0601", 100, modifiers=("KX",), starts_on=date(2026, 1, 1)),
        ]
    )
    assert len(months) == 4
    with pytest.raises(ValidationError, match="overlap"):
        check_lines(
            [
                line("E0601", 9000, price_type="RENT", rental_month_from=1, rental_month_to=3),
                line("E0601", 7000, price_type="RENT", rental_month_from=3, rental_month_to=13),
            ]
        )


async def test_a_rental_month_and_modifiers_choose_the_line() -> None:
    rig = Rig()
    await rig.schedule(
        "",
        [
            line("E0601", 9000, price_type="RENT", rental_month_from=1, rental_month_to=3),
            line("E0601", 7000, price_type="RENT", rental_month_from=4, rental_month_to=13),
            line("E0601", 6500, price_type="RENT", modifiers=("KX",), rental_month_from=4),
            line("E0601", 90000, price_type="PUR"),
        ],
    )
    order_id = rig.order(OrderLine(uuid4(), "E0601", price_type="RENT"))
    _o, _p, first = await rig.pricing.quote_order(TENANT, order_id, rental_month=2)
    _o, _p, fifth = await rig.pricing.quote_order(TENANT, order_id, rental_month=5)
    assert first[0].quote.charge_cents == 9000
    assert fifth[0].quote.charge_cents == 7000
    kx = rig.order(OrderLine(uuid4(), "E0601", price_type="RENT", modifiers=("KX",)))
    _o, _p, marked = await rig.pricing.quote_order(TENANT, kx, rental_month=5)
    assert (marked[0].quote.charge_cents, marked[0].quote.modifiers) == (6500, ("KX",))
    bought = rig.order(OrderLine(uuid4(), "E0601", price_type="PUR"))
    _o, _p, purchase = await rig.pricing.quote_order(TENANT, bought)
    assert purchase[0].quote.charge_cents == 90000


async def test_schedules_are_one_per_scope_and_price_types_come_from_the_list() -> None:
    rig = Rig()
    await rig.schedule("PAYER1", [])
    with pytest.raises(ConflictError):
        await rig.pricing.add_schedule(TENANT, USER, name="Again", payer_id="PAYER1")
    with pytest.raises(ValidationError, match="branch"):
        await rig.pricing.add_schedule(TENANT, USER, name="B", branch_id=uuid4())
    schedule = await rig.schedule("PAYER2", [])
    with pytest.raises(ValidationError, match="rental or purchase"):
        await rig.pricing.add_version(
            TENANT, USER, schedule, [line("E0601", 1, price_type="LEASE")]
        )
    with pytest.raises(NotFoundError):
        await rig.pricing.schedule(UUID(int=7), schedule)


async def test_intake_screen_lines_keep_what_intake_does_not_show() -> None:
    rig = Rig()
    schedule = await rig.schedule(
        "", [line("E0601", 90000, allowed_cents=70000, modifiers=("NU",)), line("A7030", 4000)]
    )
    seen = await rig.pricing.intake_lines(TENANT)
    assert sorted(i.line.code for i in seen) == ["A7030", "E0601"]
    # Intake saves the same list with one new line: the shown ones keep their details.
    await rig.pricing.replace_intake_lines(
        TENANT,
        [IntakeLine(i.payer_id, i.line) for i in seen]
        + [IntakeLine("PAYER1", line("E0562", 30000))],
    )
    _v, kept = await rig.pricing.version_in_force(TENANT, schedule, TODAY)
    cpap = next(item for item in kept if item.code == "E0601")
    assert (cpap.allowed_cents, cpap.modifiers) == (70000, ("NU",))
    assert len(await rig.pricing.versions(TENANT, schedule)) == 1, "nothing changed: no version"
    payer = next(s for s in (await rig.pricing.schedules(TENANT))[0] if s.payer_id == "PAYER1")
    assert payer.source == "intake"
    # Removing the payer's lines leaves an empty newest version, not a deleted schedule.
    await rig.pricing.replace_intake_lines(TENANT, [IntakeLine(i.payer_id, i.line) for i in seen])
    assert [v.number for v in await rig.pricing.versions(TENANT, payer.id)] == [2, 1]
    assert {i.payer_id for i in await rig.pricing.intake_lines(TENANT)} == {""}


def test_the_share_takes_the_deductible_then_coinsurance_then_copay() -> None:
    inputs = ShareInputs(
        allowed_cents=100000,
        deductible_remaining_cents=20000,
        coinsurance_points=2000,
        copay_cents=1500,
        out_of_pocket_remaining_cents=None,
    )
    result = patient_share(inputs, ShareRule())
    assert (result.patient_cents, result.payer_cents) == (20000 + 16000 + 1500, 62500)
    assert [s.what for s in result.steps] == [
        "allowed",
        "deductible",
        "coinsurance",
        "copay",
        "patient",
        "payer",
    ]
    capped = patient_share(
        ShareInputs(100000, 20000, 2000, 1500, out_of_pocket_remaining_cents=10000), ShareRule()
    )
    assert capped.patient_cents == 10000
    only = patient_share(ShareInputs(100000, 20000, 2000, 1500), ShareRule(copay="only"))
    assert only.patient_cents == 1500
    # Half a cent rounds up, once.
    odd = patient_share(ShareInputs(1001, coinsurance_points=5000), ShareRule())
    assert odd.patient_cents == 501
    with pytest.raises(ValidationError):
        clean_share_rules({"copay": "sometimes"})
    with pytest.raises(ValidationError):
        clean_share_rules({"discount": True})


async def test_a_share_estimate_keeps_its_inputs_and_the_payers_rule() -> None:
    rig = Rig()
    await rig.schedule("PAYER1", [line("E0601", 80000, allowed_cents=50000)])
    rig.insured()
    result_id = uuid4()
    rig.coverage.results.append(
        EligibilityFacts(
            id=result_id,
            payer_id="PAYER1",
            active=True,
            checked_at=NOW,
            contact_id=CONTACT,
            copay_cents=2500,
            coinsurance_percent=20.0,
            deductible_remaining_cents=10000,
        )
    )
    rig.rules.rules["PAYER1"] = ShareRule(deductible=False, rule_set_id=uuid4(), rule_version=3)
    order_id = rig.order(OrderLine(uuid4(), "E0601"))
    estimate = await rig.pricing.estimate_share(TENANT, USER, contact_id=CONTACT, order_id=order_id)
    assert estimate.inputs.allowed_cents == 50000
    assert estimate.eligibility_result_id == result_id and estimate.payer_id == "PAYER1"
    assert estimate.rule.rule_version == 3
    # No deductible by the payer's rule: 20 % of 500.00, plus the 25.00 co-payment.
    assert estimate.result.patient_cents == 10000 + 2500
    assert (await rig.pricing.estimate(TENANT, estimate.id)) == estimate
    with pytest.raises(ValidationError, match="not this contact"):
        await rig.pricing.estimate_share(TENANT, USER, contact_id=uuid4(), order_id=order_id)
