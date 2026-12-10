"""The wave 2 order checks: possible FDA recalls of the units on an order, the safety
checklist (home safety, setup, education), "setup missing" for medical organizations
only, and approved custom checks on the move they name. All names and numbers are
invented."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.safety import SafetyChecklistService
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.domain.checks import (
    MEDICAL_ONLY,
    REGISTRY,
    SETUP_CHECK,
    SETUP_SOURCE,
    ContactState,
    Result,
    Severity,
)
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.orders import Order, OrderStatus
from connect.modules.orders.domain.safety import (
    RecallNotice,
    SafetyChecklist,
    UnitOnOrder,
    confirm,
    describe_hits,
    match_recalls,
)
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeCoverage,
    FakeDocuments,
    FixedLists,
    MemoryOrderStore,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
NOW = datetime(2026, 12, 6, 9, tzinfo=UTC)
TODAY = date(2026, 12, 6)


# ---- the domain -------------------------------------------------------------------------


def _unit(**kw: str) -> UnitOnOrder:
    base = {
        "item_code": "E0601",
        "item_name": "Example Breeze Pump",
        "manufacturer": "Sample Devices Inc",
    }
    return UnitOnOrder(**(base | kw))


def _notice(**kw: object) -> RecallNotice:
    base: dict[str, object] = {
        "key": "Z-0001-2026",
        "title": "Example Breeze Pump recall",
        "firm": "Sample Devices, Inc.",
        "product_description": "Breeze pump, model 9",
        "code_info": "Serial numbers SN-0042, SN-0043",
        "status": "Ongoing",
    }
    return RecallNotice(**(base | kw))  # type: ignore[arg-type]


def test_a_recall_naming_the_units_serial_is_the_strongest_match() -> None:
    hits = match_recalls([_unit(serial="sn0042")], [_notice()], TODAY)
    assert [h.strength for h in hits] == ["lot_or_serial"]
    assert describe_hits(hits) == ("E0601: FDA recall Z-0001-2026 lists its lot or serial",)


def test_a_recall_naming_the_product_matches_without_a_number() -> None:
    hits = match_recalls([_unit(serial="OTHER9")], [_notice()], TODAY)
    assert [h.strength for h in hits] == ["product"]


def test_no_match_without_the_maker_or_for_a_closed_recall() -> None:
    assert match_recalls([_unit(manufacturer="")], [_notice()], TODAY) == ()
    assert match_recalls([_unit(manufacturer="Other Maker")], [_notice()], TODAY) == ()
    closed = _notice(status="Terminated")
    assert match_recalls([_unit(serial="SN-0042")], [closed], TODAY) == ()
    ended = _notice(ended_on=date(2026, 1, 1))
    assert match_recalls([_unit(serial="SN-0042")], [ended], TODAY) == ()


def test_confirming_stamps_each_part_and_education_needs_a_topic() -> None:
    first = confirm(
        None,
        tenant_id=TENANT,
        order_id=PERSON,
        by=USER,
        at=NOW,
        home_safety_checked=True,
        setup_completed=False,
        education_given=False,
        education_topics=[],
        note="",
    )
    assert first.home_safety_by == USER and first.setup_by is None
    with pytest.raises(ValidationError):
        confirm(
            first,
            tenant_id=TENANT,
            order_id=PERSON,
            by=USER,
            at=NOW,
            home_safety_checked=True,
            setup_completed=True,
            education_given=True,
            education_topics=[],
            note="",
        )


# ---- the service ------------------------------------------------------------------------


@dataclass
class FakeRecalls:
    found: tuple[str, ...] | None = ()

    async def recalled(self, order: Order) -> tuple[str, ...] | None:
        return self.found


@dataclass
class MemoryChecklists:
    kept: dict[UUID, SafetyChecklist] = field(default_factory=dict[UUID, SafetyChecklist])

    async def get(self, tenant_id: UUID, order_id: UUID) -> SafetyChecklist | None:
        return self.kept.get(order_id)

    async def save(self, checklist: SafetyChecklist) -> None:
        self.kept[checklist.order_id] = checklist


@dataclass
class FakeSetup:
    is_medical: bool = True
    level: Severity | None = "warning"
    gaps: tuple[str, ...] = ()

    async def default(self, tenant_id: UUID) -> Severity | None:
        return self.level if self.is_medical else None

    async def medical(self, tenant_id: UUID) -> bool:
        return self.is_medical

    async def missing(self, order: Order) -> tuple[str, ...]:
        return self.gaps


@dataclass
class FakeCustom:
    results_by_move: dict[OrderStatus | None, tuple[Result, ...]] = field(
        default_factory=dict[OrderStatus | None, tuple[Result, ...]]
    )
    asked: list[OrderStatus | None] = field(default_factory=list[OrderStatus | None])

    async def results(self, order: Order, status: OrderStatus | None) -> tuple[Result, ...]:
        self.asked.append(status)
        return self.results_by_move.get(status, ())


class Rig:
    def __init__(
        self,
        *,
        setup: FakeSetup | None = None,
        custom: FakeCustom | None = None,
        recalls: FakeRecalls | None = None,
    ) -> None:
        self.store = MemoryOrderStore()
        self.checklists = MemoryChecklists()
        self.service = OrderService(
            self.store,
            FixedLists(DEFAULT_LISTS),
            sources=CheckSources(
                FakeContacts({PERSON: ContactState(active=True, complete=True)}),
                FakeCoverage(),
                FakeDocuments(),
                recalls=recalls,
                checklist=self.checklists,
                setup=setup,
                custom=custom,
            ),
            now=lambda: NOW,
        )
        self.safety = SafetyChecklistService(self.store, self.checklists, now=lambda: NOW)

    async def order(self) -> UUID:
        draft = OrderDraft(contact_id=PERSON, order_type="CP", self_pay=True)
        return (await self.service.add(TENANT, USER, draft, [ItemDraft("E0601")])).id


def _by_key(results: tuple[Result, ...]) -> dict[str, Result]:
    return {r.key: r for r in results}


async def test_new_checks_show_as_information_and_never_pass_unconnected() -> None:
    rig = Rig()
    found = _by_key((await rig.service.run_checks(TENANT, await rig.order())).results)
    assert found["recalls_clear"].state == "failed"
    assert found["recalls_clear"].severity == "information"
    assert found["home_safety_checked"].detail == "not confirmed on the order's safety checklist"


async def test_setup_missing_is_never_shown_outside_healthcare() -> None:
    for rig in (Rig(), Rig(setup=FakeSetup(is_medical=False, gaps=("Billing NPI",)))):
        order_id = await rig.order()
        found = _by_key((await rig.service.run_checks(TENANT, order_id)).results)
        assert not set(found) & MEDICAL_ONLY
        choice = await rig.service.explain_checks(TENANT, order_id)
        assert all(c.setting.key != SETUP_CHECK for c in choice.chosen)


async def test_setup_missing_is_a_warning_by_default_for_a_medical_organization() -> None:
    rig = Rig(setup=FakeSetup(gaps=("Billing NPI (/app/setup)",)))
    order_id = await rig.order()
    choice = await rig.service.explain_checks(TENANT, order_id)
    setup = next(c for c in choice.chosen if c.setting.key == SETUP_CHECK)
    assert setup.setting.severity == "warning" and setup.source == SETUP_SOURCE
    found = _by_key((await rig.service.run_checks(TENANT, order_id)).results)
    assert found[SETUP_CHECK].state == "failed"
    assert found[SETUP_CHECK].severity == "warning"
    assert "Billing NPI" in found[SETUP_CHECK].detail
    # A warning never blocks the move.
    moved = await rig.service.move(TENANT, order_id, "done", by=USER)
    assert moved.order.status == "done"


async def test_switched_off_setup_check_is_not_chosen() -> None:
    rig = Rig(setup=FakeSetup(level=None, gaps=("Billing NPI",)))
    choice = await rig.service.explain_checks(TENANT, await rig.order())
    assert all(c.setting.key != SETUP_CHECK for c in choice.chosen)


async def test_a_confirmed_checklist_passes_its_checks() -> None:
    rig = Rig()
    order_id = await rig.order()
    await rig.safety.save(
        TENANT,
        order_id,
        USER,
        home_safety_checked=True,
        setup_completed=True,
        education_given=True,
        education_topics=["operation", "cleaning"],
    )
    found = _by_key((await rig.service.run_checks(TENANT, order_id)).results)
    for key in ("home_safety_checked", "setup_completed", "education_given"):
        assert found[key].state == "passed", key


async def test_a_closed_orders_checklist_is_read_only() -> None:
    rig = Rig()
    order_id = await rig.order()
    await rig.service.move(TENANT, order_id, "done", by=USER)
    with pytest.raises(ConflictError):
        await rig.safety.save(
            TENANT,
            order_id,
            USER,
            home_safety_checked=True,
            setup_completed=False,
            education_given=False,
            education_topics=[],
        )


async def test_a_possible_recall_fails_the_recall_check_for_a_person_to_confirm() -> None:
    rig = Rig(recalls=FakeRecalls(("E0601: FDA recall Z-1 (maker and name)",)))
    found = _by_key((await rig.service.run_checks(TENANT, await rig.order())).results)
    assert found["recalls_clear"].state == "failed"
    assert found["recalls_clear"].detail.startswith("possible recall, a person confirms")


async def test_custom_checks_are_shown_and_an_error_blocks_only_the_move_it_names() -> None:
    blocking = Result("custom.rx_first", "Rx before delivery", "error", "failed", "after")
    custom = FakeCustom({None: (blocking,), "done": (blocking,)})
    rig = Rig(custom=custom)
    order_id = await rig.order()
    shown = _by_key((await rig.service.run_checks(TENANT, order_id)).results)
    assert shown["custom.rx_first"].state == "failed"
    # Putting the order on hold is not the move the check names: it is not blocked.
    held = await rig.service.move(TENANT, order_id, "on_hold", by=USER, reason="waiting")
    assert held.order.status == "on_hold"
    with pytest.raises(ConflictError, match="Rx before delivery"):
        await rig.service.move(TENANT, order_id, "done", by=USER)
    assert custom.asked == [None, "on_hold", "done"]


def test_the_registry_keeps_every_earlier_check_first() -> None:
    keys = [c.key for c in REGISTRY]
    # Wave 3 adds its checks after these five; they stay together and in order.
    wave2 = ["recalls_clear", "home_safety_checked", "setup_completed", "education_given"]
    start = keys.index("recalls_clear")
    assert keys[start : start + 5] == [*wave2, SETUP_CHECK]
    assert SETUP_CHECK in MEDICAL_ONLY
