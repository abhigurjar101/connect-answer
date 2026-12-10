"""Reopening a closed order (owner decision, 1 December 2026; wireframe W2): a manager,
within 90 days of its closing, with a reason; an audit entry with ids only; documents can
be filed on it again and it is qualified again. All data is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest

from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.queues import QueueDesk
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.order_overlap import FaxFacts, order_overlaps
from connect.modules.intake.domain.orders import Order, OrderItem
from connect.modules.intake.domain.queue import case_status
from connect.modules.intake.domain.reopen import REOPEN_DAYS, reopen_rule
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ValidationError,
)

MANAGER = Actor(USER, administrator=True)
MEMBER = Actor(UUID("44444444-4444-4444-8444-444444444444"), administrator=False)
REASON = "Chart notes for Testa Sampleton arrived late"
"""A reason may hold patient words: it must never reach the audit log or the activity."""


class Audit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)


def _desk(world: World, audit: Audit | None = None) -> QueueDesk:
    desk = IntakeDesk(world.store, world.engine, files=world.files)
    return QueueDesk(world.store, world.engine, desk, audit=audit, now=lambda: world.clock)


async def _finished(world: World, *, days_ago: int = 10, state: str = "done") -> Case:
    """A clean order, then made finished (or cancelled) `days_ago` days back."""
    case = await world.one(CPAP_FAX)
    assert case.order_id is not None
    closed_at = NOW - timedelta(days=days_ago)
    order = world.store.orders[case.order_id]
    world.store.orders[order.id] = replace(
        order,
        state=state,  # type: ignore[arg-type]
        closed_at=closed_at,
    )
    finished = replace(
        world.case(case),
        stage="done",
        state="done",
        wait_until=None,
        waiting_for="",
        step_since=closed_at,
        updated_at=closed_at,
    )
    world.store.cases[case.id] = finished
    return finished


# ---- the rule ---------------------------------------------------------------------------


async def test_the_rule_manager_within_90_days_and_never_a_cancelled_order() -> None:
    world = World()
    case = await _finished(world, days_ago=REOPEN_DAYS)
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    allowed = reopen_rule(case, order, NOW, manager=True)
    assert allowed.closed and allowed.allowed and "A reason is required" in allowed.why
    member = reopen_rule(case, order, NOW, manager=False)
    assert member.closed and not member.allowed and "Only a manager" in member.why
    late = reopen_rule(case, order, NOW + timedelta(days=1), manager=True)
    assert not late.allowed and "more than 90 days ago" in late.why
    cancelled = reopen_rule(case, replace(order, state="cancelled"), NOW, manager=True)
    assert cancelled.closed and not cancelled.allowed and "cancelled" in cancelled.why.lower()
    opened = reopen_rule(None, replace(order, state="open", closed_at=None), NOW, manager=True)
    assert not opened.closed and not opened.allowed


def test_a_closed_order_in_the_match_says_a_manager_may_reopen_it() -> None:
    def order(state: str) -> Order:
        return Order(
            id=UUID(int=7),
            tenant_id=TENANT,
            patient_id=UUID(int=1),
            number="SO-7",
            items=(OrderItem("E0601"),),
            state=state,  # type: ignore[arg-type]
            new_setup=True,
            created_at=NOW,
        )

    fax = FaxFacts(frozenset({"E0601"}))
    closed = order_overlaps(fax, NOW, [order("done")], days=30)[0]
    assert closed.reason == "Closed. Documents cannot be filed on it unless a manager reopens it."
    cancelled = order_overlaps(fax, NOW, [order("cancelled")], days=30)[0]
    assert "cannot be reopened" in cancelled.reason


# ---- reopening --------------------------------------------------------------------------


async def test_a_manager_reopens_a_finished_order_with_a_reason_and_the_audit_has_ids_only() -> (
    None
):
    world = World()
    case = await _finished(world)
    audit = Audit()
    desk = _desk(world, audit)
    assert (await desk.reopen_rule(TENANT, MANAGER, case.id)).allowed

    done = await desk.reopen(TENANT, MANAGER, case.order_id, reason=f"  {REASON}  ")  # pyright: ignore[reportArgumentType]
    assert done.order.state == "open" and done.order.closed_at is None
    after = world.case(case)
    assert after.state == "waiting" and case_status(after).key == "reopened"
    # Its checks ran again, and were kept.
    assert after.checks_run is not None and after.checks_run.by_person
    said = world.said(after)
    assert f"A manager reopened order {done.order.number}." in said
    assert not any("Testa" in line for line in said)
    # The reason is a sealed note on the case.
    notes = [n for n in world.store.note_rows.values() if n.case_id == case.id]
    assert [n.text for n in notes] == [f"Why the order was reopened: {REASON}"]
    # The audit entry: ids and the reason's length, never the words.
    assert len(audit.entries) == 1
    entry = audit.entries[0]
    assert entry.action == "intake.order.reopened" and entry.actor_id == USER
    assert entry.target_type == "intake_order" and entry.target_id == str(case.order_id)
    assert entry.detail == {"case": str(case.id), "reason_length": len(REASON), "closed_days": 10}
    assert "Testa" not in entry.detail_json()
    # Open now: there is nothing more to reopen.
    with pytest.raises(ConflictError, match="open"):
        await desk.reopen(TENANT, MANAGER, case.order_id, reason="again")  # pyright: ignore[reportArgumentType]


async def test_reopening_is_refused_after_90_days_for_a_member_cancelled_or_without_reason() -> (
    None
):
    world = World()
    late = await _finished(world, days_ago=REOPEN_DAYS + 1)
    audit = Audit()
    desk = _desk(world, audit)
    order_id = late.order_id
    assert order_id is not None
    with pytest.raises(ConflictError, match="more than 90 days"):
        await desk.reopen(TENANT, MANAGER, order_id, reason=REASON)
    with pytest.raises(PermissionDeniedError, match="only a manager"):
        await desk.reopen(TENANT, MEMBER, order_id, reason=REASON)
    rule = await desk.reopen_rule(TENANT, MEMBER, late.id)
    assert rule.closed and not rule.allowed

    world = World()
    cancelled = await _finished(world, state="cancelled")
    desk = _desk(world, audit)
    with pytest.raises(ConflictError, match="cancelled order cannot be reopened"):
        await desk.reopen(TENANT, MANAGER, cancelled.order_id, reason=REASON)  # pyright: ignore[reportArgumentType]
    world = World()
    finished = await _finished(world)
    desk = _desk(world, audit)
    with pytest.raises(ValidationError, match="say why"):
        await desk.reopen(TENANT, MANAGER, finished.order_id, reason="   ")  # pyright: ignore[reportArgumentType]
    assert audit.entries == []
    assert world.store.orders[finished.order_id].state == "done"  # pyright: ignore[reportArgumentType]


async def test_documents_are_filed_on_a_reopened_order_and_it_is_qualified_again() -> None:
    world = World()
    case = await _finished(world)
    order_id = case.order_id
    assert order_id is not None
    desk = _desk(world)
    await desk.reopen(TENANT, MANAGER, order_id, reason=REASON)
    runs = sum(line.startswith("Rules run:") for line in world.said(world.case(case)))

    filed = await world.one(CPAP_FAX)
    assert filed.state == "closed" and filed.filed_on == order_id
    target = world.case(case)
    assert any("filed on it" in line for line in world.said(target))
    # Qualification and the Rx checks ran again and were kept.
    assert sum(line.startswith("Rules run:") for line in world.said(target)) == runs + 1
    assert target.checks_run is not None and not target.checks_run.by_person


async def test_an_order_a_person_closed_part_way_carries_on_from_qualification() -> None:
    world = World()
    case = await world.one(CPAP_FAX.split("\f")[0])
    assert case.order_id is not None
    world.store.cases[case.id] = replace(
        world.case(case), state="closed", reason=None, wait_until=None, waiting_for=""
    )
    await _desk(world).reopen(TENANT, MANAGER, case.order_id, reason=REASON)
    after = world.case(case)
    # Without its sleep study it is back waiting for the doctor's documents.
    assert after.state != "closed" and after.stage == "documents"
