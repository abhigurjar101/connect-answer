"""An order's paperwork in memory: what an order needs from the settings and a payer's own,
asking and asking again, receiving, signing with the date window and the length of need,
validity, expiry with its warning, rejecting, recertifying, the sealed content, the order
checks, and what Intake records. All names, codes and dates are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.orders.application.paperwork import PaperworkService
from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.service import (
    ItemDraft,
    LineDraft,
    OrderDraft,
    OrderService,
)
from connect.modules.orders.domain.checks import ContactState
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.paperwork import (
    PayerPaperwork,
    add_months,
    clean_payer_paperwork,
)
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeCoverage,
    FakeDocumentsKnown,
    FakePaperworkRules,
    FakeQueue,
    FixedLists,
    MemoryOrderStore,
    MemoryPaperworkStore,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
DOCUMENT = UUID("77777777-7777-4777-8777-777777777771")
SECOND_DOCUMENT = UUID("77777777-7777-4777-8777-777777777772")
NOW = datetime(2026, 11, 26, 9, tzinfo=UTC)


class Rig:
    def __init__(self) -> None:
        self.clock = NOW
        self.store = MemoryOrderStore()
        self.papers = MemoryPaperworkStore(self.store)
        self.coverage = FakeCoverage()
        self.rules = FakePaperworkRules()
        self.queue = FakeQueue()
        self.paperwork = PaperworkService(
            self.papers,
            self.store,
            FixedLists(DEFAULT_LISTS),
            documents=FakeDocumentsKnown({DOCUMENT, SECOND_DOCUMENT}),
            coverage=self.coverage,
            rules=self.rules,
            queue=self.queue,
            now=lambda: self.clock,
        )
        self.orders = OrderService(
            self.store,
            FixedLists(DEFAULT_LISTS),
            sources=CheckSources(
                FakeContacts({PERSON: ContactState(active=True, complete=True)}),
                self.coverage,
                paperwork=self.paperwork,
            ),
            now=lambda: self.clock,
        )

    async def order(self, *codes: str, order_type: str = "CP", order_date: str = "") -> UUID:
        draft = OrderDraft(contact_id=PERSON, order_type=order_type, order_date=order_date)
        added = await self.orders.add(TENANT, USER, draft, [ItemDraft(c) for c in codes])
        return added.id

    async def settings(self, **changes: object) -> None:
        values: dict[str, object] = {
            "by_type": {"CP": ["RX"]},
            "by_item": {"E0601": ["CMN"]},
            "signed_window_days": 90,
            "reask_limit": 2,
            "reask_days": 3,
        }
        values.update(changes)
        await self.paperwork.save_settings(TENANT, USER, **values)  # type: ignore[arg-type]

    def later(self, days: int) -> None:
        self.clock = self.clock + timedelta(days=days)


async def test_what_an_order_needs_comes_from_its_type_its_items_and_its_payer() -> None:
    rig = Rig()
    await rig.settings()
    order_id = await rig.order("E0601", "A7030")
    needs = await rig.paperwork.required(TENANT, order_id)
    assert [(n.need.kind, n.need.item_code, n.need.origin) for n in needs] == [
        ("RX", "", "type"),
        ("CMN", "E0601", "item"),
    ]
    assert not any(n.valid for n in needs) and all(n.paper is None for n in needs)
    made = await rig.paperwork.sync(TENANT, order_id, by=USER)
    assert [(p.kind, p.state, p.source) for p in made] == [
        ("RX", "needed", "orders"),
        ("CMN", "needed", "orders"),
    ]
    assert await rig.paperwork.sync(TENANT, order_id) == []
    # The primary policy's payer asks for a written order instead of the prescription.
    rig.rules.by_payer["P1"] = PayerPaperwork(order_kinds=("DWO",))
    rig.coverage.payers[PERSON] = "P1"
    needs = await rig.paperwork.required(TENANT, order_id)
    assert [(n.need.kind, n.need.origin) for n in needs] == [("DWO", "payer"), ("CMN", "item")]
    assert clean_payer_paperwork({"item_kinds": {"e0601": ["cmn"]}}) == {
        "item_kinds": {"E0601": ["CMN"]}
    }
    with pytest.raises(ValidationError):
        clean_payer_paperwork({})
    with pytest.raises(ValidationError):
        await rig.settings(by_type={"CP": ["NOPE"]})
    with pytest.raises(ValidationError):
        await rig.settings(by_type={"ZZ": ["RX"]})
    with pytest.raises(ValidationError):
        await rig.settings(reask_limit=11)


async def test_a_paper_is_asked_for_received_signed_and_valid_inside_its_dates() -> None:
    rig = Rig()
    await rig.settings()
    order_id = await rig.order("E0601", order_date="2026-11-20")
    paper = await rig.paperwork.add(TENANT, USER, order_id, "rx")
    with pytest.raises(ConflictError):
        await rig.paperwork.add(TENANT, USER, order_id, "RX")
    asked = await rig.paperwork.request(TENANT, order_id, paper.id, how="fax", by=USER)
    assert (asked.state, asked.reask_count, asked.next_reask_on) == (
        "requested",
        0,
        NOW.date() + timedelta(days=3),
    )
    for count in (1, 2):
        asked = await rig.paperwork.request(TENANT, order_id, paper.id, how="fax", by=USER)
        assert asked.reask_count == count
    with pytest.raises(ConflictError, match="asked for again 2 times"):
        await rig.paperwork.request(TENANT, order_id, paper.id, how="fax", by=USER)
    with pytest.raises(ValidationError):
        await rig.paperwork.receive(TENANT, order_id, paper.id, UUID(int=9), by=USER)
    got = await rig.paperwork.receive(TENANT, order_id, paper.id, DOCUMENT, by=USER)
    assert (got.state, got.document_id, got.next_reask_on) == ("received", DOCUMENT, None)
    assert not got.valid_on(NOW.date())
    for signed in (NOW.date() + timedelta(days=1), date(2026, 8, 21)):
        with pytest.raises(ValidationError):
            await rig.paperwork.sign(TENANT, order_id, paper.id, signed_on=signed, by=USER)
    with pytest.raises(ValidationError):
        await rig.paperwork.sign(
            TENANT,
            order_id,
            paper.id,
            signed_on=date(2026, 11, 1),
            length_of_need=12,
            valid_until=date(2027, 11, 1),
        )
    done = await rig.paperwork.sign(
        TENANT, order_id, paper.id, signed_on=date(2026, 8, 22), length_of_need=12, by=USER
    )
    assert (done.state, done.valid_from, done.valid_until) == (
        "valid",
        date(2026, 8, 22),
        date(2027, 8, 22),
    )
    assert done.valid_on(NOW.date()) and not done.valid_on(date(2027, 8, 23))
    actions = [m.action for m in await rig.paperwork.history(TENANT, order_id, paper.id)]
    assert actions == ["added", "requested", "reasked", "reasked", "received", "signed"]
    # The client may widen the window for a signed date.
    await rig.settings(signed_window_days=120)
    late = await rig.paperwork.add(TENANT, USER, order_id, "F2F")
    await rig.paperwork.receive(TENANT, order_id, late.id, SECOND_DOCUMENT)
    with pytest.raises(ValidationError, match="no length of need"):
        await rig.paperwork.sign(
            TENANT, order_id, late.id, signed_on=date(2026, 8, 1), length_of_need=6
        )
    kept = await rig.paperwork.sign(TENANT, order_id, late.id, signed_on=date(2026, 8, 1))
    assert (kept.valid_from, kept.valid_until) == (date(2026, 8, 1), None)


async def test_a_lifetime_certificate_does_not_expire_and_months_end_where_they_can() -> None:
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 11, 26), 13) == date(2027, 12, 26)
    rig = Rig()
    await rig.settings()
    order_id = await rig.order("E0601")
    paper = await rig.paperwork.add(TENANT, USER, order_id, "CMN")
    await rig.paperwork.receive(TENANT, order_id, paper.id, DOCUMENT)
    done = await rig.paperwork.sign(
        TENANT, order_id, paper.id, signed_on=NOW.date(), length_of_need=99
    )
    assert done.valid_until is None and done.valid_on(date(2060, 1, 1))


async def test_an_expiring_paper_warns_once_then_expires_and_recertifying_replaces_it() -> None:
    rig = Rig()
    await rig.settings()
    order_id = await rig.order("E0601")
    paper = await rig.paperwork.add(TENANT, USER, order_id, "CMN", item_id=None)
    await rig.paperwork.receive(TENANT, order_id, paper.id, DOCUMENT)
    signed = await rig.paperwork.sign(
        TENANT,
        order_id,
        paper.id,
        signed_on=NOW.date() - timedelta(days=20),
        valid_until=NOW.date() + timedelta(days=40),
    )
    assert not signed.expiring_on(NOW.date())
    assert await rig.paperwork.watch(TENANT) == 0
    rig.later(15)
    page, total = await rig.paperwork.expiring_page(TENANT)
    assert total == 1 and page[0].id == paper.id
    assert await rig.paperwork.watch(TENANT) == 1
    assert len(rig.queue.raised) == 1 and "expires on" in rig.queue.raised[0][2]
    assert await rig.paperwork.watch(TENANT) == 0  # raised once
    rig.later(30)
    assert (await rig.paperwork.existing(TENANT, order_id, paper.id)).state_on(
        rig.clock.date()
    ) == "expired"
    assert await rig.paperwork.watch(TENANT) == 1
    expired = await rig.paperwork.existing(TENANT, order_id, paper.id)
    assert expired.state == "expired"
    renewed = await rig.paperwork.recertify(TENANT, order_id, paper.id, by=USER)
    assert (renewed.purpose, renewed.state, renewed.replaces_id) == (
        "recertification",
        "needed",
        paper.id,
    )
    old = await rig.paperwork.existing(TENANT, order_id, paper.id)
    assert old.replaced_by_id == renewed.id and old.state == "expired"
    with pytest.raises(ConflictError):
        await rig.paperwork.recertify(TENANT, order_id, paper.id)
    assert {p.id for p in await rig.paperwork.of_order(TENANT, order_id)} == {
        paper.id,
        renewed.id,
    }


async def test_a_rejected_paper_is_needed_again_with_the_reason_kept() -> None:
    rig = Rig()
    order_id = await rig.order("E0601")
    paper = await rig.paperwork.add(TENANT, USER, order_id, "RX")
    with pytest.raises(ConflictError):
        await rig.paperwork.reject(TENANT, order_id, paper.id, "unsigned")
    await rig.paperwork.receive(TENANT, order_id, paper.id, DOCUMENT)
    with pytest.raises(ValidationError):
        await rig.paperwork.reject(TENANT, order_id, paper.id, "  ")
    back = await rig.paperwork.reject(TENANT, order_id, paper.id, "The signature is missing")
    assert (back.state, back.rejected_reason, back.document_id) == (
        "needed",
        "The signature is missing",
        None,
    )
    moves = await rig.paperwork.history(TENANT, order_id, paper.id)
    assert moves[-1].action == "rejected" and str(DOCUMENT) in moves[-1].note
    again = await rig.paperwork.request(TENANT, order_id, paper.id, how="portal")
    assert again.rejected_reason == "The signature is missing"


async def test_the_order_checks_read_the_paperwork() -> None:
    rig = Rig()
    await rig.settings(by_item={})
    await rig.orders.save_check_settings(
        TENANT,
        USER,
        "CP",
        "done",
        [("paperwork_valid", "error", ()), ("paperwork_expiring", "warning", ())],
    )
    order_id = await rig.order("E0601")
    with pytest.raises(ConflictError, match="missing: RX"):
        await rig.orders.move(TENANT, order_id, "done", by=USER)
    (paper,) = await rig.paperwork.sync(TENANT, order_id)
    await rig.paperwork.receive(TENANT, order_id, paper.id, DOCUMENT)
    with pytest.raises(ConflictError, match="missing: RX"):
        await rig.orders.move(TENANT, order_id, "done", by=USER)
    await rig.paperwork.sign(
        TENANT,
        order_id,
        paper.id,
        signed_on=NOW.date(),
        valid_until=NOW.date() + timedelta(days=10),
    )
    moved = await rig.orders.move(TENANT, order_id, "done", by=USER)
    assert [r.key for r in moved.outcome.warnings] == ["paperwork_expiring"]
    unconnected = OrderService(
        rig.store,
        FixedLists(DEFAULT_LISTS),
        sources=CheckSources(FakeContacts({PERSON: ContactState(active=True, complete=True)})),
        now=lambda: rig.clock,
    )
    other = await rig.order("A7030")
    outcome = await unconnected.run_checks(TENANT, other, status="done")
    found = {r.key: (r.state, r.detail) for r in outcome.results}
    assert found["paperwork_valid"] == ("failed", "not connected")


async def test_what_a_paper_says_is_sealed_with_the_order_and_kept_through_changes() -> None:
    rig = Rig()
    order_id = await rig.order("E0601")
    paper = await rig.paperwork.add(TENANT, USER, order_id, "CMN")
    saved = await rig.paperwork.put_medical(
        TENANT, USER, order_id, paper.id, diagnoses=["g47.33"], answers={"Q1": "Yes"}
    )
    assert saved.diagnoses == ("G47.33",)
    order = await rig.orders.existing(TENANT, order_id)
    await rig.orders.put_medical(
        TENANT, USER, order_id, [LineDraft(order.items[0].id, ("G47.33",))], "Fixture reason"
    )
    await rig.orders.add_item(TENANT, USER, order_id, ItemDraft("A7030"))
    kept = await rig.paperwork.medical(TENANT, order_id, paper.id)
    assert kept.answers == {"Q1": "Yes"} and kept.diagnoses == ("G47.33",)


async def test_what_intake_records_and_what_is_refused() -> None:
    rig = Rig()
    order_id = await rig.order("E0601")
    asked = await rig.paperwork.record_asked(
        TENANT, order_id, "RX", how="fax", by_module="intake", reask_limit=2
    )
    assert (asked.state, asked.source) == ("requested", "intake")
    again = await rig.paperwork.record_asked(
        TENANT, order_id, "RX", how="fax", by_module="intake", reask_limit=2
    )
    assert again.reask_count == 1
    back = await rig.paperwork.record_received(
        TENANT,
        order_id,
        "RX",
        document_id=DOCUMENT,
        signed_on=NOW.date() - timedelta(days=2),
        by_module="intake",
    )
    assert back.state == "valid" and back.valid_on(NOW.date())
    unchanged = await rig.paperwork.record_asked(
        TENANT, order_id, "RX", how="fax", by_module="intake", reask_limit=2
    )
    assert unchanged.state == "valid"
    moves = await rig.paperwork.history(TENANT, order_id, back.id)
    assert {m.by_module for m in moves} == {"intake"}
    with pytest.raises(NotFoundError):
        await rig.paperwork.of_order(OTHER, order_id)
    with pytest.raises(NotFoundError):
        await rig.paperwork.existing(TENANT, UUID(int=5), back.id)
    await rig.orders.move(TENANT, order_id, "cancelled", by=USER, reason="Fixture reason")
    with pytest.raises(ConflictError):
        await rig.paperwork.add(TENANT, USER, order_id, "CMN")
