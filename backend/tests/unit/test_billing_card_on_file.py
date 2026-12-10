"""A card on file (decision P22, changed 30 November 2026), with the local fake provider and
the records in memory: exact plan cents, the agreement before any card, the token alone
kept, one charge per key, refusals tried again then a person's, stops (by a person, or by
the patient on the link), receipts without clinical detail, refunds through the one refund
path, and nothing charged in Shadow. All names and numbers are invented."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.payments.fake import FakePayments
from connect.integrations.ports import CardToken, TokenCharge
from connect.modules.billing.application.card_on_file import (
    CARD_REMOVED,
    CHARGE_FAILED,
    PATIENT_STOPPED,
    CardOnFileService,
)
from connect.modules.billing.application.payments import PatientAccountService
from connect.modules.billing.domain.card_on_file import (
    MAX_TRIES,
    Agreement,
    AgreementIn,
    AgreementKind,
    Arrangement,
    CardCharge,
    ChargeAttempt,
    PayChoice,
    SavedCard,
    check_agreements,
    clean_token,
    receipt_text,
    split,
    stop_reason,
    stopped_text,
    wording_version,
)
from connect.modules.billing.domain.claims import Rental, add_months
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.payments import INTAKE_CASE, instalments
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    KnownOrders,
    MemoryClaimStore,
    MemoryPaymentStore,
    RaisedItems,
)
from connect.platform.common.errors import ConflictError, ValidationError

CONTACT = uuid4()
CASE = uuid4()
TODAY = NOW.date()


@dataclass
class MemoryCardStore:
    cards_by_id: dict[UUID, SavedCard] = field(default_factory=dict[UUID, SavedCard])
    agreements_by_id: dict[UUID, Agreement] = field(default_factory=dict[UUID, Agreement])
    arrangements_by_id: dict[UUID, Arrangement] = field(default_factory=dict[UUID, Arrangement])
    charges_by_id: dict[UUID, CardCharge] = field(default_factory=dict[UUID, CardCharge])
    tries: list[ChargeAttempt] = field(default_factory=list[ChargeAttempt])

    async def add_card(self, card: SavedCard) -> None:
        self.cards_by_id[card.id] = card

    async def get_card(self, tenant_id: UUID, card_id: UUID) -> SavedCard | None:
        return self.cards_by_id.get(card_id)

    async def save_card(self, card: SavedCard) -> None:
        self.cards_by_id[card.id] = card

    async def cards(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[SavedCard]:
        return [c for c in self.cards_by_id.values() if c.contact_id == contact_id]

    async def add_agreement(self, agreement: Agreement) -> None:
        self.agreements_by_id[agreement.id] = agreement

    async def agreements(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Agreement]:
        return [a for a in self.agreements_by_id.values() if a.contact_id == contact_id]

    async def revoke_agreement(self, tenant_id: UUID, agreement_id: UUID, at: datetime) -> None:
        found = self.agreements_by_id[agreement_id]
        self.agreements_by_id[agreement_id] = replace(found, revoked_at=at)

    async def arrangement_of(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> Arrangement | None:
        return next(
            (
                a
                for a in self.arrangements_by_id.values()
                if (a.record_type, a.record_id) == (record_type, record_id)
            ),
            None,
        )

    async def lock_arrangement(self, tenant_id: UUID, arrangement_id: UUID) -> Arrangement | None:
        return self.arrangements_by_id.get(arrangement_id)

    async def save_arrangement(self, arrangement: Arrangement) -> None:
        self.arrangements_by_id[arrangement.id] = arrangement

    async def arrangements(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Arrangement]:
        return [a for a in self.arrangements_by_id.values() if a.contact_id == contact_id]

    async def live_arrangements(self, tenant_id: UUID) -> builtins.list[Arrangement]:
        return [a for a in self.arrangements_by_id.values() if a.status == "active"]

    async def add_charges(self, charges: Sequence[CardCharge]) -> None:
        for charge in charges:
            self.charges_by_id[charge.id] = charge

    async def charges(self, tenant_id: UUID, arrangement_id: UUID) -> builtins.list[CardCharge]:
        order = {"full": 0, "instalment": 1, "after_setup": 2, "rental": 3}
        found = [c for c in self.charges_by_id.values() if c.arrangement_id == arrangement_id]
        return sorted(found, key=lambda c: (order[c.kind], c.number))

    async def lock_charge(self, tenant_id: UUID, charge_id: UUID) -> CardCharge | None:
        return self.charges_by_id.get(charge_id)

    async def save_charge(self, charge: CardCharge) -> None:
        self.charges_by_id[charge.id] = charge

    async def add_attempt(self, attempt: ChargeAttempt) -> None:
        self.tries.append(attempt)

    async def attempts(
        self, tenant_id: UUID, charge_ids: Sequence[UUID]
    ) -> builtins.list[ChargeAttempt]:
        return [t for t in self.tries if t.charge_id in charge_ids]


@dataclass
class Rules:
    shadow: bool = False

    async def may_charge(self, tenant_id: UUID) -> bool:
        return not self.shadow

    async def sender(self, tenant_id: UUID) -> tuple[str, str]:
        return ("Synthetic DME", "555-0100")


@dataclass
class SentReceipts:
    sent: list[tuple[UUID, str, str]] = field(default_factory=list[tuple[UUID, str, str]])

    async def send(
        self, tenant_id: UUID, contact_id: UUID, charge_id: UUID, text: str, *, key: str
    ) -> bool:
        self.sent.append((charge_id, text, key))
        return True


class Rig:
    def __init__(self, *, shadow: bool = False, provider: FakePayments | None = None) -> None:
        self.clock = NOW
        self.provider = provider or FakePayments()
        self.claim_store = MemoryClaimStore()
        self.payments = MemoryPaymentStore()
        self.work = RaisedItems()
        self.orders = KnownOrders()
        self.store = MemoryCardStore()
        self.receipts = SentReceipts()
        self.rules = Rules(shadow=shadow)
        self.account = PatientAccountService(
            self.payments,
            self.claim_store,
            provider=self.provider,
            provider_name="fake",
            work=self.work,
            now=lambda: self.clock,
        )
        self.cards = CardOnFileService(
            self.store,
            self.account,
            self.claim_store,
            cards=self.provider,
            provider_name="fake",
            rules=self.rules,
            orders=self.orders,
            receipts=self.receipts,
            work=self.work,
            now=lambda: self.clock,
        )
        self.item = uuid4()
        self.order = BillingOrder(
            uuid4(), TENANT, CONTACT, "ORD-1", "open", (OrderLine(self.item, "E0601"),)
        )
        self.orders.orders[self.order.id] = self.order

    def later(self, days: int) -> None:
        self.clock = self.clock + timedelta(days=days)

    async def start(
        self,
        choice: PayChoice,
        *,
        total: int = 24001,
        keep_card: bool = False,
        rental: int = 0,
        agreements: Sequence[AgreementIn] | None = None,
    ) -> Arrangement:
        kinds: list[AgreementKind] = []
        if choice in ("plan", "after_setup"):
            kinds.append(choice)
        if keep_card:
            kinds.append("rental")
        view = await self.cards.start(
            TENANT,
            contact_id=CONTACT,
            record_type=INTAKE_CASE,
            record_id=CASE,
            order_id=self.order.id,
            choice=choice,
            keep_card=keep_card,
            total_cents=total,
            count=3 if choice == "plan" else 1,
            rental_month_cents=rental,
            agreements=agreements if agreements is not None else [_agree(k) for k in kinds],
            description="Synthetic DME, order ORD-1",
            return_url="https://app.example.test/p",
        )
        return view.arrangement

    async def settled(self) -> Arrangement:
        view = await self.cards.settle(TENANT, INTAKE_CASE, CASE)
        assert view is not None
        return view.arrangement

    async def charges(self) -> list[CardCharge]:
        found = await self.store.arrangement_of(TENANT, INTAKE_CASE, CASE)
        assert found is not None
        return await self.store.charges(TENANT, found.id)


def _agree(kind: AgreementKind, text: str = "") -> AgreementIn:
    words = text or f"I agree to the {kind} charges. Synthetic wording."
    return AgreementIn(kind, words, wording_version(words), "Testa Exampleson", "198.51.100.7")


# ---- the sums and the rules --------------------------------------------------------------


def test_a_plan_splits_to_the_exact_cent_as_a_staff_plan_does() -> None:
    for total in (3, 100, 24000, 24001, 24002, 99999):
        parts = split(total, 3)
        assert sum(parts) == total and len(parts) == 3
        assert max(parts) - min(parts) <= 2
        staff = instalments(uuid4(), total, 3, TODAY, [uuid4() for _ in range(3)])
        assert tuple(i.amount_cents for i in staff) == parts
    assert split(24001, 3) == (8000, 8000, 8001)
    with pytest.raises(ValidationError):
        split(2, 3)


def test_an_agreement_is_needed_with_its_exact_words_and_a_typed_name() -> None:
    assert check_agreements("full", False, ()) == ()
    with pytest.raises(ValidationError, match="accept the agreement"):
        check_agreements("plan", False, ())
    with pytest.raises(ValidationError, match="accept the agreement"):
        check_agreements("full", True, (_agree("plan"),))
    changed = replace(_agree("plan"), text="Other words")
    with pytest.raises(ValidationError, match="changed"):
        check_agreements("plan", False, (changed,))
    with pytest.raises(ValidationError, match="full name"):
        check_agreements("plan", False, (replace(_agree("plan"), name=" x "),))


def test_only_a_token_is_kept_never_a_card_number() -> None:
    assert clean_token("tok_synthetic_1") == "tok_synthetic_1"
    for number in ("4111111111111111", "4111 1111 1111 1111", "4111-1111-1111-1111"):
        with pytest.raises(ValidationError, match="card number"):
            clean_token(number)


def test_a_receipt_names_no_product_diagnosis_or_insurer() -> None:
    text = receipt_text(
        practice="Synthetic DME",
        amount_cents=8000,
        on=TODAY,
        last4="4242",
        reference="FAKE-CHG-1",
        what="Payment 1 of 3 of your payment plan",
        callback_phone="555-0100",
    )
    assert "$80.00" in text and "4242" in text and "FAKE-CHG-1" in text
    for secret in ("cpap", "e0601", "apnea", "g47", "medicare", "insurance", "mask"):
        assert secret not in text.casefold()


# ---- through the service -----------------------------------------------------------------


async def test_no_agreement_means_no_card_page_and_nothing_kept() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match="accept the agreement"):
        await rig.start("plan", agreements=[])
    assert rig.store.arrangements_by_id == {} and rig.store.agreements_by_id == {}
    assert rig.provider._card_pages == {}  # pyright: ignore[reportPrivateUsage]


async def test_a_plan_saves_the_token_alone_charges_today_and_sends_a_receipt() -> None:
    rig = Rig()
    started = await rig.start("plan")
    assert started.status == "waiting_card" and started.url
    [agreement] = rig.store.agreements_by_id.values()
    assert agreement.kind == "plan" and agreement.name == "Testa Exampleson"
    assert agreement.version == wording_version(agreement.text) and agreement.ip
    arranged = await rig.settled()
    assert arranged.status == "active"
    [card] = rig.store.cards_by_id.values()
    assert (card.brand, card.last4, card.expiry) == ("Visa", "4242", "12/30")
    assert card.token.startswith("FAKE-TOKEN-") and not card.token.isdigit()
    charges = await rig.charges()
    assert [(c.number, c.amount_cents, c.status) for c in charges] == [
        (1, 8000, "paid"),
        (2, 8000, "scheduled"),
        (3, 8001, "scheduled"),
    ]
    assert [c.due_on for c in charges] == [TODAY, add_months(TODAY, 1), add_months(TODAY, 2)]
    # Recorded once, from the provider's own approval, as a card payment.
    payments, _total = await rig.account.payments(TENANT, contact_id=CONTACT)
    assert [(p.amount_cents, p.source, p.method) for p in payments] == [(8000, "provider", "card")]
    [(charge_id, text, key)] = rig.receipts.sent
    assert charge_id == charges[0].id and "Payment 1 of 3" in text and "E0601" not in text
    assert key == f"billing:card-receipt:{charges[0].id}"


async def test_the_job_charges_each_month_once_and_the_plan_completes() -> None:
    rig = Rig()
    await rig.start("plan")
    await rig.settled()
    assert await rig.cards.run_due(TENANT) == 0  # nothing more is due today
    rig.clock = datetime.combine(add_months(TODAY, 1), NOW.timetz())
    assert await rig.cards.run_due(TENANT) == 1
    assert await rig.cards.run_due(TENANT) == 0  # the same month is never charged twice
    rig.clock = datetime.combine(add_months(TODAY, 2), NOW.timetz())
    assert await rig.cards.run_due(TENANT) == 1
    assert [c.status for c in await rig.charges()] == ["paid", "paid", "paid"]
    [arranged] = rig.store.arrangements_by_id.values()
    assert arranged.status == "completed"
    payments, _total = await rig.account.payments(TENANT, contact_id=CONTACT)
    assert sum(p.amount_cents for p in payments) == 24001
    assert len({t.key for t in rig.store.tries}) == 3 and len(rig.receipts.sent) == 3


async def test_a_refused_charge_is_tried_again_then_given_to_a_person() -> None:
    rig = Rig(provider=FakePayments(declines=True))
    await rig.start("full", keep_card=True, rental=4500)
    await rig.settled()
    [charge] = await rig.charges()
    assert (charge.status, charge.tries) == ("retrying", 1)
    assert charge.next_try_on == TODAY + timedelta(days=3)
    assert await rig.cards.run_due(TENANT) == 0  # not before its day
    rig.later(3)
    assert await rig.cards.run_due(TENANT) == 1
    rig.later(4)
    assert await rig.cards.run_due(TENANT) == 1
    [charge] = await rig.charges()
    assert (charge.status, charge.tries) == ("needs_person", MAX_TRIES)
    assert [kind for kind, _type, _id in rig.work.items] == [CHARGE_FAILED]
    rig.later(10)
    assert await rig.cards.run_due(TENANT) == 0  # a person's now: never tried by itself
    # Each refusal was a new key; nothing was recorded as paid.
    assert len({t.key for t in rig.store.tries}) == MAX_TRIES
    assert all(t.outcome == "declined" for t in rig.store.tries)
    assert (await rig.account.payments(TENANT, contact_id=CONTACT))[1] == 0
    # A person charges it now, once the patient fixed the card.
    rig.provider.declines = False
    paid = await rig.cards.charge_now(TENANT, USER, charge.id)
    assert paid.status == "paid" and rig.store.tries[-1].by_user == USER


class LostAnswer(FakePayments):
    """Takes the charge but the answer is lost the first time."""

    lose: bool = True

    def charge_token(
        self, *, token: str, amount_cents: int, description: str, idempotency_key: str
    ) -> TokenCharge:
        done = super().charge_token(
            token=token,
            amount_cents=amount_cents,
            description=description,
            idempotency_key=idempotency_key,
        )
        if self.lose:
            self.lose = False
            return TokenCharge("unknown", code="no_answer")
        return done


async def test_an_unknown_answer_is_looked_up_by_the_same_key_and_never_charged_twice() -> None:
    provider = LostAnswer()
    rig = Rig(provider=provider)
    await rig.start("full", keep_card=True, rental=4500)
    await rig.settled()
    [charge] = await rig.charges()
    assert charge.status == "retrying" and charge.tries == 0  # not a refusal
    assert (await rig.account.payments(TENANT, contact_id=CONTACT))[1] == 0
    rig.later(1)
    assert await rig.cards.run_due(TENANT) == 1
    [charge] = await rig.charges()
    assert charge.status == "paid"
    first, second = rig.store.tries
    assert first.key == second.key and (first.outcome, second.outcome) == ("unknown", "approved")
    assert len(provider._charges) == 1  # pyright: ignore[reportPrivateUsage]
    assert (await rig.account.payments(TENANT, contact_id=CONTACT))[1] == 1


async def test_the_charge_after_setup_waits_for_delivery_and_the_rental_follows() -> None:
    rig = Rig()
    await rig.start("after_setup", total=15000, keep_card=True, rental=4500)
    await rig.settled()
    [charge] = await rig.charges()
    assert charge.kind == "after_setup" and charge.due_on is None
    rig.later(5)
    assert await rig.cards.run_due(TENANT) == 0
    delivered = TODAY + timedelta(days=5)
    rig.orders.orders[rig.order.id] = replace(rig.order, delivered_on=delivered)
    assert await rig.cards.run_due(TENANT) == 1
    [charge] = await rig.charges()
    assert (charge.status, charge.due_on) == ("paid", delivered)
    [arranged] = rig.store.arrangements_by_id.values()
    assert arranged.rental_next_on == add_months(delivered, 1)
    rig.clock = datetime.combine(add_months(delivered, 1), NOW.timetz())
    assert await rig.cards.run_due(TENANT) == 1
    rental = [c for c in await rig.charges() if c.kind == "rental"]
    assert [(c.number, c.amount_cents, c.status) for c in rental] == [(2, 4500, "paid")]
    assert await rig.cards.run_due(TENANT) == 0


async def test_the_rental_stops_when_the_equipment_is_returned() -> None:
    rig = Rig()
    await rig.start("full", keep_card=True, rental=4500)
    await rig.settled()
    rig.claim_store.rentals_by_id[uuid4()] = Rental(
        id=uuid4(),
        tenant_id=TENANT,
        order_id=rig.order.id,
        order_item_id=rig.item,
        contact_id=CONTACT,
        code="E0601",
        starts_on=TODAY,
        cap_months=13,
        created_at=NOW,
        updated_at=NOW,
        status="ended",
        end_reason="returned",
    )
    rig.clock = datetime.combine(add_months(TODAY, 1), NOW.timetz())
    assert await rig.cards.run_due(TENANT) == 0
    [arranged] = rig.store.arrangements_by_id.values()
    assert arranged.rental_status == "stopped" and "returned" in arranged.stop_reason
    assert arranged.status == "completed"  # today's payment was made; nothing else is due


async def test_a_withdrawn_agreement_stops_the_rest_and_is_kept_with_its_time() -> None:
    rig = Rig()
    started = await rig.start("plan", keep_card=True, rental=4500)
    await rig.settled()
    view = await rig.cards.stop(TENANT, USER, started.id, reason="revoked")
    assert view.arrangement.status == "stopped" and view.arrangement.rental_status == "stopped"
    assert [c.status for c in view.charges] == ["paid", "cancelled", "cancelled"]
    assert all(a.revoked_at is not None for a in rig.store.agreements_by_id.values())
    rig.clock = datetime.combine(add_months(TODAY, 3), NOW.timetz())
    assert await rig.cards.run_due(TENANT) == 0
    with pytest.raises(ConflictError):
        await rig.cards.stop(TENANT, USER, started.id, reason="staff")


async def test_a_removed_card_is_never_charged_and_a_person_is_told() -> None:
    rig = Rig()
    await rig.start("plan")
    await rig.settled()
    [card] = rig.store.cards_by_id.values()
    assert await rig.cards.remove_card(TENANT, USER, card.id) is True
    assert card.token in rig.provider.deleted
    assert rig.store.cards_by_id[card.id].status == "removed"
    assert [c.status for c in await rig.charges()] == ["paid", "cancelled", "cancelled"]
    assert [kind for kind, _type, _id in rig.work.items] == [CARD_REMOVED]
    second = (await rig.charges())[1]
    with pytest.raises(ConflictError):
        await rig.cards.charge_now(TENANT, USER, second.id)


async def test_nothing_charges_in_shadow() -> None:
    rig = Rig(shadow=True)
    with pytest.raises(ValidationError, match="not set up"):
        await rig.start("plan")
    rig.rules.shadow = False
    await rig.start("plan")
    rig.rules.shadow = True
    arranged = await rig.settled()
    assert arranged.status == "active"  # the card is saved, but nothing is charged
    assert [c.status for c in await rig.charges()] == ["scheduled"] * 3
    rig.later(40)
    assert await rig.cards.run_due(TENANT) == 0 and rig.store.tries == []


async def test_without_a_provider_that_keeps_cards_nothing_is_offered() -> None:
    rig = Rig()
    service = CardOnFileService(rig.store, rig.account, rig.claim_store, cards=None)
    assert not service.ready
    with pytest.raises(ValidationError, match="not set up"):
        await service.start(
            TENANT,
            contact_id=CONTACT,
            record_type=INTAKE_CASE,
            record_id=CASE,
            order_id=None,
            choice="plan",
            keep_card=False,
            total_cents=9000,
            count=3,
            rental_month_cents=0,
            agreements=[_agree("plan")],
            description="x",
            return_url="",
        )
    assert await service.run_due(TENANT) == 0


async def test_a_card_charge_is_refunded_through_the_one_refund_path() -> None:
    rig = Rig()
    await rig.start("full", keep_card=True, rental=4500)
    await rig.settled()
    [payment], _total = await rig.account.payments(TENANT, contact_id=CONTACT)
    refund = await rig.account.refund(
        TENANT, USER, payment.id, amount_cents=1000, reason="Billed twice by mistake"
    )
    assert refund.provider_ref.startswith("FAKE-RFD-")
    assert (await rig.account.payment(TENANT, payment.id)).refunded_cents == 1000


class OddProvider(FakePayments):
    """Answers with a whole card number where the token should be."""

    def saved_card(self, session_id: str) -> CardToken | None:
        return CardToken("4111111111111111", "Visa", "1111", 1, 2031)


async def test_a_provider_answer_with_a_card_number_is_refused() -> None:
    rig = Rig(provider=OddProvider())
    await rig.start("plan")
    with pytest.raises(ValidationError, match="card number"):
        await rig.settled()
    assert rig.store.cards_by_id == {}


# ---- the patient stops future charges from the link (decision P31) ----------------------


@dataclass
class KeptSummaries:
    """`WorkQueue` that keeps each item's summary and details too."""

    items: list[tuple[str, str, dict[str, str]]] = field(
        default_factory=list[tuple[str, str, dict[str, str]]]
    )

    async def raise_item(
        self,
        tenant_id: UUID,
        *,
        kind: str,
        record_type: str,
        record_id: UUID,
        summary: str,
        details: dict[str, str],
    ) -> None:
        self.items.append((kind, summary, details))


def _keep_summaries(rig: Rig) -> KeptSummaries:
    kept = KeptSummaries()
    rig.cards._work = kept  # pyright: ignore[reportPrivateUsage]
    return kept


async def test_the_patient_stops_a_plan_and_the_job_charges_nothing_after() -> None:
    rig = Rig()
    started = await rig.start("plan")
    await rig.settled()
    kept = _keep_summaries(rig)
    before = {
        a.id: (a.text, a.version, a.name, a.accepted_at)
        for a in rig.store.agreements_by_id.values()
    }
    view = await rig.cards.stop_by_patient(TENANT, INTAKE_CASE, CASE)
    assert view.arrangement.id == started.id and view.arrangement.status == "stopped"
    assert view.arrangement.stop_reason == "Stopped by the patient"
    assert [c.status for c in view.charges] == ["paid", "cancelled", "cancelled"]
    # Only the time of withdrawal is added to the agreement: its words stay as accepted.
    [agreement] = rig.store.agreements_by_id.values()
    assert agreement.revoked_at == NOW
    assert (agreement.text, agreement.version, agreement.name, agreement.accepted_at) == before[
        agreement.id
    ]
    # Nothing else used the card: it is removed at the provider, through the remove path.
    [card] = rig.store.cards_by_id.values()
    assert card.status == "removed" and card.token in rig.provider.deleted
    [(kind, summary, details)] = kept.items
    assert kind == PATIENT_STOPPED and summary.startswith("Patient stopped card charges")
    assert "remaining balance of $160.01" in summary and details["rental"] == "no"
    tries = len(rig.store.tries)
    for months in (1, 2, 3):
        rig.clock = datetime.combine(add_months(TODAY, months), NOW.timetz())
        assert await rig.cards.run_due(TENANT) == 0
    assert len(rig.store.tries) == tries
    with pytest.raises(ConflictError, match="no future card charges"):
        await rig.cards.stop_by_patient(TENANT, INTAKE_CASE, CASE)


async def test_the_patient_stops_a_rental_and_gets_a_plain_confirmation() -> None:
    rig = Rig()
    await rig.start("full", keep_card=True, rental=4500)
    await rig.settled()
    kept = _keep_summaries(rig)
    receipts = len(rig.receipts.sent)
    view = await rig.cards.stop_by_patient(TENANT, INTAKE_CASE, CASE)
    assert view.arrangement.rental_status == "stopped" and view.arrangement.status == "stopped"
    [(_kind, summary, details)] = kept.items
    assert "return of the equipment" in summary and details["rental"] == "yes"
    record_id, text, key = rig.receipts.sent[receipts]
    assert record_id == view.arrangement.id and key == f"billing:card-stopped:{record_id}"
    assert "stopped future charges to the card ending 4242" in text
    assert "returning the equipment" in text and "555-0100" in text
    for secret in ("cpap", "e0601", "apnea", "g47", "medicare", "insurance", "mask", "rental"):
        assert secret not in text.casefold()
    rig.clock = datetime.combine(add_months(TODAY, 2), NOW.timetz())
    assert await rig.cards.run_due(TENANT) == 0


async def test_a_card_another_active_arrangement_uses_is_kept() -> None:
    rig = Rig()
    started = await rig.start("plan")
    arranged = await rig.settled()
    other = replace(arranged, id=uuid4(), record_id=uuid4(), status="active")
    await rig.store.save_arrangement(other)
    await rig.cards.stop_by_patient(TENANT, INTAKE_CASE, CASE)
    [card] = rig.store.cards_by_id.values()
    assert card.status == "active" and rig.provider.deleted == set()
    assert rig.store.arrangements_by_id[other.id].status == "active"
    assert rig.store.arrangements_by_id[started.id].status == "stopped"


async def test_paid_in_full_or_finished_cannot_be_stopped_by_the_patient() -> None:
    rig = Rig()
    with pytest.raises(ConflictError):
        await rig.cards.stop_by_patient(TENANT, INTAKE_CASE, CASE)  # nothing set up
    await rig.start("after_setup", total=15000)
    await rig.settled()
    with pytest.raises(ConflictError, match="no future card charges"):
        await rig.cards.stop_by_patient(TENANT, INTAKE_CASE, CASE)
    # A person cannot give the patient's own reason.
    with pytest.raises(ValidationError):
        stop_reason("patient_revoked")


async def test_without_a_provider_the_stop_works_and_the_card_is_left_for_a_person() -> None:
    rig = Rig()
    await rig.start("plan")
    await rig.settled()
    rig.cards._cards = None  # pyright: ignore[reportPrivateUsage]
    view = await rig.cards.stop_by_patient(TENANT, INTAKE_CASE, CASE)
    assert view.arrangement.status == "stopped"
    [card] = rig.store.cards_by_id.values()
    assert card.status == "active" and rig.provider.deleted == set()


def test_the_stop_confirmation_names_no_clinical_detail() -> None:
    text = stopped_text(practice="", on=TODAY, last4="", rental=False)
    assert text.startswith("Your medical equipment provider: confirmation.")
    assert "remaining balance" in text and "card ending" not in text
