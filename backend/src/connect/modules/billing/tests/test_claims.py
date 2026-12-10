"""Charges and claims: a delivered order charged once, rentals month by month to the cap or
the end, the one claim path, the scrub, status moves by the table with history, void,
corrected and secondary claims, and every movement of money as ledger rows. All names and
numbers are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest

from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.ports import PolicyFacts
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.domain.claims import (
    LedgerRow,
    add_months,
    balance,
    npi_valid,
    rental_period,
)
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.billing.domain.scrub import AuthFacts, BranchIdentity
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    KnownAuthorizations,
    KnownCoverage,
    KnownIdentities,
    KnownMedical,
    KnownOrders,
    KnownScrubRules,
    MemoryClaimStore,
    MemoryPricingStore,
    RaisedItems,
)
from connect.platform.common.errors import ConflictError, ValidationError

CONTACT = uuid4()
GOOD_NPI = "1234567893"
TODAY = NOW.date()


class Rig:
    def __init__(self, *, now: datetime = NOW) -> None:
        self.clock = now
        self.orders = KnownOrders()
        self.coverage = KnownCoverage()
        self.medical = KnownMedical()
        self.auths = KnownAuthorizations()
        self.identities = KnownIdentities(
            BranchIdentity(
                branch_id=uuid4(),
                name="Main office",
                npi=GOOD_NPI,
                tax_id_given=True,
                taxonomy="332B00000X",
                address_whole=True,
                zip_nine=True,
            )
        )
        self.work = RaisedItems()
        self.rules = KnownScrubRules()
        self.store = MemoryClaimStore()
        self.pricing = PricingService(
            MemoryPricingStore(),
            orders=self.orders,
            coverage=self.coverage,
            now=lambda: self.clock,
        )
        self.claims = ClaimService(
            self.store,
            self.pricing,
            coverage=self.coverage,
            medical=self.medical,
            authorizations=self.auths,
            identities=self.identities,
            work=self.work,
            scrub_rules=self.rules,
            now=lambda: self.clock,
        )

    async def prices(self) -> None:
        schedule = await self.pricing.add_schedule(TENANT, USER, name="Default")
        await self.pricing.add_version(
            TENANT,
            USER,
            schedule.id,
            [
                FeeLine(uuid4(), "A7030", 4000),
                FeeLine(uuid4(), "E0601", 9000, price_type="RENT", modifiers=("RR",)),
                FeeLine(uuid4(), "K0001", 50000, authorization_required=True, max_units=1),
            ],
        )

    def policy(self, level: str = "P", payer: str = "PAYER1", member: bool = True) -> PolicyFacts:
        found = PolicyFacts(
            id=uuid4(),
            contact_id=CONTACT,
            level=level,
            payer_id=payer,
            active=True,
            member_id_given=member,
        )
        self.coverage.policies.append(found)
        return found

    def order(
        self, *items: OrderLine, delivered: date | None = TODAY, self_pay: bool = False
    ) -> BillingOrder:
        order = BillingOrder(
            id=uuid4(),
            tenant_id=TENANT,
            contact_id=CONTACT,
            number="ORD-1",
            status="done",
            items=items,
            self_pay=self_pay,
            prescriber_name="Dr. Example",
            prescriber_npi=GOOD_NPI,
            delivered_on=delivered,
        )
        self.orders.orders[order.id] = order
        self.medical.diagnoses_by_order[order.id] = {item.id: ("G47.33",) for item in items}
        return order

    def rows(self, **kw: object) -> list[LedgerRow]:
        return [r for r in self.store.ledger if all(getattr(r, k) == v for k, v in kw.items())]


def test_npi_check_digit_and_rental_periods() -> None:
    assert npi_valid(GOOD_NPI)
    assert not npi_valid("1234567890")
    assert not npi_valid("12345")
    assert rental_period(date(2026, 1, 31), 2) == (date(2026, 2, 28), date(2026, 3, 30))
    assert rental_period(date(2026, 1, 15), 1) == (date(2026, 1, 15), date(2026, 2, 14))
    assert add_months(date(2026, 11, 30), 3) == date(2027, 2, 28)


async def test_a_delivered_order_is_charged_once_and_claimed_once() -> None:
    rig = Rig()
    await rig.prices()
    rig.policy()
    order = rig.order(OrderLine(uuid4(), "A7030", quantity=2))
    run = await rig.claims.charge_order(TENANT, order.id, by=USER)
    assert [(c.amount_cents, c.party, c.status) for c in run.made] == [(8000, "insurance", "open")]
    again = await rig.claims.charge_order(TENANT, order.id, by=USER)
    assert again.made == () and again.skipped[0].reason == "already charged"
    made = await rig.claims.create_claims(TENANT, order.id, by=USER)
    assert len(made) == 1 and made[0].status == "draft" and made[0].payer_id == "PAYER1"
    assert made[0].diagnoses == ("G47.33",)
    view = await rig.claims.view(TENANT, made[0].id)
    assert view.balance_cents == 8000 and view.lines[0].diagnosis_pointers == (1,)
    assert await rig.claims.create_claims(TENANT, order.id, by=USER) == []
    charge = run.made[0]
    # Billing moved what insurance owes onto the claim: the charge's balance is unchanged.
    assert balance(rig.rows(charge_id=charge.id)) == 8000
    assert balance(rig.rows(charge_id=charge.id, claim_id=None)) == 0
    assert [m.to_status for m in await rig.claims.history(TENANT, made[0].id)] == ["draft"]


async def test_an_undelivered_order_and_a_missing_price_are_said_plainly() -> None:
    rig = Rig()
    await rig.prices()
    waiting = rig.order(OrderLine(uuid4(), "A7030"), delivered=None)
    with pytest.raises(ConflictError, match="not delivered"):
        await rig.claims.charge_order(TENANT, waiting.id, by=USER)
    unknown = rig.order(OrderLine(uuid4(), "E9999"))
    run = await rig.claims.charge_order(TENANT, unknown.id, by=USER)
    assert run.skipped[0].reason == "no price for E9999"
    assert rig.work.items[0][:2] == ("billing_no_price", "order")


async def test_self_pay_is_charged_to_the_patient_and_never_claimed() -> None:
    rig = Rig()
    await rig.prices()
    rig.policy()
    order = rig.order(OrderLine(uuid4(), "A7030"), self_pay=True)
    run = await rig.claims.charge_order(TENANT, order.id, by=USER)
    assert run.made[0].party == "patient"
    assert await rig.claims.create_claims(TENANT, order.id, by=USER) == []
    assert balance(rig.rows(party="patient")) == 4000


async def test_rentals_are_charged_month_by_month_to_the_cap_or_the_end() -> None:
    rig = Rig()
    await rig.prices()
    rig.policy()
    await rig.claims.save_settings(TENANT, USER, rental_cap_months=5, scrub_checks={})
    rental_item = OrderLine(uuid4(), "E0601", price_type="RENT")
    order = rig.order(rental_item, delivered=date(2026, 8, 10))
    run = await rig.claims.charge_order(TENANT, order.id, by=USER)
    # August, September, October and November have started by 26 November.
    assert [(c.rental_month, c.service_from, c.service_to) for c in run.made] == [
        (1, date(2026, 8, 10), date(2026, 9, 9)),
        (2, date(2026, 9, 10), date(2026, 10, 9)),
        (3, date(2026, 10, 10), date(2026, 11, 9)),
        (4, date(2026, 11, 10), date(2026, 12, 9)),
    ]
    assert run.made[0].modifiers == ("RR",)
    claims = await rig.claims.create_claims(TENANT, order.id, by=USER)
    assert len(claims) == 4, "one claim per service period"
    rig.clock = NOW + timedelta(days=20)
    assert await rig.claims.raise_rental_charges(TENANT) == 1
    rental = next(iter(rig.store.rentals_by_id.values()))
    assert (rental.months_charged, rental.status) == (5, "capped")
    assert len(rig.store.claims_by_id) == 5, "the job bills the new month on a draft claim"
    rig.clock = NOW + timedelta(days=60)
    assert await rig.claims.raise_rental_charges(TENANT) == 0


async def test_an_ended_rental_stops_charging() -> None:
    rig = Rig()
    await rig.prices()
    rental_item = OrderLine(uuid4(), "E0601", price_type="RENT")
    order = rig.order(rental_item, delivered=date(2026, 11, 1))
    await rig.claims.charge_order(TENANT, order.id, by=USER)
    rental = next(iter(rig.store.rentals_by_id.values()))
    with pytest.raises(ValidationError):
        await rig.claims.end_rental(TENANT, USER, rental.id, ends_on=TODAY, reason="")
    await rig.claims.end_rental(TENANT, USER, rental.id, ends_on=TODAY, reason="Picked up")
    rig.clock = NOW + timedelta(days=40)
    assert await rig.claims.raise_rental_charges(TENANT) == 0


async def test_the_scrub_blocks_errors_reports_every_line_and_lets_warnings_pass() -> None:
    rig = Rig()
    await rig.prices()
    rig.policy(member=False)
    rig.identities.found = replace(rig.identities.found, npi="1234567890")  # pyright: ignore[reportArgumentType]
    first, second = OrderLine(uuid4(), "A7030"), OrderLine(uuid4(), "K0001", quantity=2)
    order = rig.order(first, second)
    rig.medical.diagnoses_by_order[order.id] = {}
    await rig.claims.charge_order(TENANT, order.id, by=USER)
    claim = (await rig.claims.create_claims(TENANT, order.id, by=USER))[0]
    result = await rig.claims.mark_ready(TENANT, USER, claim.id)
    assert result.moved is False and result.view.claim.status == "draft"
    keys = {(f.key, f.line) for f in result.findings}
    assert ("subscriber_id_present", None) in keys
    assert ("billing_npi_valid", None) in keys
    assert ("diagnosis_present", None) in keys
    assert {("diagnosis_pointer", 1), ("diagnosis_pointer", 2)} <= keys
    assert ("authorization_valid", 2) in keys
    assert ("max_units", 2) in keys
    max_units = next(f for f in result.findings if f.key == "max_units")
    assert max_units.severity == "warning"
    assert result.view.claim.findings == result.findings, "kept with the claim"


async def test_a_clean_claim_is_made_ready_sent_and_moved_by_the_table() -> None:
    rig = Rig()
    await rig.prices()
    rig.policy()
    item = OrderLine(uuid4(), "K0001")
    order = rig.order(item)
    auth = AuthFacts(uuid4(), "AUTH-1", "approved", remaining={"K0001": 1})
    rig.auths.auths.append(auth)
    await rig.claims.charge_order(TENANT, order.id, by=USER)
    claim = (await rig.claims.create_claims(TENANT, order.id, by=USER))[0]
    assert (await rig.claims.view(TENANT, claim.id)).lines[0].authorization_number == "AUTH-1"
    with pytest.raises(ConflictError):
        await rig.claims.move(TENANT, USER, claim.id, "submitted")
    result = await rig.claims.mark_ready(TENANT, USER, claim.id)
    assert result.moved, result.findings
    with pytest.raises(ValidationError, match="clearinghouse"):
        await rig.claims.submit(TENANT, USER, claim.id, how="electronic")
    sent = await rig.claims.submit(TENANT, USER, claim.id, how="paper")
    assert sent.claim.status == "submitted" and sent.lines[0].units_used
    assert rig.auths.used == [(auth.id, "K0001", 1)]
    await rig.claims.move(TENANT, USER, claim.id, "rejected", reason="Missing modifier")
    assert rig.work.items[-1][:2] == ("billing_claim_rejected", "billing_claim")
    await rig.claims.move(TENANT, USER, claim.id, "draft", reason="Fixing it")
    history = [m.to_status for m in await rig.claims.history(TENANT, claim.id)]
    assert history == ["draft", "ready", "submitted", "rejected", "draft"]


async def test_a_payer_rule_switches_a_check_off() -> None:
    rig = Rig()
    await rig.prices()
    rig.policy(member=False)
    order = rig.order(OrderLine(uuid4(), "A7030"))
    await rig.claims.charge_order(TENANT, order.id, by=USER)
    claim = (await rig.claims.create_claims(TENANT, order.id, by=USER))[0]
    assert not (await rig.claims.mark_ready(TENANT, USER, claim.id)).moved
    rig.rules.bodies["PAYER1"] = {"checks": {"subscriber_id_present": "off"}}
    assert (await rig.claims.mark_ready(TENANT, USER, claim.id)).moved


async def test_voiding_before_and_after_sending() -> None:
    rig = Rig()
    await rig.prices()
    rig.policy()
    order = rig.order(OrderLine(uuid4(), "A7030"))
    await rig.claims.charge_order(TENANT, order.id, by=USER)
    claim = (await rig.claims.create_claims(TENANT, order.id, by=USER))[0]
    voided, notice = await rig.claims.void(TENANT, USER, claim.id, reason="Wrong payer")
    assert voided.claim.status == "void" and notice is None and voided.balance_cents == 0
    assert all(c.status == "open" for c in rig.store.charges_by_id.values())
    again = (await rig.claims.create_claims(TENANT, order.id, by=USER))[0]
    await rig.claims.mark_ready(TENANT, USER, again.id)
    await rig.claims.submit(TENANT, USER, again.id, how="portal")
    await rig.claims.move(TENANT, USER, again.id, "accepted")
    voided, notice = await rig.claims.void(TENANT, USER, again.id, reason="Sent twice")
    assert voided.claim.status == "void"
    assert notice is not None and notice.claim.frequency == "void"
    assert notice.claim.original_claim_id == again.id and notice.claim.status == "ready"
    assert notice.balance_cents == 0


async def test_a_corrected_claim_replaces_the_original_and_takes_its_balance() -> None:
    rig = Rig()
    await rig.prices()
    rig.policy()
    order = rig.order(OrderLine(uuid4(), "A7030"))
    await rig.claims.charge_order(TENANT, order.id, by=USER)
    claim = (await rig.claims.create_claims(TENANT, order.id, by=USER))[0]
    await rig.claims.mark_ready(TENANT, USER, claim.id)
    await rig.claims.submit(TENANT, USER, claim.id, how="paper")
    await rig.claims.move(TENANT, USER, claim.id, "accepted")
    await rig.claims.move(TENANT, USER, claim.id, "paid")
    with pytest.raises(ConflictError, match="balance"):
        await rig.claims.move(TENANT, USER, claim.id, "closed", reason="Paid")
    with pytest.raises(ValidationError):
        await rig.claims.correct(TENANT, USER, claim.id, reason="")
    corrected = await rig.claims.correct(TENANT, USER, claim.id, reason="Wrong units")
    assert corrected.claim.frequency == "corrected" and corrected.claim.status == "draft"
    assert corrected.claim.original_claim_id == claim.id
    assert corrected.balance_cents == 4000
    original = await rig.claims.view(TENANT, claim.id)
    assert original.claim.status == "corrected" and original.balance_cents == 0


async def test_a_secondary_claim_follows_a_paid_primary() -> None:
    rig = Rig()
    await rig.prices()
    rig.policy()
    rig.policy(level="S", payer="PAYER2")
    order = rig.order(OrderLine(uuid4(), "A7030"))
    charge = (await rig.claims.charge_order(TENANT, order.id, by=USER)).made[0]
    claim = (await rig.claims.create_claims(TENANT, order.id, by=USER))[0]
    with pytest.raises(ConflictError, match="paid"):
        await rig.claims.create_secondary(TENANT, USER, claim.id)
    # The payer's answer (step 3 posts it): 30.00 paid, 10.00 left to the patient.
    posting = uuid4()
    line_id = (await rig.claims.view(TENANT, claim.id)).lines[0].id
    for kind, party, amount, claim_id in (
        ("payer_payment", "insurance", -3000, claim.id),
        ("patient_share", "insurance", -1000, claim.id),
        ("patient_share", "patient", 1000, None),
    ):
        rig.store.ledger.append(
            LedgerRow(
                id=uuid4(),
                tenant_id=TENANT,
                posting_id=posting,
                at=NOW,
                kind=kind,  # pyright: ignore[reportArgumentType]
                party=party,  # pyright: ignore[reportArgumentType]
                contact_id=CONTACT,
                charge_id=charge.id,
                amount_cents=amount,
                claim_id=claim_id,
                claim_line_id=line_id if claim_id else None,
            )
        )
    rig.store.claims_by_id[claim.id] = replace(claim, status="paid")
    secondary = await rig.claims.create_secondary(TENANT, USER, claim.id)
    assert (secondary.claim.level, secondary.claim.payer_id) == ("S", "PAYER2")
    assert secondary.claim.primary_claim_id == claim.id and secondary.balance_cents == 1000
    assert balance(rig.rows(party="patient")) == 0
    with pytest.raises(ConflictError, match="already"):
        await rig.claims.create_secondary(TENANT, USER, claim.id)
    await rig.claims.move(TENANT, USER, claim.id, "closed", reason="Paid in full")
