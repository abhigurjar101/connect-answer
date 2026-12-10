"""The clearinghouse and remittances, with the local fake clearinghouse and the records in
memory: a released claim sent in a batch, acknowledged, paid by a remittance posted once
as ledger rows, a denial, an unmatched line matched by hand, a reversal after a void, a
payment typed from paper, a write-off, a secondary claim and a deposit. All names and
numbers are invented."""

from __future__ import annotations

from datetime import date
from uuid import UUID, uuid4

import pytest

from connect.integrations.clearinghouse.fake import FakeClearinghouse
from connect.integrations.ports import (
    Remittance,
    RemittanceAdjustment,
    RemittanceClaim,
    RemittanceLine,
)
from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.ports import PolicyFacts
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.application.remittance import ManualLine, RemittanceService
from connect.modules.billing.domain.claims import balance
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.billing.domain.remittance import Adjustment
from connect.modules.billing.domain.scrub import BranchIdentity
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
    KnownSendingFacts,
    MemoryClaimStore,
    MemoryPricingStore,
    MemoryRemittanceStore,
    RaisedItems,
)
from connect.platform.common.errors import ConflictError, ValidationError

CONTACT = uuid4()
NPI = "1234567893"
TODAY = NOW.date()


class Rig:
    def __init__(self, *, house: FakeClearinghouse | None = None) -> None:
        self.orders = KnownOrders()
        self.coverage = KnownCoverage()
        self.medical = KnownMedical()
        self.work = RaisedItems()
        self.claim_store = MemoryClaimStore()
        self.house = house or FakeClearinghouse()
        self.pricing = PricingService(
            MemoryPricingStore(), orders=self.orders, coverage=self.coverage, now=lambda: NOW
        )
        self.claims = ClaimService(
            self.claim_store,
            self.pricing,
            coverage=self.coverage,
            medical=self.medical,
            authorizations=KnownAuthorizations(),
            identities=KnownIdentities(
                BranchIdentity(uuid4(), "Main", NPI, True, "332B00000X", True, True)
            ),
            work=self.work,
            scrub_rules=KnownScrubRules(),
            electronic=True,
            now=lambda: NOW,
        )
        self.store = MemoryRemittanceStore()
        self.remittances = RemittanceService(
            self.store,
            self.claim_store,
            self.claims,
            clearinghouse=self.house,
            clearinghouse_name="fake",
            sending=KnownSendingFacts(),
            now=lambda: NOW,
        )

    async def claim(self, *, secondary: bool = False) -> tuple[UUID, UUID]:
        schedule = await self.pricing.add_schedule(TENANT, USER, name="Default")
        await self.pricing.add_version(TENANT, USER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])
        self.coverage.policies.append(
            PolicyFacts(uuid4(), CONTACT, "P", "PAYER1", True, member_id_given=True)
        )
        if secondary:
            self.coverage.policies.append(
                PolicyFacts(uuid4(), CONTACT, "S", "PAYER2", True, member_id_given=True)
            )
        item = OrderLine(uuid4(), "A7030")
        order = BillingOrder(
            uuid4(),
            TENANT,
            CONTACT,
            "ORD-1",
            "done",
            (item,),
            prescriber_name="Dr. Example",
            prescriber_npi=NPI,
            delivered_on=TODAY,
        )
        self.orders.orders[order.id] = order
        self.medical.diagnoses_by_order[order.id] = {item.id: ("G47.33",)}
        await self.claims.charge_order(TENANT, order.id, by=USER)
        claim = (await self.claims.create_claims(TENANT, order.id, by=USER))[0]
        assert (await self.claims.mark_ready(TENANT, USER, claim.id)).moved
        return order.id, claim.id


async def test_a_released_claim_is_sent_acknowledged_and_paid_once() -> None:
    rig = Rig()
    _order, claim_id = await rig.claim()
    assert await rig.remittances.send_released(TENANT) == 0, "nothing released yet"
    queued = await rig.claims.submit(TENANT, USER, claim_id, how="electronic")
    assert queued.claim.status == "ready" and queued.claim.queued_at is not None
    assert await rig.remittances.send_released(TENANT) == 1
    sent = await rig.claims.view(TENANT, claim_id)
    assert sent.claim.status == "submitted" and sent.claim.submitted_how == "electronic"
    assert rig.store.batches_kept[0].status == "sent"
    assert await rig.remittances.take_acknowledgements(TENANT) == 1
    accepted = await rig.claims.view(TENANT, claim_id)
    assert accepted.claim.status == "accepted" and accepted.claim.payer_claim_number
    assert await rig.remittances.fetch(TENANT) == 1
    paid = await rig.claims.view(TENANT, claim_id)
    # 40.00 billed: 32.00 allowed, 25.60 paid, 8.00 contractual, 6.40 to the patient.
    assert (paid.claim.status, paid.balance_cents) == ("paid", 0)
    kinds = sorted(r.kind for r in rig.claim_store.ledger)
    assert kinds.count("payer_payment") == 1 and kinds.count("contractual") == 1
    patient = [r for r in rig.claim_store.ledger if r.party == "patient"]
    assert balance(patient) == 640
    assert await rig.remittances.fetch(TENANT) == 0, "a remittance is posted once"
    history = [m.to_status for m in await rig.claims.history(TENANT, claim_id)]
    assert history == ["draft", "ready", "submitted", "accepted", "paid"]


async def test_a_claim_without_a_member_id_is_rejected_by_the_clearinghouse() -> None:
    rig = Rig()
    _order, claim_id = await rig.claim()
    rig.remittances._sending = KnownSendingFacts(member="")  # pyright: ignore[reportPrivateUsage]
    await rig.claims.submit(TENANT, USER, claim_id, how="electronic")
    await rig.remittances.send_released(TENANT)
    await rig.remittances.take_acknowledgements(TENANT)
    assert (await rig.claims.view(TENANT, claim_id)).claim.status == "rejected"
    assert rig.work.items[-1][0] == "billing_claim_rejected"
    acks = await rig.remittances.acknowledgements(TENANT, claim_id)
    assert acks[0].state == "rejected" and acks[0].codes


async def test_a_denial_a_write_off_and_closing() -> None:
    rig = Rig()
    _order, claim_id = await rig.claim()
    await rig.claims.submit(TENANT, USER, claim_id, how="paper")
    line = (await rig.claims.view(TENANT, claim_id)).lines[0]
    denied = await rig.remittances.post_manual(
        TENANT,
        USER,
        reference="EOB-1",
        payer_id="PAYER1",
        paid_on=TODAY,
        lines=[ManualLine(line.id, 0, (Adjustment("CO", "50", 4000),))],
    )
    assert denied.lines[0].status == "denied" and "CO-50" in denied.lines[0].message
    view = await rig.claims.view(TENANT, claim_id)
    assert view.claim.status == "denied" and view.balance_cents == 4000
    assert rig.work.items[-1][0] == "billing_claim_denied"
    with pytest.raises(ConflictError):
        await rig.remittances.post_manual(
            TENANT,
            USER,
            reference="EOB-1",
            payer_id="PAYER1",
            paid_on=TODAY,
            lines=[ManualLine(line.id, 10)],
        )
    with pytest.raises(ValidationError):
        await rig.claims.write_off(TENANT, USER, claim_id, 5000, reason="Too much")
    await rig.claims.write_off(TENANT, USER, claim_id, 4000, reason="Not worth an appeal")
    await rig.claims.move(TENANT, USER, claim_id, "closed", reason="Written off")


async def test_an_unmatched_line_waits_for_a_person() -> None:
    rig = Rig()
    _order, claim_id = await rig.claim()
    await rig.claims.submit(TENANT, USER, claim_id, how="portal")
    claim = (await rig.claims.view(TENANT, claim_id)).claim
    wrong = Remittance(
        reference="ERA-X",
        payer_id="PAYER1",
        paid_on=TODAY,
        total_cents=3000,
        claims=(
            RemittanceClaim(
                claim.number,
                "payment",
                (
                    RemittanceLine(
                        "A7030",
                        date(2026, 1, 1),
                        4000,
                        3000,
                        adjustments=(RemittanceAdjustment("CO", "45", 1000),),
                    ),
                ),
            ),
        ),
    )
    record = await rig.remittances.receive(TENANT, wrong, source="clearinghouse", by=None)
    again = await rig.remittances.receive(TENANT, wrong, source="clearinghouse", by=None)
    assert again.id == record.id
    view = await rig.remittances.post(TENANT, None, record.id)
    assert view.remittance.status == "partly_posted" and view.lines[0].status == "unmatched"
    assert rig.work.items[-1][0] == "billing_remittance_unmatched"
    line = (await rig.claims.view(TENANT, claim_id)).lines[0]
    await rig.remittances.match(TENANT, USER, record.id, view.lines[0].id, line.id)
    posted = await rig.remittances.post(TENANT, USER, record.id)
    assert posted.remittance.status == "posted"
    assert (await rig.claims.view(TENANT, claim_id)).claim.status == "paid"


async def test_a_paid_claim_voided_is_reversed_and_billed_again() -> None:
    rig = Rig()
    order_id, claim_id = await rig.claim()
    await rig.claims.submit(TENANT, USER, claim_id, how="electronic")
    await rig.remittances.send_released(TENANT)
    await rig.remittances.take_acknowledgements(TENANT)
    await rig.remittances.fetch(TENANT)
    _voided, notice = await rig.claims.void(TENANT, USER, claim_id, reason="Billed in error")
    assert notice is not None
    await rig.claims.submit(TENANT, USER, notice.claim.id, how="electronic")
    await rig.remittances.send_released(TENANT)
    await rig.remittances.take_acknowledgements(TENANT)
    assert await rig.remittances.fetch(TENANT) == 1
    reversals = [r for r in rig.claim_store.ledger if r.kind == "reversal"]
    assert reversals and all(r.reverses_id for r in reversals)
    patient = [r for r in rig.claim_store.ledger if r.party == "patient"]
    assert balance(patient) == 0, "the patient's share was reversed too"
    assert (await rig.claims.view(TENANT, claim_id)).balance_cents == 0
    assert all(c.status == "open" for c in rig.claim_store.charges_by_id.values())
    again = await rig.claims.create_claims(TENANT, order_id, by=USER)
    assert len(again) == 1 and (await rig.claims.view(TENANT, again[0].id)).balance_cents == 4000


async def test_a_secondary_claim_follows_the_primary_remittance() -> None:
    rig = Rig()
    _order, claim_id = await rig.claim(secondary=True)
    await rig.claims.submit(TENANT, USER, claim_id, how="electronic")
    await rig.remittances.send_released(TENANT)
    await rig.remittances.take_acknowledgements(TENANT)
    await rig.remittances.fetch(TENANT)
    secondaries = await rig.claim_store.secondaries(TENANT, claim_id)
    assert len(secondaries) == 1 and secondaries[0].payer_id == "PAYER2"
    view = await rig.claims.view(TENANT, secondaries[0].id)
    assert (view.claim.status, view.balance_cents) == ("draft", 640)


async def test_a_deposit_groups_posted_remittances_and_closes() -> None:
    rig = Rig()
    _order, claim_id = await rig.claim()
    await rig.claims.submit(TENANT, USER, claim_id, how="paper")
    line = (await rig.claims.view(TENANT, claim_id)).lines[0]
    posted = await rig.remittances.post_manual(
        TENANT,
        USER,
        reference="CHK-77",
        payer_id="PAYER1",
        paid_on=TODAY,
        lines=[ManualLine(line.id, 3000, (Adjustment("CO", "45", 1000),))],
    )
    deposit = await rig.remittances.add_deposit(TENANT, USER, deposited_on=TODAY, branch_id=None)
    with pytest.raises(ConflictError, match="empty"):
        await rig.remittances.close_deposit(TENANT, USER, deposit.id)
    view = await rig.remittances.put_in_deposit(TENANT, deposit.id, posted.remittance.id)
    assert view.total_cents == 3000
    with pytest.raises(ConflictError, match="already"):
        await rig.remittances.put_in_deposit(TENANT, deposit.id, posted.remittance.id)
    closed = await rig.remittances.close_deposit(TENANT, USER, deposit.id)
    assert closed.deposit.status == "closed"


async def test_a_saved_batch_changes_until_it_is_sent_and_sending_releases_its_claims() -> None:
    rig = Rig()
    _order, claim_id = await rig.claim()
    with pytest.raises(ValidationError):
        await rig.remittances.save_batch(TENANT, USER, claim_ids=[uuid4()])
    saved = await rig.remittances.save_batch(
        TENANT, USER, claim_ids=[claim_id], description="Monday claims"
    )
    assert saved.status == "draft" and saved.claim_ids == (claim_id,)
    assert saved.created_by == USER and saved.total_cents == 4000
    other = uuid4()
    assigned = await rig.remittances.assign_batch(TENANT, USER, saved.id, other)
    assert assigned.assigned_to == other
    changed = await rig.remittances.save_batch(
        TENANT, USER, claim_ids=[claim_id], description="Tuesday claims", batch_id=saved.id
    )
    assert changed.description == "Tuesday claims" and changed.number == saved.number
    sent, problems = await rig.remittances.send_batch(TENANT, USER, saved.id)
    assert problems == [] and sent.status == "released" and sent.submitted_by == USER
    queued = await rig.claims.view(TENANT, claim_id)
    assert queued.claim.queued_at is not None, "released for the clearinghouse"
    with pytest.raises(ConflictError):
        await rig.remittances.send_batch(TENANT, USER, saved.id)
    with pytest.raises(ConflictError):
        await rig.remittances.save_batch(TENANT, USER, claim_ids=[claim_id], batch_id=saved.id)
    assert await rig.remittances.send_released(TENANT) == 1


async def test_a_deposit_keeps_its_person_needed_date_and_cancel_order_flag() -> None:
    rig = Rig()
    person = uuid4()
    deposit = await rig.remittances.add_deposit(
        TENANT, USER, deposited_on=TODAY, branch_id=None, assigned_to=person, cancel_order=True
    )
    assert deposit.assigned_to == person and deposit.cancel_order
    view = await rig.remittances.change_deposit(
        TENANT, deposit.id, note="Bank run", assigned_to=None, needed_on=TODAY, cancel_order=False
    )
    assert view.deposit.note == "Bank run" and view.deposit.needed_on == TODAY
    assert view.deposit.assigned_to is None and not view.deposit.cancel_order
