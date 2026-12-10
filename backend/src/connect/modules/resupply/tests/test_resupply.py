"""Resupply with the records in memory: the due dates, the cycle and its asks, the
confirmation that makes one order, decline and "not now", stop rules, and the contacts who
are skipped. All names are invented.

Parity list (from the existing product's resupply notes, as tests):

- A program lists items with the days between deliveries and the usual quantity; an item
  twice or a most below the usual quantity is refused.
- An item's date is its last delivery plus its schedule; a payer's schedule can only make
  it later; a date set by a person or the contact moves it later, never earlier.
- An item never delivered is not due; the first delivery is an ordinary order.
- A contact is asked from the program's days ahead, not a day before.
- A contact who is do-not-contact, inactive or merged is not asked; a program that needs a
  policy asks nobody without one in force.
- One cycle in hand per enrolment; asked up to the program's number of times, then a
  "Needs you" item.
- No order without a recorded confirmation; a confirmation makes one order, once.
- A confirmation names only the cycle's items, at most their most, not before they may be
  sent; a new address or insurance raises a "Needs you" item and changes no contact.
- Declined: asked again a full schedule later. Not now: on the day named, else after the
  program's days.
- Stopping or pausing cancels the cycle in hand; a returned device or an ended rental
  stops the enrolment; stopped is the end.
- An enrolment names the contact's own order; a contact is enrolled once per program.
- Today is the branch's day, in its time zone.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.resupply.application.merges import FollowContactMerges
from connect.modules.resupply.application.ports import ContactState, OriginalOrder, PolicyState
from connect.modules.resupply.application.service import (
    DETAILS_CHANGED,
    NO_ANSWER,
    ProgramDraft,
    ResupplyService,
)
from connect.modules.resupply.domain.cycles import Confirmation, CycleItem, apply_confirmation
from connect.modules.resupply.domain.due import due_item, due_now
from connect.modules.resupply.domain.enrolments import EnrolmentItem
from connect.modules.resupply.domain.programs import (
    PayerSchedule,
    ProgramItem,
    clean_schedule_rules,
)
from connect.modules.resupply.tests.fakes import (
    FixedBranches,
    FixedCoverage,
    FixedSchedules,
    GoneEquipment,
    KnownContacts,
    MemoryOrders,
    MemoryResupplyStore,
    RaisedItems,
    SentAsks,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
ORDER = UUID("66666666-6666-4666-8666-666666666666")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)  # 09:00 in Chicago
TODAY = date(2026, 11, 26)
CUSHION = ProgramItem(code="A7032", label="Mask cushion", every_days=30, quantity=2, max_quantity=2)
FILTER = ProgramItem(code="A7038", label="Filter", every_days=30, quantity=2, max_quantity=4)


class Rig:
    def __init__(self) -> None:
        self.clock = NOW
        self.store = MemoryResupplyStore()
        self.contacts = KnownContacts({CONTACT: ContactState(found=True)})
        self.orders = MemoryOrders()
        self.orders.originals[ORDER] = OriginalOrder(
            id=ORDER, contact_id=CONTACT, codes=frozenset({"E0601"}), prescriber_npi="1234567893"
        )
        self.coverage = FixedCoverage()
        self.schedules = FixedSchedules()
        self.equipment = GoneEquipment()
        self.asks = SentAsks()
        self.items = RaisedItems()
        self.service = ResupplyService(
            self.store,
            contacts=self.contacts,
            orders=self.orders,
            coverage=self.coverage,
            schedules=self.schedules,
            equipment=self.equipment,
            branches=FixedBranches(),
            outreach=self.asks,
            queue=self.items,
            now=lambda: self.clock,
        )

    def delivered(self, code: str, day: date) -> None:
        self.orders.deliveries[(CONTACT, code)] = day

    async def program(self, *, requires_policy: bool = False) -> UUID:
        draft = ProgramDraft(
            name="Sleep supplies", items=(CUSHION, FILTER), requires_policy=requires_policy
        )
        return (await self.service.add_program(TENANT, USER, draft)).id

    async def enrolled(self, *, requires_policy: bool = False) -> UUID:
        program_id = await self.program(requires_policy=requires_policy)
        enrolment = await self.service.enrol(
            TENANT, USER, program_id=program_id, contact_id=CONTACT, order_id=ORDER
        )
        return enrolment.id

    def later(self, days: int) -> None:
        self.clock = self.clock + timedelta(days=days)


# ---- the dates -----------------------------------------------------------------------------


def test_an_item_is_due_its_schedule_after_its_last_delivery() -> None:
    found = due_item(CUSHION, None, date(2026, 10, 1), None)
    assert found.eligible_on == date(2026, 10, 31) and found.due_on == date(2026, 10, 31)
    assert due_item(CUSHION, None, None, None).due_on is None


def test_a_payer_can_only_make_it_later() -> None:
    longer = due_item(CUSHION, None, date(2026, 10, 1), PayerSchedule(every_days=90))
    assert longer.due_on == date(2026, 12, 30) and longer.payer_rule
    shorter = due_item(CUSHION, None, date(2026, 10, 1), PayerSchedule(every_days=10))
    assert shorter.due_on == date(2026, 10, 31) and not shorter.payer_rule
    capped = due_item(FILTER, None, date(2026, 10, 1), PayerSchedule(30, max_quantity=1))
    assert capped.max_quantity == 1 and capped.quantity == 1


def test_a_date_someone_set_moves_it_later_never_earlier() -> None:
    later = EnrolmentItem(code="A7032", not_before=date(2026, 11, 15))
    assert due_item(CUSHION, later, date(2026, 10, 1), None).due_on == date(2026, 11, 15)
    earlier = EnrolmentItem(code="A7032", not_before=date(2026, 10, 5))
    assert due_item(CUSHION, earlier, date(2026, 10, 1), None).due_on == date(2026, 10, 31)


def test_the_contact_is_asked_from_the_days_ahead_not_before() -> None:
    item = due_item(CUSHION, None, date(2026, 10, 27), None)  # due 26 November
    assert due_now([item], date(2026, 11, 19), 7) == [item]
    assert due_now([item], date(2026, 11, 18), 7) == []


def test_a_payer_schedule_body_is_checked() -> None:
    assert clean_schedule_rules({"every_days": 90}) == {"every_days": 90}
    with pytest.raises(ValidationError):
        clean_schedule_rules({"every_days": 0})
    with pytest.raises(ValidationError):
        clean_schedule_rules({"every_days": 30, "price": 1})


def test_a_confirmation_names_only_the_cycles_items_within_their_most() -> None:
    items = (CycleItem("A7032", "Mask cushion", TODAY, TODAY, 2, 2),)
    with pytest.raises(ValidationError, match="at most 2"):
        apply_confirmation(items, Confirmation("person", (("A7032", 3),)), TODAY, 7)
    with pytest.raises(ValidationError, match="not an item"):
        apply_confirmation(items, Confirmation("person", (("A7038", 1),)), TODAY, 7)
    with pytest.raises(ValidationError, match="at least one"):
        apply_confirmation(items, Confirmation("person", (("A7032", 0),)), TODAY, 7)
    early = (CycleItem("A7032", "Mask cushion", TODAY, TODAY + timedelta(days=8), 2, 2),)
    with pytest.raises(ValidationError, match="before"):
        apply_confirmation(early, Confirmation("person", (("A7032", 1),)), TODAY, 7)


# ---- programs and enrolments --------------------------------------------------------------


async def test_a_program_is_checked() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match="twice"):
        await rig.service.add_program(TENANT, USER, ProgramDraft("Twice", (CUSHION, CUSHION)))
    odd = ProgramItem(code="A7032", label="", every_days=30, quantity=3, max_quantity=1)
    with pytest.raises(ValidationError, match="less than"):
        await rig.service.add_program(TENANT, USER, ProgramDraft("Odd", (odd,)))
    made = await rig.service.add_program(TENANT, USER, ProgramDraft(" Sleep ", (CUSHION,)))
    assert made.name == "Sleep"
    found, total = await rig.service.programs(TENANT, q="cushion")
    assert total == 1 and found[0].id == made.id
    with pytest.raises(NotFoundError):
        await rig.service.program(OTHER, made.id)


async def test_an_enrolment_names_the_contacts_own_order_once_per_program() -> None:
    rig = Rig()
    program_id = await rig.program()
    stranger = uuid4()
    rig.orders.originals[stranger] = OriginalOrder(
        id=stranger, contact_id=uuid4(), codes=frozenset()
    )
    with pytest.raises(ValidationError, match="not the contact's"):
        await rig.service.enrol(
            TENANT, USER, program_id=program_id, contact_id=CONTACT, order_id=stranger
        )
    await rig.service.enrol(TENANT, USER, program_id=program_id, contact_id=CONTACT)
    with pytest.raises(ConflictError, match="already enrolled"):
        await rig.service.enrol(TENANT, USER, program_id=program_id, contact_id=CONTACT)
    merged = uuid4()
    rig.contacts.states[merged] = ContactState(found=True, active=False, merged=True)
    with pytest.raises(ValidationError, match="merged"):
        await rig.service.enrol(TENANT, USER, program_id=program_id, contact_id=merged)


# ---- the cycle -----------------------------------------------------------------------------


async def test_a_due_enrolment_is_asked_then_a_person_is_told() -> None:
    rig = Rig()
    rig.delivered("A7032", TODAY - timedelta(days=25))  # due in 5 days
    rig.delivered("A7038", TODAY - timedelta(days=10))  # due in 20 days
    enrolment_id = await rig.enrolled()
    assert await rig.service.run(TENANT) == 1
    cycles, _ = await rig.service.cycles(TENANT, enrolment_id=enrolment_id)
    (cycle,) = cycles
    assert cycle.status == "asking" and [i.code for i in cycle.items] == ["A7032"]
    assert rig.asks.asked == [(cycle.id, 1)]
    assert await rig.service.run(TENANT) == 0  # the gap has not passed
    rig.later(2)
    await rig.service.run(TENANT)
    rig.later(2)
    await rig.service.run(TENANT)
    assert [a for _, a in rig.asks.asked] == [1, 2, 3]
    rig.later(2)
    await rig.service.run(TENANT)
    escalated = await rig.service.cycle(TENANT, cycle.id)
    assert escalated.status == "escalated" and len(rig.asks.asked) == 3
    assert [kind for _, kind, _ in rig.items.raised] == [NO_ANSWER]
    history = await rig.service.cycle_history(TENANT, cycle.id)
    assert [m.to_status for m in history] == ["open", "asking", "escalated"]


async def test_a_confirmation_makes_one_order_once() -> None:
    rig = Rig()
    rig.delivered("A7032", TODAY - timedelta(days=28))
    rig.delivered("A7038", TODAY - timedelta(days=29))
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    (cycle,), _ = await rig.service.cycles(TENANT, enrolment_id=enrolment_id)
    with pytest.raises(ValidationError, match="names the staff member"):
        await rig.service.confirm(
            TENANT, cycle.id, Confirmation("person", (("A7032", 1),)), by=None
        )
    assert rig.orders.made == []
    confirmed = await rig.service.confirm(
        TENANT, cycle.id, Confirmation("person", (("A7032", 2), ("A7038", 0))), by=USER
    )
    assert confirmed.status == "ordered" and confirmed.order_id is not None
    (made,) = rig.orders.made
    assert made.items == (("A7032", 2),) and made.cycle_id == cycle.id
    assert made.needed_on == TODAY + timedelta(days=2)
    assert made.prescriber_npi == "1234567893"
    again = await rig.service.confirm(
        TENANT, cycle.id, Confirmation("person", (("A7032", 1),)), by=USER
    )
    assert again.order_id == confirmed.order_id and len(rig.orders.made) == 1
    enrolment = await rig.service.enrolment(TENANT, enrolment_id)
    cushion = enrolment.item("A7032")
    assert cushion is not None and cushion.not_before == TODAY + timedelta(days=32)
    assert await rig.service.run(TENANT) == 0  # nothing due until the next schedule


async def test_a_new_address_or_insurance_tells_a_person() -> None:
    rig = Rig()
    rig.delivered("A7032", TODAY - timedelta(days=30))
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    (cycle,), _ = await rig.service.cycles(TENANT, enrolment_id=enrolment_id)
    with pytest.raises(ValidationError, match="how the contact answered"):
        await rig.service.confirm(
            TENANT, cycle.id, Confirmation("contact", (("A7032", 1),)), by=None
        )
    done = await rig.service.confirm(
        TENANT,
        cycle.id,
        Confirmation(
            "contact",
            (("A7032", 1),),
            address_changed=True,
            new_address="1 Invented Way, Testville",
            reference="reply",
        ),
        by=None,
    )
    assert done.status == "ordered" and done.new_address == "1 Invented Way, Testville"
    assert [kind for _, kind, _ in rig.items.raised] == [DETAILS_CHANGED]


async def test_declined_and_not_now_set_the_next_date() -> None:
    rig = Rig()
    rig.delivered("A7032", TODAY - timedelta(days=30))
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    (cycle,), _ = await rig.service.cycles(TENANT, enrolment_id=enrolment_id)
    await rig.service.decline(TENANT, cycle.id, by=USER, reason="Has plenty")
    enrolment = await rig.service.enrolment(TENANT, enrolment_id)
    assert enrolment.next_due_on == TODAY + timedelta(days=30)
    with pytest.raises(ConflictError, match="closed"):
        await rig.service.decline(TENANT, cycle.id, by=USER)
    rig.later(30)
    await rig.service.run(TENANT)
    (second,), _ = await rig.service.cycles(TENANT, statuses=("asking",))
    with pytest.raises(ValidationError, match="after today"):
        await rig.service.not_now(TENANT, second.id, by=USER, day=TODAY)
    closed = await rig.service.not_now(TENANT, second.id, by=USER)
    assert closed.next_on == TODAY + timedelta(days=30 + 14)
    enrolment = await rig.service.enrolment(TENANT, enrolment_id)
    assert enrolment.next_due_on == TODAY + timedelta(days=44)


async def test_a_contact_who_may_not_be_asked_is_skipped() -> None:
    for state in (
        ContactState(found=True, do_not_contact=True),
        ContactState(found=True, active=False),
        ContactState(found=True, active=False, merged=True),
    ):
        rig = Rig()
        rig.delivered("A7032", TODAY - timedelta(days=30))
        await rig.enrolled()
        rig.contacts.states[CONTACT] = state
        assert await rig.service.run(TENANT) == 0
        assert rig.asks.asked == [] and rig.store.cycles_by_id == {}


async def test_a_program_that_needs_a_policy_asks_nobody_without_one() -> None:
    rig = Rig()
    rig.delivered("A7032", TODAY - timedelta(days=30))
    enrolment_id = await rig.enrolled(requires_policy=True)
    rig.coverage.state = PolicyState(in_force=False)
    assert await rig.service.run(TENANT) == 0
    view = await rig.service.due(TENANT, enrolment_id)
    assert view.held == "the contact has no policy in force"
    rig.coverage.state = PolicyState(in_force=True, payer_id="P1")
    rig.schedules.by_payer[("P1", "A7032")] = PayerSchedule(every_days=90)
    assert await rig.service.run(TENANT) == 0  # the payer's 90 days are not up
    view = await rig.service.due(TENANT, enrolment_id)
    assert view.held == "" and view.items[0].due_on == TODAY + timedelta(days=60)


async def test_stopping_cancels_the_cycle_and_a_returned_device_stops_it() -> None:
    rig = Rig()
    rig.delivered("A7032", TODAY - timedelta(days=30))
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    (cycle,), _ = await rig.service.cycles(TENANT, enrolment_id=enrolment_id)
    with pytest.raises(ValidationError, match="say why"):
        await rig.service.move_enrolment(TENANT, enrolment_id, "paused", by=USER)
    await rig.service.move_enrolment(TENANT, enrolment_id, "paused", by=USER, reason="Away")
    assert (await rig.service.cycle(TENANT, cycle.id)).status == "cancelled"
    await rig.service.move_enrolment(TENANT, enrolment_id, "active", by=USER)
    rig.equipment.reasons[ORDER] = "the equipment was returned"
    await rig.service.run(TENANT)
    stopped = await rig.service.enrolment(TENANT, enrolment_id)
    assert stopped.status == "stopped" and stopped.status_reason == "the equipment was returned"
    with pytest.raises(ConflictError):
        await rig.service.move_enrolment(TENANT, enrolment_id, "active", by=USER)
    history = await rig.service.enrolment_history(TENANT, enrolment_id)
    assert [(m.to_status, m.origin) for m in history] == [
        ("active", "person"),
        ("paused", "person"),
        ("active", "person"),
        ("stopped", "system"),
    ]


async def test_a_person_moves_a_date_later_only() -> None:
    rig = Rig()
    rig.delivered("A7032", TODAY - timedelta(days=10))
    enrolment_id = await rig.enrolled()
    with pytest.raises(ValidationError, match="past"):
        await rig.service.set_next_date(TENANT, USER, enrolment_id, "A7032", TODAY - timedelta(1))
    moved = await rig.service.set_next_date(TENANT, USER, enrolment_id, "A7032", TODAY)
    view = await rig.service.due(TENANT, moved.id)
    assert view.items[0].due_on == TODAY + timedelta(days=20)  # never earlier than allowed


async def test_today_is_the_branchs_day() -> None:
    rig = Rig()
    rig.clock = datetime(2026, 11, 27, 3, 0, tzinfo=UTC)  # still the 26th in Chicago
    assert await rig.service.today(TENANT, None) == TODAY


async def test_merges_follow_and_other_organizations_see_nothing() -> None:
    rig = Rig()
    enrolment_id = await rig.enrolled()
    kept = uuid4()
    await FollowContactMerges(rig.store).contact_merged(TENANT, kept, CONTACT)
    assert (await rig.service.enrolment(TENANT, enrolment_id)).contact_id == kept
    with pytest.raises(NotFoundError):
        await rig.service.enrolment(OTHER, enrolment_id)
    found, total = await rig.service.enrolments(TENANT, q="sleep")
    assert total == 1 and found[0].id == enrolment_id
    with pytest.raises(ValidationError, match="before their start"):
        await rig.service.enrolments(TENANT, due_from=TODAY, due_to=TODAY - timedelta(days=1))
