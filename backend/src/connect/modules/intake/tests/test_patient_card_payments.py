"""The patient link's ways to pay (decision P22, changed 30 November 2026; wireframe page
14): the three choices and the rental tick, the amounts, the agreement shown and sent back
before any card is saved, what was set up, and the old behaviour when no provider keeps
cards. Billing's side is a stand-in here. All data is invented."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from uuid import UUID

import pytest

from connect.modules.intake.application.patient import PatientDesk
from connect.modules.intake.domain.card_payments import (
    Accepted,
    AgreementKind,
    AgreementText,
    ArrangedCharge,
    CardArrangement,
    CardStart,
    agreement_text,
    plan_split,
)
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.paperwork import version_hash
from connect.modules.intake.tests.fakes import TENANT, USER, SimplePayments, World, all_at
from connect.platform.common.errors import ValidationError

CONSENT = Consent(text=True, phone="5550100142")
DOB = "03/04/1957"


@dataclass
class KeptCards:
    """Billing's card on file, as a stand-in: the card is saved once `settle` is asked."""

    on: bool = True
    started: list[CardStart] = field(default_factory=list[CardStart])
    kept: dict[UUID, CardArrangement] = field(default_factory=dict[UUID, CardArrangement])

    def ready(self) -> bool:
        return self.on

    async def arrangement(self, tenant_id: UUID, case_id: UUID) -> CardArrangement | None:
        return self.kept.get(case_id)

    async def start(self, start: CardStart) -> CardArrangement:
        self.started.append(start)
        made = CardArrangement(
            choice=start.choice,
            status="waiting_card",
            keep_card=start.keep_card,
            url="https://pay.example.test/save-card",
            rental_month_cents=start.rental_month_cents,
        )
        self.kept[start.case_id] = made
        return made

    async def settle(self, tenant_id: UUID, case_id: UUID) -> CardArrangement | None:
        found = self.kept.get(case_id)
        if found is None or found.status != "waiting_card":
            return found
        start = self.started[-1]
        amounts = plan_split(start.total_cents, start.count) if start.choice == "plan" else ()
        settled = replace(
            found,
            status="active",
            url="",
            brand="Visa",
            last4="4242",
            expiry="12/30",
            charges=tuple(
                ArrangedCharge("instalment", n, cents, None, "paid" if n == 1 else "scheduled")
                for n, cents in enumerate(amounts, start=1)
            ),
        )
        self.kept[case_id] = settled
        return settled

    async def stop(self, tenant_id: UUID, case_id: UUID) -> CardArrangement:
        found = self.kept[case_id]
        stopped = replace(
            found,
            status="stopped",
            rental_status="stopped" if found.rental_status == "active" else "none",
            stop_reason="Stopped by the patient",
            charges=tuple(
                c if c.status == "paid" else replace(c, status="cancelled") for c in found.charges
            ),
        )
        self.kept[case_id] = stopped
        return stopped


def _desk(world: World) -> PatientDesk:
    return PatientDesk(world.store, world.engine, now=lambda: world.clock, outside=world.outside)


async def _registered(world: World) -> Case:
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    await world.patients.save_consent(TENANT, case.patient_id, CONSENT)
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("retry", {}), by=USER)
    return world.case(case)


def _world(*, cards: bool = True) -> tuple[World, KeptCards]:
    world = World()
    world.outside = replace(world.outside, payments=SimplePayments(pays=False))
    kept = KeptCards(on=cards)
    world.store.cards = kept
    return world, kept


def _accepted(texts: tuple[AgreementText, ...], *kinds: AgreementKind) -> list[Accepted]:
    shown = {a.kind: a for a in texts}
    return [
        Accepted(kind, "", shown[kind].version, "Testa Exampleson", "198.51.100.7")
        for kind in kinds
    ]


def test_the_plan_adds_up_to_the_exact_share() -> None:
    for share in (3, 24000, 24001, 24002):
        parts = plan_split(share)
        assert len(parts) == 3 and sum(parts) == share
    assert plan_split(24001) == (8000, 8000, 8001)
    assert plan_split(2) == ()


def test_the_agreement_names_no_product_and_its_version_is_its_words() -> None:
    for kind in ("plan", "after_setup", "rental"):
        words = agreement_text(
            kind,
            practice="Sample Medical Supply",
            phone="555-0100",
            total_cents=24000,
            rental_month_cents=4500,
        )
        assert words.version == version_hash(words.text)
        for secret in ("cpap", "e0601", "apnea", "sample health plan"):
            assert secret not in words.text.casefold()
    plan = agreement_text("plan", practice="", phone="", total_cents=24001)
    assert "$80.00 today" in plan.text and "$80.01 in 2 months" in plan.text


async def test_without_a_provider_that_keeps_cards_the_page_is_as_before() -> None:
    world, kept = _world(cards=False)
    case = await _registered(world)
    _page, journey = await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    assert journey.payment.available and journey.payment.choices == ()
    assert journey.payment.agreements == () and journey.payment.arranged is None
    with pytest.raises(ValidationError, match="not set up"):
        await _desk(world).pay(TENANT, case.id, "register", birth_date=DOB, choice="plan")
    assert kept.started == []
    # Paying in full on the provider's page works as it did.
    _page, journey = await _desk(world).pay(TENANT, case.id, "register", birth_date=DOB)
    assert journey.payment.status == "pending" and journey.payment.url


async def test_the_three_ways_to_pay_are_shown_with_their_amounts_and_words() -> None:
    world, _kept = _world()
    case = await _registered(world)
    _page, journey = await _desk(world).verify(TENANT, case.id, "register", birth_date=DOB)
    payment = journey.payment
    assert payment.choices == ("full", "plan", "after_setup")
    assert payment.plan_cents == (8000, 8000, 8000) and sum(payment.plan_cents) == 24000
    assert [a.kind for a in payment.agreements] == ["plan", "after_setup"]
    assert payment.rental_month_cents is None  # no rental on this order: no tick


async def test_a_plan_needs_the_words_shown_then_saves_the_card_on_the_providers_page() -> None:
    world, kept = _world()
    case = await _registered(world)
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    stale = [Accepted("plan", "", "0" * 64, "Testa Exampleson")]
    with pytest.raises(ValidationError, match="changed"):
        await desk.pay(TENANT, case.id, "register", birth_date=DOB, choice="plan", accepted=stale)
    with pytest.raises(ValidationError, match="no monthly rental"):
        await desk.pay(TENANT, case.id, "register", birth_date=DOB, keep_card=True)
    assert kept.started == []
    shown = journey.payment.agreements[0]
    accepted = _accepted(journey.payment.agreements, "plan")
    _page, journey = await desk.pay(
        TENANT, case.id, "register", birth_date=DOB, choice="plan", accepted=accepted
    )
    [start] = kept.started
    assert (start.choice, start.total_cents, start.count) == ("plan", 24000, 3)
    assert start.contact_id == case.patient_id and start.order_id == case.order_id
    [agreed] = start.accepted
    # The words kept are the words the server showed, never the browser's.
    assert agreed.text == shown.text
    assert agreed.version == version_hash(agreed.text) and agreed.name == "Testa Exampleson"
    # Coming back from the provider's page: the card was saved and the plan set up.
    arranged = journey.payment.arranged
    assert arranged is not None and arranged.status == "active" and arranged.last4 == "4242"
    assert [c.amount_cents for c in arranged.charges] == [8000, 8000, 8000]
    assert next(s for s in journey.steps if s.key == "payment").state == "done"
    assert journey.payment.choices == ()  # nothing more to choose
    assert "The patient saved a card for the payment." in world.said(case)


async def test_an_order_with_a_rental_offers_the_card_on_file_for_the_month() -> None:
    world, kept = _world()
    case = await _registered(world)
    assert case.order_id is not None
    order = world.store.orders[case.order_id]
    first = replace(order.items[0], price_type="RENT")
    world.store.orders[order.id] = replace(order, items=(first, *order.items[1:]))
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    payment = journey.payment
    assert payment.rental_month_cents is not None and payment.rental_month_cents > 0
    assert [a.kind for a in payment.agreements] == ["plan", "after_setup", "rental"]
    accepted = _accepted(payment.agreements, "rental")
    await desk.pay(TENANT, case.id, "register", birth_date=DOB, keep_card=True, accepted=accepted)
    [start] = kept.started
    assert start.choice == "full" and start.keep_card
    assert start.rental_month_cents == payment.rental_month_cents


async def test_in_shadow_no_card_is_saved_for_later_charges() -> None:
    world, kept = _world()
    case = await _registered(world)
    world.set_settings(autonomy=all_at("automatic", scheduling_assistant="shadow"))
    desk = _desk(world)
    _page, journey = await desk.verify(TENANT, case.id, "register", birth_date=DOB)
    assert journey.payment.choices == ()
    with pytest.raises(ValidationError, match="not set up"):
        await desk.pay(TENANT, case.id, "register", birth_date=DOB, choice="after_setup")
    assert kept.started == []
