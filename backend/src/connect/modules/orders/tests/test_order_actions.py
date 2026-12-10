"""Order insurance, copy, split, pickup and exchange, approval, and bulk actions, with the
records in memory. All names, numbers and payers are invented."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.orders.application.actions import OrderActions
from connect.modules.orders.application.insurance import InsuranceService
from connect.modules.orders.application.ports import CheckSources, OrderFilter
from connect.modules.orders.application.service import (
    ItemDraft,
    LineDraft,
    OrderDraft,
    OrderService,
)
from connect.modules.orders.domain.checks import ContactState
from connect.modules.orders.domain.delivery import StockHold
from connect.modules.orders.domain.insurance import PolicyOption
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.orders import Order
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeMembers,
    FakePolicies,
    FixedLists,
    MemoryInsuranceStore,
    MemoryOrderStore,
    MemoryTypeSettings,
)
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
APPROVER = UUID("33333333-3333-4333-8333-333333333334")
STRANGER = UUID("33333333-3333-4333-8333-333333333399")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
OTHER_PERSON = UUID("66666666-6666-4666-8666-666666666662")
NOW = datetime(2026, 12, 2, 9, tzinfo=UTC)

PRIMARY = PolicyOption(UUID(int=101), "P", "PAY1", "Example Health", "Gold")
SECONDARY = PolicyOption(UUID(int=102), "S", "PAY2", "Sample Mutual")
TERTIARY = PolicyOption(UUID(int=103), "T", "PAY3", "Fictional Care")


class Held:
    """Stock held for one order item."""

    def __init__(self) -> None:
        self.held: dict[UUID, list[StockHold]] = {}

    async def holds(self, tenant_id: UUID, order_id: UUID) -> list[StockHold]:
        return self.held.get(order_id, [])

    async def release(self, *args: object, **kwargs: object) -> int:
        return 0


class FixedAddress:
    """Where an order goes, as scheduling or contacts would say."""

    def __init__(self) -> None:
        self.address = "1 Fixture Lane, Testville"

    async def delivery_address(self, order: Order) -> str:
        return self.address


class Rig:
    def __init__(self, *, approval: frozenset[str] = frozenset()) -> None:
        self.store = MemoryOrderStore()
        self.insurance_store = MemoryInsuranceStore()
        self.policies = FakePolicies(
            {PERSON: [PRIMARY, SECONDARY, TERTIARY], OTHER_PERSON: [SECONDARY]}
        )
        self.addresses = FixedAddress()
        self.insurance = InsuranceService(
            self.insurance_store,
            self.store,
            self.policies,
            addresses=self.addresses,
            now=lambda: NOW,
        )
        self.settings = MemoryTypeSettings(approval)
        contacts = FakeContacts(
            {
                PERSON: ContactState(active=True, complete=True),
                OTHER_PERSON: ContactState(active=True, complete=True),
            }
        )
        self.service = OrderService(
            self.store,
            FixedLists(DEFAULT_LISTS),
            sources=CheckSources(contacts),
            watchers=(self.insurance,),
            approvals=self.settings,
            members=FakeMembers({USER, APPROVER}),
            new_orders=(self.insurance,),
            now=lambda: NOW,
        )
        self.stock = Held()
        self.actions = OrderActions(
            self.service,
            self.store,
            stock=self.stock,  # pyright: ignore[reportArgumentType]
            now=lambda: NOW,
        )

    async def order(self, *codes: str, self_pay: bool = False, order_type: str = "CP") -> UUID:
        draft = OrderDraft(contact_id=PERSON, order_type=order_type, self_pay=self_pay)
        added = await self.service.add(
            TENANT, USER, draft, [ItemDraft(code, 1, charge_cents=1000) for code in codes]
        )
        return added.id


async def test_a_new_order_bills_the_contacts_policies_and_a_person_may_choose_others() -> None:
    rig = Rig()
    order_id = await rig.order("E0601")
    found = await rig.insurance.of_order(TENANT, order_id)
    assert [(p.rank, p.payer_id, p.defaulted) for p in found.policies] == [
        (1, "PAY1", True),
        (2, "PAY2", True),
        (3, "PAY3", True),
    ]
    chosen = await rig.insurance.choose(TENANT, USER, order_id, [SECONDARY.policy_id])
    assert [(p.rank, p.payer_id, p.defaulted) for p in chosen.policies] == [(1, "PAY2", False)]
    with pytest.raises(ValidationError):
        await rig.insurance.choose(TENANT, USER, order_id, [None, PRIMARY.policy_id])
    with pytest.raises(ValidationError):
        await rig.insurance.choose(TENANT, USER, order_id, [PRIMARY.policy_id, PRIMARY.policy_id])
    with pytest.raises(ValidationError):
        await rig.insurance.choose(TENANT, USER, order_id, [UUID(int=999)])
    reset = await rig.insurance.reset(TENANT, USER, order_id)
    assert len(reset.policies) == 3

    # A self-pay order bills none, and refuses one.
    self_pay = await rig.order("E0601", self_pay=True)
    assert (await rig.insurance.of_order(TENANT, self_pay)).policies == ()
    with pytest.raises(ConflictError):
        await rig.insurance.choose(TENANT, USER, self_pay, [PRIMARY.policy_id])

    # The order is someone else's now: it bills their policies.
    await rig.service.change(
        TENANT, USER, order_id, OrderDraft(contact_id=OTHER_PERSON, order_type="CP")
    )
    moved = await rig.insurance.of_order(TENANT, order_id)
    assert [p.payer_id for p in moved.policies] == ["PAY2"]


async def test_completion_freezes_the_insurance_and_prices_and_reopening_keeps_them() -> None:
    rig = Rig()
    order_id = await rig.order("E0601", "A7030")
    await rig.service.move(TENANT, order_id, "done", by=USER)
    with pytest.raises(ConflictError):
        await rig.insurance.choose(TENANT, USER, order_id, [])
    first = await rig.insurance.latest(TENANT, order_id)
    assert first is not None
    assert [p.payer_id for p in first.policies] == ["PAY1", "PAY2", "PAY3"]
    assert [(line.code, line.charge_cents) for line in first.lines] == [
        ("E0601", 1000),
        ("A7030", 1000),
    ]
    assert first.total_cents == 2000 and first.completed_by == USER

    await rig.service.move(TENANT, order_id, "open", by=USER, reason="Wrong size delivered")
    await rig.insurance.choose(TENANT, USER, order_id, [PRIMARY.policy_id])
    await rig.service.move(TENANT, order_id, "done", by=USER)
    found = await rig.insurance.of_order(TENANT, order_id)
    assert [len(c.policies) for c in found.completions] == [1, 3]


async def test_completion_freezes_the_delivery_address_as_it_was() -> None:
    rig = Rig()
    order_id = await rig.order("E0601")
    await rig.service.move(TENANT, order_id, "done", by=USER)
    rig.addresses.address = "2 Moved Street, Testville"
    first = await rig.insurance.latest(TENANT, order_id)
    assert first is not None and first.delivery_address == "1 Fixture Lane, Testville"
    await rig.service.move(TENANT, order_id, "open", by=USER, reason="Wrong address")
    await rig.service.move(TENANT, order_id, "done", by=USER)
    again = await rig.insurance.latest(TENANT, order_id)
    assert again is not None and again.delivery_address == "2 Moved Street, Testville"


async def test_a_copy_has_its_own_number_items_and_diagnoses_and_names_its_source() -> None:
    rig = Rig()
    source_id = await rig.order("E0601", "A7030")
    source = await rig.service.existing(TENANT, source_id)
    await rig.service.put_medical(
        TENANT, USER, source_id, [LineDraft(source.items[0].id, ("G47.33",))], "Fixture"
    )
    copy = await rig.actions.copy(TENANT, USER, source_id)
    assert copy.number == "ORD-000002" and copy.status == "open"
    assert copy.made_from == "copy" and copy.from_order_id == source_id
    assert [i.code for i in copy.items] == ["E0601", "A7030"]
    assert {i.id for i in copy.items}.isdisjoint({i.id for i in source.items})
    assert copy.medical.diagnoses == ("G47.33",)
    assert (await rig.service.history(TENANT, copy.id))[0].reason == "Copied from ORD-000001"
    assert len((await rig.insurance.of_order(TENANT, copy.id)).policies) == 3

    with pytest.raises(ValidationError):
        await rig.actions.copy(TENANT, USER, source_id, status="on_hold")
    held = await rig.actions.copy(
        TENANT, USER, source_id, status="on_hold", with_items=False, reason="Waiting on a size"
    )
    assert held.status == "on_hold" and held.items == ()
    with pytest.raises(ValidationError):
        await rig.actions.copy(TENANT, USER, source_id, status="done")


async def test_a_split_child_is_numbered_from_the_first_order_and_takes_its_items() -> None:
    rig = Rig()
    root_id = await rig.order("E0601", "A7030", "A7034", "A4604")
    root = await rig.service.existing(TENANT, root_id)
    await rig.service.put_medical(
        TENANT, USER, root_id, [LineDraft(root.items[1].id, ("G47.33",))], ""
    )
    kept, child = await rig.actions.split(TENANT, USER, root_id, [root.items[1].id])
    assert child.number == "ORD-000001-1" and child.from_order_id == root_id
    assert [i.code for i in child.items] == ["A7030"] and child.items[0].id == root.items[1].id
    assert child.medical.diagnoses == ("G47.33",)
    assert [i.code for i in kept.items] == ["E0601", "A7034", "A4604"]
    assert kept.medical.diagnoses == ()

    # Splitting the child again carries on the first order's series.
    again_kept, grandchild = await rig.actions.split(TENANT, USER, root_id, [kept.items[2].id])
    assert grandchild.number == "ORD-000001-2"
    # A child with one item cannot give it away; nothing is split without a choice.
    with pytest.raises(ValidationError):
        await rig.actions.split(TENANT, USER, child.id, [child.items[0].id])
    with pytest.raises(ValidationError):
        await rig.actions.split(TENANT, USER, root_id, [])
    assert [i.code for i in again_kept.items] == ["E0601", "A7034"]

    # An item with stock held stays.
    rig.stock.held[root_id] = [
        StockHold(again_kept.items[0].id, UUID(int=5), UUID(int=6), 1, "held")
    ]
    with pytest.raises(ConflictError):
        await rig.actions.split(TENANT, USER, root_id, [again_kept.items[0].id])
    children, total = await rig.service.page(TENANT, OrderFilter(from_order_id=root_id))
    assert total == 2 and {c.number for c in children} == {"ORD-000001-1", "ORD-000001-2"}


async def test_pickup_and_exchange_are_made_from_a_completed_order() -> None:
    rig = Rig()
    order_id = await rig.order("E0601", "A7030")
    with pytest.raises(ConflictError):
        await rig.actions.pickup(TENANT, USER, order_id, "pickup")
    await rig.service.move(TENANT, order_id, "done", by=USER)
    source = await rig.service.existing(TENANT, order_id)
    pickup = await rig.actions.pickup(TENANT, USER, order_id, "pickup", [source.items[0].id])
    assert (pickup.purpose, pickup.made_from, pickup.status) == ("pickup", "pickup", "open")
    assert [(i.code, i.charge_cents) for i in pickup.items] == [("E0601", None)]
    exchange = await rig.actions.pickup(TENANT, USER, order_id, "exchange", reason="Worn out")
    assert exchange.purpose == "exchange" and [i.charge_cents for i in exchange.items] == [
        1000,
        1000,
    ]
    history = await rig.service.history(TENANT, exchange.id)
    assert history[0].reason == "Exchange of ORD-000001: Worn out"
    # A pickup order has nothing to pick up.
    await rig.service.move(TENANT, pickup.id, "done", by=USER)
    with pytest.raises(ConflictError):
        await rig.actions.pickup(TENANT, USER, pickup.id, "pickup")


async def test_an_order_of_a_type_that_needs_approval_waits_for_an_approver() -> None:
    rig = Rig(approval=frozenset({"CP"}))
    order_id = await rig.order("E0601")
    order = await rig.service.existing(TENANT, order_id)
    assert order.approval == "pending"
    with pytest.raises(ConflictError, match="waits for approval"):
        await rig.service.move(TENANT, order_id, "done", by=USER)
    # The person who made it does not approve it.
    with pytest.raises(PermissionDeniedError):
        await rig.actions.decide(TENANT, USER, order_id, "approve", "")
    with pytest.raises(ValidationError):
        await rig.actions.decide(TENANT, APPROVER, order_id, "reject", "")
    rejected = await rig.actions.decide(TENANT, APPROVER, order_id, "reject", "Needs a new Rx")
    assert rejected.approval == "rejected" and rejected.approval_note == "Needs a new Rx"
    with pytest.raises(ConflictError, match="rejected"):
        await rig.service.move(TENANT, order_id, "done", by=USER)
    approved = await rig.actions.decide(TENANT, APPROVER, order_id, "approve", "")
    assert approved.approval == "approved" and approved.approval_by == APPROVER
    with pytest.raises(ConflictError):
        await rig.actions.decide(TENANT, APPROVER, order_id, "approve", "")
    await rig.service.move(TENANT, order_id, "done", by=USER)

    # An order of a type that needs none, and an order changed to a type that needs one.
    plain = await rig.order("E0601", order_type="")
    assert (await rig.service.existing(TENANT, plain)).approval == ""
    with pytest.raises(ConflictError):
        await rig.actions.decide(TENANT, APPROVER, plain, "approve", "")
    changed = await rig.service.change(
        TENANT, USER, plain, OrderDraft(contact_id=PERSON, order_type="CP")
    )
    assert changed.approval == "pending"


async def test_bulk_moves_and_assignments_leave_a_refused_order_as_it_was() -> None:
    rig = Rig()
    first = await rig.order("E0601")
    second = await rig.order("E0601")
    await rig.service.move(TENANT, second, "cancelled", by=USER, reason="Duplicate")
    results = await rig.actions.bulk_move(
        TENANT, USER, [first, second, UUID(int=77)], "on_hold", "Waiting on paperwork"
    )
    assert [(r.done, r.number) for r in results] == [
        (True, "ORD-000001"),
        (False, "ORD-000002"),
        (False, ""),
    ]
    assert (await rig.service.existing(TENANT, first)).status == "on_hold"
    assert (await rig.service.existing(TENANT, second)).status == "cancelled"
    with pytest.raises(ValidationError):
        await rig.actions.bulk_move(TENANT, USER, [], "open", "")
    with pytest.raises(ValidationError):
        await rig.actions.bulk_move(TENANT, USER, [UUID(int=n) for n in range(101)], "open", "")

    assigned = await rig.actions.bulk_assign(TENANT, USER, [first, second], APPROVER)
    assert all(r.done for r in assigned)
    mine, total = await rig.service.page(TENANT, OrderFilter(assignee_id=APPROVER))
    assert total == 2 and {o.id for o in mine} == {first, second}
    refused = await rig.actions.bulk_assign(TENANT, USER, [first], STRANGER)
    assert not refused[0].done and "not one of" in refused[0].message
    await rig.actions.bulk_assign(TENANT, USER, [first], None)
    _found, unassigned = await rig.service.page(TENANT, OrderFilter(unassigned=True))
    assert unassigned == 1
