"""The order desk (t_0079) with the records in memory: buckets, duplicates, owner and
warehouse, bulk fields, the soft delete of a draft, line prices, the change history,
calls, notes and their rules, custom fields, the delivery address, the estimate, the AI
summary (a fake model), and what a status move starts. All names and codes are invented."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.orders.application.desk import DraftCheck, OrderDeskService, OrderMoveFollower
from connect.modules.orders.application.desk_ports import (
    AddressOption,
    ClaimStart,
    DeliveryChoice,
    LinePrice,
    OrderNote,
    ShareView,
    SummaryFacts,
)
from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.domain.checks import ContactState
from connect.modules.orders.domain.desk import (
    Bucket,
    BulkFields,
    Call,
    Confirmation,
    CustomField,
    DeskSettings,
    DraftFacts,
    FieldChange,
    NoteRule,
    changes_between,
    check_note,
    clean_filter,
    delete_refusal,
    stopped,
)
from connect.modules.orders.domain.details import ORDER_DETAILS, OrderDetails, clean_detail
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.orders import Item, Order
from connect.modules.orders.infrastructure.desk_ai import facts_text
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeMembers,
    FixedLists,
    MemoryOrderStore,
)
from connect.platform.common.errors import (
    ConflictError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.locks.locks import EditLock, EditLocks

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
OTHER = UUID("33333333-3333-4333-8333-333333333334")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
WAREHOUSE = UUID("77777777-7777-4777-8777-777777777771")
NOW = datetime(2026, 12, 3, 9, tzinfo=UTC)


class MemoryDeskStore:
    def __init__(self) -> None:
        self.bucket_rows: dict[UUID, Bucket] = {}
        self.change_rows: list[FieldChange] = []
        self.call_rows: dict[UUID, Call] = {}
        self.confirmation_rows: list[Confirmation] = []
        self.rules: list[NoteRule] = []
        self.fields: dict[str, CustomField] = {}
        self.values: dict[UUID, dict[str, str]] = {}
        self.choices: dict[UUID, DeliveryChoice] = {}
        self.desk_settings = DeskSettings()
        self.detail_rows: dict[UUID, OrderDetails] = {}

    async def buckets(self, tenant_id: UUID) -> builtins.list[Bucket]:
        return sorted(self.bucket_rows.values(), key=lambda b: b.position)

    async def bucket(self, tenant_id: UUID, bucket_id: UUID) -> Bucket | None:
        return self.bucket_rows.get(bucket_id)

    async def save_bucket(self, bucket: Bucket) -> None:
        self.bucket_rows[bucket.id] = bucket

    async def remove_bucket(self, tenant_id: UUID, bucket_id: UUID) -> None:
        self.bucket_rows.pop(bucket_id, None)

    async def add_changes(self, changes: Sequence[FieldChange]) -> None:
        self.change_rows.extend(changes)

    async def changes(
        self, tenant_id: UUID, order_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[FieldChange], int]:
        found = [c for c in self.change_rows if c.order_id == order_id]
        return found[offset : offset + limit], len(found)

    async def calls(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Call]:
        return [c for c in self.call_rows.values() if c.order_id == order_id]

    async def running_call(self, tenant_id: UUID, user_id: UUID) -> Call | None:
        return next(
            (c for c in self.call_rows.values() if c.user_id == user_id and c.running), None
        )

    async def save_call(self, call: Call) -> None:
        self.call_rows[call.id] = call

    async def confirmations(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Confirmation]:
        return [c for c in self.confirmation_rows if c.order_id == order_id]

    async def add_confirmation(self, confirmation: Confirmation) -> None:
        self.confirmation_rows.append(confirmation)

    async def note_rules(self, tenant_id: UUID) -> builtins.list[NoteRule]:
        return list(self.rules)

    async def replace_note_rules(
        self, tenant_id: UUID, order_type: str, rules: Sequence[NoteRule]
    ) -> None:
        self.rules = [r for r in self.rules if r.order_type != order_type] + list(rules)

    async def custom_fields(self, tenant_id: UUID) -> builtins.list[CustomField]:
        return list(self.fields.values())

    async def save_custom_field(self, field: CustomField) -> None:
        self.fields[field.key] = field

    async def custom_values(self, tenant_id: UUID, order_id: UUID) -> dict[str, str]:
        return dict(self.values.get(order_id, {}))

    async def save_custom_values(
        self, tenant_id: UUID, order_id: UUID, values: Mapping[str, str], *, by: UUID
    ) -> None:
        self.values.setdefault(order_id, {}).update(values)

    async def delivery_choice(self, tenant_id: UUID, order_id: UUID) -> DeliveryChoice | None:
        return self.choices.get(order_id)

    async def save_delivery_choice(self, tenant_id: UUID, choice: DeliveryChoice) -> None:
        self.choices[choice.order_id] = choice

    async def details(self, tenant_id: UUID, order_id: UUID) -> OrderDetails:
        return self.detail_rows.get(order_id) or OrderDetails(tenant_id, order_id)

    async def save_details(self, details: OrderDetails) -> None:
        self.detail_rows[details.order_id] = details

    async def settings(self, tenant_id: UUID) -> DeskSettings:
        return self.desk_settings

    async def save_settings(self, tenant_id: UUID, settings: DeskSettings) -> None:
        self.desk_settings = settings


class HeldLocks:
    def __init__(self) -> None:
        self.holder: dict[UUID, UUID] = {}

    async def held_by_other(
        self, tenant_id: UUID, record_type: str, record_id: UUID, user_id: UUID
    ) -> UUID | None:
        holder = self.holder.get(record_id)
        return holder if holder is not None and holder != user_id else None


class FixedPrices:
    async def prices(self, order: Order, items: Sequence[Item]) -> dict[UUID, LinePrice]:
        return {i.id: LinePrice(2500 if i.code == "E0601" else None) for i in items}


class Notes:
    def __init__(self) -> None:
        self.kept: list[tuple[UUID, OrderNote]] = []

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[OrderNote]:
        return [n for o, n in self.kept if o == order_id]

    async def add(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        by: UUID,
        kind: str,
        reason: str,
        text: str,
        severity: str = "",
    ) -> OrderNote:
        note = OrderNote(uuid4(), kind, reason, severity, text, "open", by, NOW)
        self.kept.append((order_id, note))
        return note

    async def system(
        self, tenant_id: UUID, order_id: UUID, *, by: UUID | None, kind: str, text: str
    ) -> None:
        note = OrderNote(uuid4(), kind, "", "", text, "closed", by or USER, NOW, source="orders")
        self.kept.append((order_id, note))

    async def close(self, tenant_id: UUID, order_id: UUID, note_id: UUID, *, by: UUID) -> None:
        self.kept = [
            (o, replace(n, state="closed", closed_by=by) if n.id == note_id else n)
            for o, n in self.kept
        ]


class Claims:
    def __init__(self) -> None:
        self.started: list[UUID] = []

    async def start(self, order: Order, *, by: UUID | None) -> ClaimStart:
        self.started.append(order.id)
        return ClaimStart((uuid4(),), "Order completed: 1 draft claim started.")


class Addresses:
    async def options(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[AddressOption]:
        return [
            AddressOption("main", "Main address", "1 Fixture Lane, Testville, ZZ 00000"),
            AddressOption("extra-0", "Work address", "2 Sample Road, Testville, ZZ 00000"),
        ]


class Warehouses:
    async def exists(self, tenant_id: UUID, location_id: UUID) -> bool:
        return location_id == WAREHOUSE


class Estimates:
    async def latest(self, order: Order) -> ShareView | None:
        return None

    async def estimate(self, order: Order, *, by: UUID) -> ShareView:
        return ShareView(uuid4(), NOW, 10000, 2000, 8000)


class FakeSummarizer:
    def __init__(self) -> None:
        self.asked: list[SummaryFacts] = []

    @property
    def configured(self) -> bool:
        return True

    async def summarize(self, facts: SummaryFacts) -> str:
        self.asked.append(facts)
        return f"Order {facts.order.number} is {facts.order.status}."


class Rig:
    def __init__(self) -> None:
        self.store = MemoryOrderStore()
        self.desk_store = MemoryDeskStore()
        self.locks = HeldLocks()
        self.notes = Notes()
        self.claims = Claims()
        self.summarizer = FakeSummarizer()
        self.follower = OrderMoveFollower(self.desk_store, notes=self.notes, claims=self.claims)
        self.service = OrderService(
            self.store,
            FixedLists(DEFAULT_LISTS),
            sources=CheckSources(FakeContacts({PERSON: ContactState(active=True, complete=True)})),
            watchers=(self.follower,),
            members=FakeMembers({USER, OTHER}),
            locks=self.locks,
            pricing=FixedPrices(),
            now=lambda: NOW,
        )
        self.draft_facts = DraftFacts()
        rig = self

        class _Drafts(DraftCheck):
            async def facts(self, order: Order) -> DraftFacts:
                return rig.draft_facts

        self.desk = OrderDeskService(
            self.desk_store,
            self.service,
            self.store,
            members=FakeMembers({USER, OTHER}),
            warehouses=Warehouses(),
            notes=self.notes,
            addresses=Addresses(),
            estimates=Estimates(),
            summarizer=self.summarizer,
            drafts=_Drafts(),
            pricing=FixedPrices(),
            now=lambda: NOW,
        )

    async def order(self, *codes: str, order_type: str = "CP") -> Order:
        return await self.service.add(
            TENANT,
            USER,
            OrderDraft(contact_id=PERSON, order_type=order_type),
            [ItemDraft(code) for code in codes],
        )


# ---- domain ------------------------------------------------------------------------------


def test_the_change_history_names_each_field_and_hides_the_medical_part() -> None:
    before = Order(
        id=uuid4(),
        tenant_id=TENANT,
        number="ORD-1",
        contact_id=PERSON,
        status="open",
        created_at=NOW,
        updated_at=NOW,
    )
    after = replace(before, needed_date="2026-12-10", owner_id=USER, updated_by=OTHER)
    ids = iter(UUID(int=n) for n in range(1, 10))
    found = changes_between(before, after, at=NOW, new_id=lambda: next(ids))
    assert [(c.field, c.before, c.after, c.by_user) for c in found] == [
        ("needed_date", "", "2026-12-10", OTHER),
        ("owner_id", "", str(USER), OTHER),
    ]


def test_a_call_stops_at_twelve_hours_and_a_note_rule_limits_types_and_reasons() -> None:
    call = Call(uuid4(), TENANT, uuid4(), USER, NOW)
    assert stopped(call, NOW + timedelta(minutes=3)).seconds == 180
    assert stopped(call, NOW + timedelta(days=2)).seconds == 12 * 3600
    rules = [NoteRule(TENANT, "CP", "GEN", ("Called",), reason_required=True)]
    check_note("CP", rules, "GEN", "Called")
    with pytest.raises(ValidationError):
        check_note("CP", rules, "OTHER", "")
    with pytest.raises(ValidationError):
        check_note("CP", rules, "GEN", "")
    check_note("BIPAP", rules, "ANY", "")  # No rule for that type, none for every type.


def test_only_an_empty_draft_a_person_made_may_be_deleted() -> None:
    draft = Order(
        id=uuid4(),
        tenant_id=TENANT,
        number="ORD-1",
        contact_id=PERSON,
        status="open",
        created_at=NOW,
        updated_at=NOW,
    )
    assert delete_refusal(draft, DraftFacts()) == ""
    assert "documents" in delete_refusal(draft, DraftFacts(documents=1))
    assert "cancel" in delete_refusal(replace(draft, status="done"), DraftFacts())
    with pytest.raises(ValidationError):
        clean_filter(statuses=["lost"])


# ---- the service ---------------------------------------------------------------------------


async def test_buckets_count_their_orders_and_list_them() -> None:
    rig = Rig()
    await rig.order("E0601")
    await rig.order("A7030", order_type="MI")
    bucket = await rig.desk.save_bucket(
        TENANT, USER, name="Open CPAP", filters=clean_filter(statuses=["open"], order_types=["CP"])
    )
    counted = await rig.desk.buckets(TENANT)
    assert [(c.bucket.name, c.count) for c in counted] == [("Open CPAP", 1)]
    _bucket, rows, total = await rig.desk.bucket_orders(TENANT, bucket.id)
    assert total == 1 and rows[0].order_type == "CP"
    with pytest.raises(ConflictError):
        await rig.desk.save_bucket(TENANT, USER, name="open cpap", filters=clean_filter())


async def test_a_new_line_takes_the_fee_schedule_price_and_each_save_is_kept() -> None:
    rig = Rig()
    order = await rig.order("E0601", "Z9999")
    assert [(i.code, i.charge_cents) for i in order.items] == [("E0601", 2500), ("Z9999", None)]
    assert (await rig.desk.duplicates(TENANT, PERSON, "CP"))[0].id == order.id
    assert await rig.desk.duplicates(TENANT, PERSON, "CP", leave_out=order.id) == []


async def test_a_record_someone_else_holds_is_read_only() -> None:
    rig = Rig()
    order = await rig.order("E0601")
    rig.locks.holder[order.id] = OTHER
    with pytest.raises(ConflictError, match="someone else is editing"):
        await rig.desk.set_owner(TENANT, USER, order.id, USER)
    with pytest.raises(ConflictError):
        await rig.service.assign(TENANT, USER, order.id, USER)
    moved = await rig.desk.set_owner(TENANT, OTHER, order.id, USER)
    assert moved.owner_id == USER


async def test_owner_warehouse_and_bulk_fields() -> None:
    rig = Rig()
    first = await rig.order("E0601")
    second = await rig.order("E0601")
    with pytest.raises(ValidationError):
        await rig.desk.set_warehouse(TENANT, USER, first.id, uuid4())
    placed = await rig.desk.set_warehouse(TENANT, USER, first.id, WAREHOUSE)
    assert placed.warehouse_id == WAREHOUSE
    rig.locks.holder[second.id] = OTHER
    results = await rig.desk.bulk_fields(
        TENANT,
        USER,
        [first.id, second.id],
        BulkFields(
            owner_id=USER,
            needed_date="2026-12-20",
            set_fields=frozenset({"owner_id", "needed_date"}),
        ),
    )
    assert [r.done for r in results] == [True, False]
    changed = await rig.store.get(TENANT, first.id)
    assert changed is not None and changed.owner_id == USER and changed.needed_date == "2026-12-20"


def test_details_clean_each_kind() -> None:
    assert clean_detail(ORDER_DETAILS["billing_setup_date"], "2026-12-05") == "2026-12-05"
    assert clean_detail(ORDER_DETAILS["stat"], "yes") == "Yes"
    assert clean_detail(ORDER_DETAILS["length_of_need"], "12.0") == "12"
    assert clean_detail(ORDER_DETAILS["dif_kind"], "revised") == "Revised"
    assert clean_detail(ORDER_DETAILS["vgm_confirmation"], "  a   b ") == "a b"
    for key, value in (
        ("billing_setup_date", "12/05/2026"),
        ("length_of_need", "120"),
        ("stat", "maybe"),
        ("technician_id", "not-an-id"),
        ("dif_kind", "Other"),
    ):
        with pytest.raises(ValidationError):
            clean_detail(ORDER_DETAILS[key], value)


async def test_details_change_only_what_is_named_and_name_the_fields_changed() -> None:
    rig = Rig()
    order = await rig.order("E0601", "A7030")
    item = str(order.items[0].id)
    saved = await rig.desk.save_details(
        TENANT,
        USER,
        order.id,
        {"technician_id": str(OTHER), "scheduling_instructions": "Call first.\nSide door."},
        {item: {"serial": "SN-1", "accept_assignment": "yes"}},
    )
    assert saved.values == {
        "technician_id": str(OTHER),
        "scheduling_instructions": "Call first.\nSide door.",
    }
    assert saved.items == {item: {"serial": "SN-1", "accept_assignment": "Yes"}}
    again = await rig.desk.save_details(TENANT, USER, order.id, {"technician_id": ""}, {})
    assert again.values == {"scheduling_instructions": "Call first.\nSide door."}
    assert again.items[item]["serial"] == "SN-1"
    lines = [c for c in rig.desk_store.change_rows if c.field == "details"]
    assert lines[0].after == (
        "Technician, Order / scheduling instructions, Serial number, Accept assignment"
    )
    assert lines[1].after == "Technician"
    assert all("SN-1" not in c.after for c in lines)
    with pytest.raises(ValidationError):
        await rig.desk.save_details(TENANT, USER, order.id, {"colour": "red"}, {})
    with pytest.raises(ValidationError):
        await rig.desk.save_details(TENANT, USER, order.id, {}, {str(uuid4()): {"serial": "x"}})
    rig.locks.holder[order.id] = OTHER
    with pytest.raises(ConflictError):
        await rig.desk.save_details(TENANT, USER, order.id, {"stat": "Yes"}, {})


async def test_a_draft_is_deleted_softly_and_anything_else_is_cancelled_instead() -> None:
    rig = Rig()
    full = await rig.order("E0601")
    with pytest.raises(ConflictError, match="items"):
        await rig.desk.delete(TENANT, USER, full.id, "made by mistake")
    empty = await rig.order()
    rig.draft_facts = DraftFacts(documents=1)
    with pytest.raises(ConflictError, match="documents"):
        await rig.desk.delete(TENANT, USER, empty.id, "made by mistake")
    rig.draft_facts = DraftFacts()
    with pytest.raises(ValidationError):
        await rig.desk.delete(TENANT, USER, empty.id, "  ")
    deleted = await rig.desk.delete(TENANT, USER, empty.id, "made by mistake")
    assert deleted.status == "cancelled" and deleted.deleted_by == USER
    texts = [n.text for n in await rig.notes.of_order(TENANT, empty.id)]
    assert "Order deleted as a draft: made by mistake" in texts
    # The duplicate warning and the order list leave it out.
    assert all(o.id != empty.id for o in await rig.desk.duplicates(TENANT, PERSON, "CP"))


async def test_completion_starts_the_claim_and_cancelling_writes_a_note() -> None:
    rig = Rig()
    order = await rig.order("E0601")
    await rig.service.move(TENANT, order.id, "done", by=USER, run_checks=False)
    assert rig.claims.started == [order.id]
    assert any("draft claim" in n.text for n in await rig.notes.of_order(TENANT, order.id))
    other = await rig.order("E0601")
    rig.desk_store.desk_settings = DeskSettings(start_claim_on_completion=False)
    await rig.service.move(TENANT, other.id, "done", by=USER, run_checks=False)
    assert rig.claims.started == [order.id]
    third = await rig.order("E0601")
    await rig.service.move(TENANT, third.id, "cancelled", by=USER, reason="not needed")
    notes = await rig.notes.of_order(TENANT, third.id)
    assert [(n.kind, n.text) for n in notes] == [("ORN0004", "Order cancelled (was open).")]


async def test_calls_notes_custom_fields_address_estimate_and_summary() -> None:
    rig = Rig()
    order = await rig.order("E0601")
    other = await rig.order("E0601")
    await rig.desk.start_call(TENANT, USER, order.id)
    await rig.desk.start_call(TENANT, USER, other.id)  # Stops the first.
    log = await rig.desk.calls(TENANT, USER, order.id)
    assert log.calls[0].ended_at is not None and log.running is not None
    with pytest.raises(ConflictError):
        await rig.desk.stop_call(TENANT, USER, order.id)
    await rig.desk.stop_call(TENANT, USER, other.id)

    rig.desk_store.rules = [NoteRule(TENANT, "", "GEN")]
    with pytest.raises(ValidationError):
        await rig.desk.add_note(TENANT, USER, order.id, kind="X", reason="", text="hello")
    note = await rig.desk.add_note(TENANT, USER, order.id, kind="GEN", reason="", text="hello")
    await rig.desk.close_note(TENANT, USER, order.id, note.id)
    view = await rig.desk.notes(TENANT, order.id)
    assert [n.text for n in view.closed] == ["hello"] and view.open == []

    await rig.desk.save_custom_field(
        TENANT, USER, key="po_number", label="PO number", kind="text", required=True
    )
    with pytest.raises(ValidationError):
        await rig.desk.save_custom_values(TENANT, USER, order.id, {"po_number": ""})
    with pytest.raises(ValidationError):
        await rig.desk.save_custom_values(TENANT, USER, order.id, {"nope": "1"})
    saved = await rig.desk.save_custom_values(TENANT, USER, order.id, {"po_number": "PO-7"})
    assert saved.values == {"po_number": "PO-7"} and saved.missing == ()

    with pytest.raises(ValidationError):
        await rig.desk.choose_delivery_address(TENANT, USER, order.id, "extra-9")
    chosen = await rig.desk.choose_delivery_address(TENANT, USER, order.id, "extra-0")
    assert chosen.chosen is not None and chosen.chosen.address.startswith("2 Sample Road")

    estimate = await rig.desk.make_estimate(TENANT, USER, order.id)
    assert estimate.patient_cents == 2000

    said = await rig.desk.summary(TENANT, order.id)
    assert said.startswith(f"Order {order.number}")
    facts = rig.summarizer.asked[0]
    assert ("PO number", "PO-7") in facts.custom
    assert "Items: E0601 x1" in facts_text(facts)


async def test_without_a_model_the_summary_says_it_is_not_switched_on() -> None:
    rig = Rig()
    order = await rig.order("E0601")
    desk = OrderDeskService(rig.desk_store, rig.service, rig.store, now=lambda: NOW)
    with pytest.raises(ServiceUnavailableError):
        await desk.summary(TENANT, order.id)


# ---- edit locks ------------------------------------------------------------------------------


class MemoryLocks:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, UUID], EditLock] = {}

    async def get(
        self, tenant_id: UUID, record_type: str, record_id: UUID, *, for_update: bool = False
    ) -> EditLock | None:
        return self.rows.get((record_type, record_id))

    async def claim(self, lock: EditLock, now: datetime) -> bool:
        found = self.rows.get((lock.record_type, lock.record_id))
        if found is not None and found.live(now) and found.held_by != lock.held_by:
            return False
        self.rows[(lock.record_type, lock.record_id)] = lock
        return True

    async def put(self, lock: EditLock) -> None:
        self.rows[(lock.record_type, lock.record_id)] = lock

    async def remove(self, tenant_id: UUID, record_type: str, record_id: UUID) -> None:
        self.rows.pop((record_type, record_id), None)


async def test_edit_locks_take_keep_lapse_release_and_take_over() -> None:
    clock = [NOW]
    locks = EditLocks(MemoryLocks(), seconds=120, now=lambda: clock[0])
    record = uuid4()
    mine = await locks.try_lock(TENANT, "order", record, USER)
    assert mine.mine
    theirs = await locks.try_lock(TENANT, "order", record, OTHER)
    assert not theirs.mine and theirs.lock is not None and theirs.lock.held_by == USER
    assert await locks.held_by_other(TENANT, "order", record, OTHER) == USER
    assert await locks.held_by_other(TENANT, "order", record, USER) is None

    clock[0] = NOW + timedelta(seconds=100)
    kept = await locks.heartbeat(TENANT, "order", record, USER)
    assert kept.lock is not None and kept.lock.expires_at == clock[0] + timedelta(seconds=120)

    clock[0] = clock[0] + timedelta(seconds=121)  # Lapsed: free for anyone.
    assert await locks.held_by_other(TENANT, "order", record, OTHER) is None
    assert (await locks.try_lock(TENANT, "order", record, OTHER)).mine

    taken = await locks.take_over(TENANT, "order", record, USER)
    assert taken.mine and taken.lock is not None and taken.lock.taken_from == OTHER
    with pytest.raises(ConflictError):
        await locks.take_over(TENANT, "order", record, USER)
    await locks.release(TENANT, "order", record, OTHER)  # Not theirs: left alone.
    assert (await locks.state(TENANT, "order", record, OTHER)).held
    await locks.release(TENANT, "order", record, USER)
    assert not (await locks.state(TENANT, "order", record, OTHER)).held
    with pytest.raises(ValidationError):
        await locks.try_lock(TENANT, "invoice", record, USER)
