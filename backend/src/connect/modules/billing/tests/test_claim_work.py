"""Working claims: holds stop sending and are released by a person or by themselves, notes
with comment threads, appeal records, assignment, the work list and its buckets, bulk
updates, changing the payer, moving a balance by hand, write-offs a second person approves,
and paper claim forms with their print history. All names and numbers are invented."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.billing.application.claim_work import ClaimWorkService
from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.domain.claim_work import AppealItem, ClaimWorkDetails, WorkFilter
from connect.modules.billing.domain.claims import balance
from connect.modules.billing.domain.orders import OrderLine
from connect.modules.billing.infrastructure.pdf import PdfPrinter
from connect.modules.billing.tests.fakes import NOW, TENANT, USER
from connect.modules.billing.tests.test_claims import TODAY, Rig
from connect.modules.billing.tests.work_fakes import (
    KeptDocuments,
    KnownFormFacts,
    KnownMembers,
    KnownPayers,
    MemoryWorkStore,
)
from connect.platform.common.errors import ConflictError, ValidationError

SECOND = UUID("44444444-4444-4444-8444-444444444444")


class WorkRig(Rig):
    def __init__(self) -> None:
        super().__init__()
        self.work_store = MemoryWorkStore(self.store)
        self.claims = ClaimService(
            self.store,
            self.pricing,
            coverage=self.coverage,
            medical=self.medical,
            authorizations=self.auths,
            identities=self.identities,
            work=self.work,
            scrub_rules=self.rules,
            holds=self.work_store,
            now=lambda: self.clock,
        )
        self.priced = False
        self.documents = KeptDocuments()
        self.members = KnownMembers({USER, SECOND})
        self.service = ClaimWorkService(
            self.work_store,
            self.claims,
            files=self.documents,
            printer=PdfPrinter(),
            form_facts=KnownFormFacts(),
            payers=KnownPayers(90),
            members=self.members,
            now=lambda: self.clock,
        )

    async def claim(self, *, sent: bool = False) -> UUID:
        if not self.priced:
            await self.prices()
            self.priced = True
        if not self.coverage.policies:
            self.policy()
        order = self.order(OrderLine(uuid4(), "A7030"))
        await self.claims.charge_order(TENANT, order.id, by=USER)
        claim = (await self.claims.create_claims(TENANT, order.id, by=USER))[0]
        if sent:
            assert (await self.claims.mark_ready(TENANT, USER, claim.id)).moved
            await self.claims.submit(TENANT, USER, claim.id, how="paper")
            await self.claims.move(TENANT, USER, claim.id, "accepted")
        return claim.id


async def test_a_hold_stops_sending_until_a_person_releases_it() -> None:
    rig = WorkRig()
    claim_id = await rig.claim()
    assert (await rig.claims.mark_ready(TENANT, USER, claim_id)).moved
    with pytest.raises(ValidationError, match="reason"):
        await rig.service.place_hold(TENANT, USER, claim_id, "manual")
    hold = await rig.service.place_hold(TENANT, USER, claim_id, "manual", reason="Check the notes")
    with pytest.raises(ConflictError):
        await rig.service.place_hold(TENANT, USER, claim_id, "manual", reason="Again")
    with pytest.raises(ConflictError, match="on hold"):
        await rig.claims.submit(TENANT, USER, claim_id, how="paper")
    await rig.service.release_hold(TENANT, USER, hold.id, reason="Checked")
    sent = await rig.claims.submit(TENANT, USER, claim_id, how="paper")
    assert sent.claim.status == "submitted"
    view = await rig.service.overview(TENANT, claim_id)
    assert not view.holds[0].active and view.holds[0].release_reason == "Checked"


async def test_a_span_date_hold_releases_itself_on_its_day() -> None:
    rig = WorkRig()
    claim_id = await rig.claim()
    with pytest.raises(ValidationError, match="after today"):
        await rig.service.place_hold(TENANT, USER, claim_id, "span_date", until=TODAY)
    await rig.service.place_hold(
        TENANT, USER, claim_id, "span_date", until=TODAY + timedelta(days=3)
    )
    assert await rig.service.release_span_holds(TENANT) == 0
    rig.clock = NOW + timedelta(days=3)
    assert await rig.service.release_span_holds(TENANT) == 1
    assert not any(h.active for h in await rig.work_store.holds(TENANT, claim_id))


async def test_assigning_releases_the_unassigned_hold_and_only_members_are_assigned() -> None:
    rig = WorkRig()
    claim_id = await rig.claim()
    await rig.service.place_hold(TENANT, None, claim_id, "unassigned", by_module="billing")
    with pytest.raises(ValidationError):
        await rig.service.assign(TENANT, USER, claim_id, uuid4())
    assigned = await rig.service.assign(TENANT, USER, claim_id, SECOND)
    assert assigned is not None and assigned.assigned_to == SECOND
    assert not any(h.active for h in await rig.work_store.holds(TENANT, claim_id))
    assert await rig.service.assign(TENANT, USER, claim_id, None) is None


async def test_notes_take_comments_until_closed_and_follow_ups_fill_a_bucket() -> None:
    rig = WorkRig()
    claim_id = await rig.claim()
    note = await rig.service.add_note(
        TENANT, USER, claim_id, text="Call the payer", follow_up_on=TODAY + timedelta(days=1)
    )
    note = await rig.service.comment(TENANT, SECOND, note.id, text="Left a message")
    assert [c.text for c in note.comments] == ["Left a message"]
    buckets = {b.bucket: b.count for b in await rig.service.buckets(TENANT)}
    assert buckets["follow_up"] == 0 and buckets["draft"] == 1 and buckets["unassigned"] == 1
    rig.clock = NOW + timedelta(days=1)
    rows, total = await rig.service.work_list(TENANT, WorkFilter(bucket="follow_up"))
    assert total == 1 and rows[0].claim_id == claim_id and rows[0].balance_cents == 4000
    await rig.service.close_note(TENANT, USER, note.id)
    with pytest.raises(ConflictError, match="closed"):
        await rig.service.comment(TENANT, USER, note.id, text="More")
    assert (await rig.service.work_list(TENANT, WorkFilter(bucket="follow_up")))[1] == 0


async def test_an_appeal_is_due_from_the_payers_days_and_sending_it_appeals_the_claim() -> None:
    rig = WorkRig()
    claim_id = await rig.claim(sent=True)
    await rig.claims.move(TENANT, USER, claim_id, "denied", reason="Not covered")
    line = (await rig.claims.view(TENANT, claim_id)).lines[0]
    appeal = await rig.service.open_appeal(
        TENANT,
        USER,
        claim_id,
        kind="appeal",
        level=1,
        reason="Medically needed",
        items=[AppealItem(line.id, 4000)],
    )
    assert appeal.due_on == TODAY + timedelta(days=90) and appeal.disputed_cents == 4000
    with pytest.raises(ConflictError):
        await rig.service.move_appeal(TENANT, USER, appeal.id, "won")
    await rig.service.move_appeal(TENANT, USER, appeal.id, "sent")
    assert (await rig.claims.view(TENANT, claim_id)).claim.status == "appealed"
    decided = await rig.service.move_appeal(
        TENANT, USER, appeal.id, "partly_won", outcome="Half paid", recovered_cents=2000
    )
    assert decided.decided_on == TODAY and decided.recovered_cents == 2000


async def test_bulk_updates_report_each_claim_on_its_own() -> None:
    rig = WorkRig()
    first = await rig.claim()
    second = await rig.claim()
    results = await rig.service.bulk(
        TENANT, USER, [first, second], "hold", hold_kind="manual", reason="Audit"
    )
    assert all(r.done for r in results)
    again = await rig.service.bulk(
        TENANT, USER, [first, second], "hold", hold_kind="manual", reason="Audit"
    )
    assert not any(r.done for r in again) and again[0].message
    released = await rig.service.bulk(TENANT, USER, [first], "release", reason="Done")
    assert released[0].done
    held = {b.bucket: b.count for b in await rig.service.buckets(TENANT)}
    assert held["held"] == 1
    assigned = await rig.service.bulk(TENANT, USER, [first, second], "assign", assign_to=SECOND)
    assert all(r.done for r in assigned)
    mine, total = await rig.service.work_list(TENANT, WorkFilter(assigned_to=SECOND))
    assert total == 2 and {r.claim_id for r in mine} == {first, second}


async def test_moving_a_balance_to_the_patient_and_back_sums_to_zero() -> None:
    rig = WorkRig()
    claim_id = await rig.claim(sent=True)
    with pytest.raises(ValidationError):
        await rig.service.transfer(TENANT, USER, claim_id, "to_patient", 5000, reason="Too much")
    view = await rig.service.transfer(
        TENANT, USER, claim_id, "to_patient", 1500, reason="Deductible"
    )
    assert view.balance_cents == 2500
    assert balance(rig.rows(party="patient")) == 1500
    moved = rig.rows(kind="transfer")
    assert sum(r.amount_cents for r in moved) == 0
    view = await rig.service.transfer(
        TENANT, USER, claim_id, "to_insurance", 500, reason="Billed in error"
    )
    assert view.balance_cents == 3000 and balance(rig.rows(party="patient")) == 1000
    notes = await rig.work_store.notes(TENANT, claim_id)
    assert any(n.text.startswith("Moved $5.00 back to the payer") for n in notes)
    assert all(n.status == "closed" for n in notes), "a note the system writes is closed"


async def test_changing_the_payer_of_a_draft_and_of_a_sent_claim() -> None:
    rig = WorkRig()
    claim_id = await rig.claim()
    other = rig.policy(level="P", payer="PAYER2")
    view = await rig.service.change_payer(TENANT, USER, claim_id, other.id, reason="New plan")
    assert view.claim.id == claim_id and view.claim.payer_id == "PAYER2"
    sent = await rig.claim(sent=True)
    third = rig.policy(level="P", payer="PAYER3")
    after = await rig.service.change_payer(TENANT, USER, sent, third.id, reason="Wrong plan")
    assert after.claim.id != sent and after.claim.status == "draft"
    assert after.claim.payer_id == "PAYER3" and after.balance_cents == 4000
    assert (await rig.claims.view(TENANT, sent)).claim.status == "void"


async def test_write_offs_need_a_second_person_and_never_take_more_than_owed() -> None:
    rig = WorkRig()
    claim_id = await rig.claim(sent=True)
    await rig.claims.move(TENANT, USER, claim_id, "denied", reason="Not covered")
    await rig.service.save_settings(
        TENANT,
        USER,
        small_balance_cents=5000,
        small_balance_days=0,
        print_offset_x=0,
        print_offset_y=0,
        reminders_on=False,
        reminder_days=[15, 30],
        reminder_minimum_cents=500,
    )
    found = await rig.service.write_off_candidates(TENANT)
    assert [(c.claim_id, c.owed_cents) for c in found] == [(claim_id, 4000)]
    batch = await rig.service.propose_write_offs(TENANT, USER, items=found, reason="Small balance")
    assert batch.status == "proposed" and batch.total_cents == 4000
    assert await rig.service.write_off_candidates(TENANT) == [], "already waiting for a decision"
    assert (await rig.claims.view(TENANT, claim_id)).balance_cents == 4000, "nothing yet"
    with pytest.raises(ConflictError, match="second person"):
        await rig.service.decide_write_offs(TENANT, USER, batch.id, approve=True)
    # Part of it is paid meanwhile: approval writes off only what is still owed.
    await rig.claims.write_off(TENANT, USER, claim_id, 1000, reason="Courtesy")
    decided = await rig.service.decide_write_offs(TENANT, SECOND, batch.id, approve=True)
    assert decided.status == "approved" and decided.posted_cents == 3000
    assert (await rig.claims.view(TENANT, claim_id)).balance_cents == 0
    with pytest.raises(ConflictError):
        await rig.service.decide_write_offs(TENANT, SECOND, batch.id, approve=True)


async def test_a_cms1500_print_is_kept_with_its_history_and_a_reprint_needs_a_reason() -> None:
    rig = WorkRig()
    claim_id = await rig.claim()
    await rig.service.place_hold(TENANT, USER, claim_id, "reprint")
    first = await rig.service.print_claim(TENANT, USER, claim_id, data_only=False)
    assert (first.form, first.number, first.pages) == ("cms1500", 1, 1)
    owner, owner_id, title, data = rig.documents.kept[-1]
    assert owner == "billing_claim" and owner_id == claim_id and data.startswith(b"%PDF-1.4")
    assert "CMS-1500" in title
    assert not any(h.active for h in await rig.work_store.holds(TENANT, claim_id))
    with pytest.raises(ValidationError, match="reason"):
        await rig.service.print_claim(TENANT, USER, claim_id, data_only=True)
    again = await rig.service.print_claim(
        TENANT, USER, claim_id, data_only=True, reason="Printer jammed"
    )
    assert again.number == 2 and again.data_only
    assert [p.number for p in await rig.service.prints(TENANT, claim_id)] == [2, 1]


async def test_a_payer_that_takes_the_ub04_gets_one_with_its_type_of_bill() -> None:
    rig = WorkRig()
    claim_id = await rig.claim()
    with pytest.raises(ValidationError):
        await rig.service.save_payer_form(TENANT, USER, "PAYER1", form="ub04", type_of_bill="")
    await rig.service.save_payer_form(TENANT, USER, "PAYER1", form="ub04", type_of_bill="0331")
    printed = await rig.service.print_claim(TENANT, USER, claim_id, data_only=False)
    assert printed.form == "ub04"
    assert (await rig.service.overview(TENANT, claim_id)).form == "ub04"


async def test_claim_details_are_kept_checked_and_feed_the_follow_up_and_lop_lists() -> None:
    rig = WorkRig()
    claim_id = await rig.claim()
    other = await rig.claim()
    blank = await rig.service.details(TENANT, claim_id)
    assert not blank.lop and blank.audit_status == "" and blank.updated_by is None
    with pytest.raises(ValidationError, match="delay reason"):
        await rig.service.save_details(
            TENANT, USER, claim_id, ClaimWorkDetails(claim_id, TENANT, NOW, delay_reason="99")
        )
    with pytest.raises(ValidationError, match="box 24Ia"):
        await rig.service.save_details(
            TENANT, USER, claim_id, ClaimWorkDetails(claim_id, TENANT, NOW, box_24ia="ABC")
        )
    saved = await rig.service.save_details(
        TENANT,
        USER,
        claim_id,
        ClaimWorkDetails(
            other,  # the claim in the path wins
            TENANT,
            NOW,
            date_needed=TODAY + timedelta(days=2),
            audit_status="pending",
            delay_reason="3",
            box_10d="  Sample   box ",
            notes="Waiting on the attorney",
            lop=True,
        ),
    )
    assert saved.claim_id == claim_id and saved.updated_by == USER
    assert saved.box_10d == "Sample box"
    kept = await rig.service.details(TENANT, claim_id)
    assert kept.lop and kept.delay_reason == "3" and kept.notes == "Waiting on the attorney"
    assert (await rig.service.overview(TENANT, claim_id)).details == kept
    rows, total = await rig.service.work_list(TENANT, WorkFilter(lop=True))
    assert total == 1 and rows[0].claim_id == claim_id
    assert (await rig.service.work_list(TENANT, WorkFilter(bucket="follow_up")))[1] == 0
    rig.clock = NOW + timedelta(days=2)
    rows, total = await rig.service.work_list(TENANT, WorkFilter(bucket="follow_up"))
    assert total == 1 and rows[0].follow_up_on == TODAY + timedelta(days=2)


async def test_an_audit_keeps_its_date_classification_dme_mac_and_case() -> None:
    rig = WorkRig()
    claim_id = await rig.claim(sent=True)
    line = (await rig.claims.view(TENANT, claim_id)).lines[0]
    appeal = await rig.service.open_appeal(
        TENANT,
        USER,
        claim_id,
        kind="audit",
        level=1,
        reason="Records requested",
        reference="CCN-1",
        items=[AppealItem(line.id, 4000)],
        audited_on=TODAY,
        classification="Post-payment",
        dme_mac="Jurisdiction A",
        case_id="CASE-1",
    )
    assert (appeal.audited_on, appeal.classification, appeal.dme_mac, appeal.case_id) == (
        TODAY,
        "Post-payment",
        "Jurisdiction A",
        "CASE-1",
    )
