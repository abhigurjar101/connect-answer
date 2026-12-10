"""Orders in memory: adding and changing an order and its items, the medical part, the
status moves by the table with their history, the reopen guard, and the order checks with
their settings. All names and numbers are invented."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.orders.application.merges import FollowContactMerges
from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.service import (
    ItemDraft,
    LineDraft,
    OrderDraft,
    OrderService,
)
from connect.modules.orders.domain.checks import MEDICAL_ONLY, REGISTRY, ContactState
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeCoverage,
    FakeDocuments,
    FakePayerChecks,
    FixedLists,
    MemoryOrderStore,
    Refuse,
)
from connect.modules.reference.domain.lists import ListDef, Option
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.messaging.business_events import OutboxBusinessEvents

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
SECOND = UUID("66666666-6666-4666-8666-666666666662")
NOW = datetime(2026, 11, 28, 9, tzinfo=UTC)

PRICE_TYPES = ListDef(
    owner="intake",
    key="price_type",
    label="Rental or purchase",
    group="Order",
    options=(Option("PUR", "Purchase"), Option("RENT", "Rental")),
)


class Rig:
    def __init__(self, *, reopen: Refuse | None = None) -> None:
        self.store = MemoryOrderStore()
        self.contacts = FakeContacts({PERSON: ContactState(active=True, complete=True)})
        self.coverage = FakeCoverage()
        self.documents = FakeDocuments()
        self.payers = FakePayerChecks()
        self.outbox: list[tuple[str, Mapping[str, object]]] = []
        self.service = OrderService(
            self.store,
            FixedLists((*DEFAULT_LISTS, PRICE_TYPES)),
            sources=CheckSources(self.contacts, self.coverage, self.documents, self.payers),
            reopen=reopen,
            business=OutboxBusinessEvents(self),
            now=lambda: NOW,
        )

    def append(
        self,
        *,
        tenant_id: UUID | None,
        event_type: str,
        payload: Mapping[str, object],
        occurred_at: datetime,
    ) -> UUID:
        """The tenant's outbox: what Connect Intelligence would be told."""
        self.outbox.append((event_type, payload))
        return uuid4()

    async def order(self, *items: str, self_pay: bool = False) -> UUID:
        draft = OrderDraft(contact_id=PERSON, order_type="CP", self_pay=self_pay)
        added = await self.service.add(TENANT, USER, draft, [ItemDraft(code) for code in items])
        return added.id


async def test_an_order_is_added_changed_and_its_items_kept_apart_from_its_medical_part() -> None:
    rig = Rig()
    order = await rig.service.add(
        TENANT,
        USER,
        OrderDraft(contact_id=PERSON, order_type="CP", needed_date="2026-12-03"),
        [ItemDraft("e0601", 1, price_type="RENT"), ItemDraft("A7030", 2)],
    )
    assert (order.number, order.status, order.source) == ("ORD-000001", "open", "person")
    assert [i.code for i in order.items] == ["E0601", "A7030"]
    with pytest.raises(ValidationError):
        await rig.service.add(TENANT, USER, OrderDraft(contact_id=PERSON, order_type="ZZ"))
    with pytest.raises(ValidationError):
        await rig.service.add_item(TENANT, USER, order.id, ItemDraft("A7030"))

    added = await rig.service.add_item(TENANT, USER, order.id, ItemDraft("A7034", 3))
    mask = added.items[2]
    changed = await rig.service.change_item(TENANT, USER, order.id, mask.id, ItemDraft("A7034", 4))
    assert changed.items[2].quantity == 4 and changed.items[2].id == mask.id

    medical = await rig.service.put_medical(
        TENANT,
        USER,
        order.id,
        [
            LineDraft(mask.id, ("g47.33",), "Fixture note"),
            LineDraft(order.items[0].id, ("R06.83",)),
        ],
        "Fixture necessity",
    )
    assert [line.item_id for line in medical.medical.lines] == [order.items[0].id, mask.id]
    assert medical.medical.diagnoses == ("R06.83", "G47.33")
    removed = await rig.service.remove_item(TENANT, USER, order.id, mask.id)
    assert [line.item_id for line in removed.medical.lines] == [order.items[0].id]
    assert removed.medical.necessity == "Fixture necessity"

    # Another organization's order is not found.
    with pytest.raises(NotFoundError):
        await rig.service.existing(OTHER, order.id)


async def test_status_moves_follow_the_table_and_keep_their_history() -> None:
    rig = Rig()
    order_id = await rig.order("E0601")
    with pytest.raises(ValidationError):
        await rig.service.move(TENANT, order_id, "on_hold", by=USER)
    await rig.service.move(TENANT, order_id, "on_hold", by=USER, reason="Waiting on the doctor")
    await rig.service.move(TENANT, order_id, "open", by=USER)
    done = await rig.service.move(TENANT, order_id, "done", by=USER)
    assert done.order.status == "done" and done.order.status_changed_at == NOW
    with pytest.raises(ConflictError):
        await rig.service.move(TENANT, order_id, "cancelled", by=USER, reason="x")
    with pytest.raises(ConflictError):
        await rig.service.change(TENANT, USER, order_id, OrderDraft(contact_id=PERSON))
    with pytest.raises(ValidationError):
        await rig.service.move(TENANT, order_id, "open", by=USER)
    await rig.service.move(TENANT, order_id, "open", by=USER, reason="Delivered the wrong size")
    history = await rig.service.history(TENANT, order_id)
    assert [(m.from_status, m.to_status) for m in history] == [
        (None, "open"),
        ("open", "on_hold"),
        ("on_hold", "open"),
        ("open", "done"),
        ("done", "open"),
    ]
    # Connect Intelligence is told of each move made (not of the refused ones): ids and
    # codes only.
    moves = [payload for kind, payload in rig.outbox if kind == "orders.status_moved"]
    assert [m["code"] for m in moves] == ["on_hold", "open", "done", "open"]
    assert moves[0]["record_id"] == str(order_id) and moves[0]["actor_kind"] == "person"
    assert moves[0]["subject"] == "order_type:CP"
    assert history[1].reason == "Waiting on the doctor" and history[1].by_user == USER


async def test_a_completed_order_is_reopened_only_when_nothing_downstream_refuses() -> None:
    rig = Rig(reopen=Refuse())
    order_id = await rig.order("E0601")
    await rig.service.move(TENANT, order_id, "done", by=USER)
    with pytest.raises(ConflictError, match="a claim exists"):
        await rig.service.move(TENANT, order_id, "open", by=USER, reason="Reopen")
    # A cancelled order is not completed: the guard is not asked.
    other = await rig.order("A7030")
    await rig.service.move(TENANT, other, "cancelled", by=USER, reason="Patient declined")
    await rig.service.move(TENANT, other, "open", by=USER, reason="Patient called back")


async def test_errors_block_a_move_warnings_do_not_and_self_pay_skips_insurance() -> None:
    rig = Rig()
    await rig.service.save_check_settings(
        TENANT,
        USER,
        "CP",
        "done",
        [
            ("items_present", "error", ()),
            ("policy_present", "error", ()),
            ("prescriber_present", "warning", ()),
            ("documents_present", "error", ("CN",)),
        ],
    )
    order_id = await rig.order("E0601")
    with pytest.raises(ConflictError, match="insurance policy"):
        await rig.service.move(TENANT, order_id, "done", by=USER)
    rig.coverage.policies.add(PERSON)
    with pytest.raises(ConflictError, match="missing: CN"):
        await rig.service.move(TENANT, order_id, "done", by=USER)
    rig.documents.kinds_of[order_id] = frozenset({"CN"})
    moved = await rig.service.move(TENANT, order_id, "done", by=USER)
    assert [r.key for r in moved.outcome.warnings] == ["prescriber_present"]
    # Connect Intelligence is told the warning failed and the person moved on past it.
    told = [(kind, p["code"]) for kind, p in rig.outbox if kind.startswith("orders.check_")]
    assert told == [
        ("orders.check_failed", "prescriber_present"),
        ("orders.check_overridden", "prescriber_present"),
    ]

    # The contact pays: the policy check is skipped and never asked.
    rig.coverage.policies.clear()
    rig.coverage.asked.clear()
    paying = await rig.order("A7030", self_pay=True)
    rig.documents.kinds_of[paying] = frozenset({"CN"})
    skipped = await rig.service.move(TENANT, paying, "done", by=USER)
    assert {r.key: r.state for r in skipped.outcome.results}["policy_present"] == "skipped"
    assert rig.coverage.asked == []

    # A module's own move is not held by the checks.
    unchecked = await rig.order()
    await rig.service.move(TENANT, unchecked, "done", by_module="intake", run_checks=False)


async def test_a_payer_s_own_checks_replace_the_type_s_for_the_statuses_it_names() -> None:
    rig = Rig()
    await rig.service.save_check_settings(
        TENANT, USER, "CP", "done", [("prescriber_present", "error", ())]
    )
    rig.payers.set(
        "P1",
        {
            "statuses": {
                "done": [
                    {"key": "items_present", "severity": "error"},
                    {"key": "prescriber_present", "severity": "warning"},
                ],
                "on_hold": [],
            }
        },
    )
    order_id = await rig.order()
    # No primary policy: the type's settings hold the move.
    with pytest.raises(ConflictError, match="ordering it"):
        await rig.service.move(TENANT, order_id, "done", by=USER)
    # The primary policy is with P1: the payer's checks apply instead of the type's.
    rig.coverage.payers[PERSON] = "P1"
    with pytest.raises(ConflictError, match="no item"):
        await rig.service.move(TENANT, order_id, "done", by=USER)
    outcome = await rig.service.run_checks(TENANT, order_id)
    severities = {r.key: r.severity for r in outcome.results}
    assert severities["prescriber_present"] == "warning" and severities["items_present"] == "error"
    filled = await rig.order("E0601")
    moved = await rig.service.move(TENANT, filled, "done", by=USER)
    assert [r.key for r in moved.outcome.warnings] == ["prescriber_present"]
    # Another payer with no rule of its own: the type's settings apply.
    rig.coverage.payers[PERSON] = "P2"
    with pytest.raises(ConflictError):
        await rig.service.move(TENANT, order_id, "done", by=USER)
    # A self-pay order has no payer: its type's settings apply.
    rig.coverage.payers[PERSON] = "P1"
    paying = await rig.order("E0601", self_pay=True)
    with pytest.raises(ConflictError, match="ordering it"):
        await rig.service.move(TENANT, paying, "done", by=USER)
    with pytest.raises(ValidationError):
        rig.payers.set("P1", {"statuses": {"done": [{"key": "order_forms_present"}]}})
    with pytest.raises(ValidationError):
        rig.payers.set("P1", {"statuses": {"shipped": []}})


async def test_checks_show_every_check_and_never_run_on_a_completed_order() -> None:
    rig = Rig()
    order_id = await rig.order("E0601")
    outcome = await rig.service.run_checks(TENANT, order_id)
    states = {r.key: r.state for r in outcome.results}
    # Checks for medical organizations only are not shown without Healthcare Core.
    assert set(states) == {c.key for c in REGISTRY} - MEDICAL_ONLY
    assert states["items_present"] == "passed" and states["prescriber_present"] == "failed"
    forms = next(r for r in outcome.results if r.key == "order_forms_present")
    assert (forms.state, forms.detail) == ("failed", "not connected")
    assert not outcome.blocked  # nothing is an error unless the settings say so
    await rig.service.move(TENANT, order_id, "done", by=USER)
    assert (await rig.service.run_checks(TENANT, order_id)).frozen


async def test_check_settings_refuse_unknown_and_doubled_checks() -> None:
    rig = Rig()
    for rows in (
        [("nope", "error", ())],
        [("items_present", "error", ()), ("items_present", "warning", ())],
        [("items_present", "fatal", ())],
        [("documents_present", "error", ())],
    ):
        with pytest.raises(ValidationError):
            await rig.service.save_check_settings(TENANT, USER, "", "done", rows)
    saved = await rig.service.save_check_settings(
        TENANT, USER, "", "on_hold", [("contact_complete", "warning", ())]
    )
    assert saved.order_type == "" and saved.checks[0].severity == "warning"


async def test_a_merge_moves_the_orders_to_the_contact_kept() -> None:
    rig = Rig()
    order_id = await rig.order("E0601")
    await FollowContactMerges(rig.store).contact_merged(TENANT, SECOND, PERSON)
    assert (await rig.service.existing(TENANT, order_id)).contact_id == SECOND


async def test_the_setup_day_must_be_inside_an_approved_authorization() -> None:
    rig = Rig()
    await rig.service.save_check_settings(
        TENANT, USER, "CP", "done", [("authorization_dates", "error", ())]
    )
    plain = await rig.order("A7030")
    await rig.service.move(TENANT, plain, "done", by=USER)  # no item needs one
    added = await rig.service.add(
        TENANT,
        USER,
        OrderDraft(contact_id=PERSON, order_type="CP", needed_date="2026-12-03"),
        [ItemDraft("E0601", authorization_required=True)],
    )
    with pytest.raises(ConflictError, match="outside every approved authorization"):
        await rig.service.move(TENANT, added.id, "done", by=USER)
    rig.coverage.authorized.add(added.id)
    await rig.service.move(TENANT, added.id, "done", by=USER)
    assert "authorization_dates" in rig.coverage.asked
