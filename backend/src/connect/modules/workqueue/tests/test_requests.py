""" "Needs you" items that ask a person something: approve, reject, answer or review; given
to a person, a role or a team; due and lapsing, with what happens then; the one inbox
across AI employees and "mine"; the raising module told what the person did. An item that
asks nothing works as before. All names are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.workqueue.application.service import WorkQueueService
from connect.modules.workqueue.domain.lists import DEFAULT_LISTS
from connect.modules.workqueue.domain.work import Item
from connect.modules.workqueue.tests.fakes import FixedLists, FixedMembers, MemoryWorkStore
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ADMIN = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
BILLER = UUID("55555555-5555-4555-8555-555555555555")
RECORD = UUID("77777777-7777-4777-8777-777777777771")
BILLING_TEAM = UUID("99999999-9999-4999-8999-999999999991")
START = datetime(2026, 12, 2, 9, tzinfo=UTC)


class Teams:
    async def teams_of(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID]:
        return frozenset({BILLING_TEAM}) if user_id == BILLER else frozenset()

    async def takes_work(self, tenant_id: UUID, team_id: UUID) -> bool:
        return team_id == BILLING_TEAM


class Told:
    def __init__(self) -> None:
        self.items: list[Item] = []

    async def item_answered(self, item: Item) -> None:
        self.items.append(item)


class Rig:
    def __init__(self) -> None:
        self.clock = START
        self.told = Told()
        self.store = MemoryWorkStore()
        self.work = WorkQueueService(
            self.store,
            FixedLists(DEFAULT_LISTS),
            FixedMembers({ADMIN: "admin", MEMBER: "member", BILLER: "biller"}),
            self_settling=("intake",),
            teams=Teams(),
            responders={"intake": self.told},
            now=lambda: self.clock,
        )

    async def ask(self, **changes: object) -> Item:
        item = Item(
            id=uuid4(),
            tenant_id=TENANT,
            kind="refill_approval",
            record_type="order",
            record_id=RECORD,
            summary="Approve the refill for the fictional order",
            raised_by="intake_reader",
            raised_by_module="intake",
            opened_at=self.clock,
            actions=("approve", "reject"),
        )
        item = replace(item, **changes)  # type: ignore[arg-type]
        await self.work.raise_item(item)
        stored = await self.work.get_item(TENANT, item.id)
        assert stored is not None
        return stored


async def test_an_item_says_what_it_asks_and_a_bad_request_is_refused() -> None:
    rig = Rig()
    item = await rig.ask(actions=("reject", "approve", "approve"), assigned_role=" Biller ")
    assert item.actions == ("approve", "reject")
    assert item.assigned_role == "biller"
    with pytest.raises(ValidationError):
        await rig.ask(actions=("delete",))
    with pytest.raises(ValidationError):
        await rig.ask(expires_at=START - timedelta(minutes=1))
    with pytest.raises(ValidationError):
        await rig.ask(due_at=START + timedelta(hours=2), expires_at=START + timedelta(hours=1))


async def test_a_person_approves_or_rejects_and_the_module_is_told() -> None:
    rig = Rig()
    item = await rig.ask()
    with pytest.raises(ValidationError):
        await rig.work.respond_item(TENANT, MEMBER, item.id, "answer", "Yes")
    with pytest.raises(ValidationError):
        await rig.work.respond_item(TENANT, MEMBER, item.id, "reject", "")
    done = await rig.work.respond_item(TENANT, MEMBER, item.id, "reject", "Wrong quantity")
    assert (done.item.state, done.item.response, done.item.answer) == (
        "resolved",
        "reject",
        "Wrong quantity",
    )
    assert (done.item.closed_by, done.item.resolution) == (MEMBER, "Rejected")
    assert [told.id for told in rig.told.items] == [item.id]
    with pytest.raises(ConflictError):
        await rig.work.respond_item(TENANT, MEMBER, item.id, "approve")


async def test_an_item_for_a_role_or_a_team_is_theirs_and_an_administrator_may_act() -> None:
    rig = Rig()
    for_role = await rig.ask(assigned_role="biller")
    for_team = await rig.ask(assigned_team_id=BILLING_TEAM)
    for_person = await rig.ask(assigned_to=BILLER)
    for item in (for_role, for_team, for_person):
        with pytest.raises(PermissionDeniedError):
            await rig.work.respond_item(TENANT, MEMBER, item.id, "approve")
    await rig.work.respond_item(TENANT, BILLER, for_role.id, "approve")
    await rig.work.respond_item(TENANT, BILLER, for_team.id, "approve")
    await rig.work.respond_item(TENANT, ADMIN, for_person.id, "approve")


async def test_one_inbox_across_employees_and_mine_shows_what_is_given_to_me() -> None:
    rig = Rig()
    mine_by_role = await rig.ask(assigned_role="biller")
    await rig.ask(raised_by="scribe_drafter", raised_by_module="scribe")
    await rig.ask(assigned_to=MEMBER)
    found, total, _counts = await rig.work.open_items(TENANT, BILLER)
    assert total == 3
    found, total, _counts = await rig.work.open_items(TENANT, BILLER, view="mine")
    assert [seen.item.id for seen in found] == [mine_by_role.id]
    found, total, _counts = await rig.work.open_items(TENANT, BILLER, raised_by="scribe_drafter")
    assert total == 1


async def test_a_lapsed_item_is_escalated_withdrawn_or_kept_never_decided() -> None:
    rig = Rig()
    soon = START + timedelta(hours=1)
    escalate = await rig.ask(expires_at=soon)
    withdraw = await rig.ask(expires_at=soon, on_expiry="withdraw")
    keep = await rig.ask(expires_at=soon, on_expiry="keep", due_at=soon)
    later = await rig.ask(expires_at=soon + timedelta(days=1))
    rig.clock = soon + timedelta(minutes=1)
    assert (await rig.store.get_item(TENANT, keep.id)).overdue(rig.clock)  # type: ignore[union-attr]
    assert await rig.work.expire_lapsed(TENANT) == 3
    assert await rig.work.expire_lapsed(TENANT) == 0
    after = {i.id: rig.store.item_rows[i.id] for i in (escalate, withdraw, keep, later)}
    assert (after[escalate.id].state, after[escalate.id].severity) == ("open", "urgent")
    assert after[withdraw.id].state == "withdrawn"
    assert after[withdraw.id].response is None
    assert (after[keep.id].state, after[keep.id].expired_at) == ("open", rig.clock)
    assert after[later.id].expired_at is None
    assert [told.id for told in rig.told.items] == [withdraw.id]


async def test_an_item_that_asks_nothing_is_settled_as_before() -> None:
    rig = Rig()
    plain = await rig.ask(actions=(), raised_by_module="billing")
    with pytest.raises(ConflictError):
        await rig.work.respond_item(TENANT, MEMBER, plain.id, "approve")
    closed = await rig.work.close_item(TENANT, MEMBER, plain.id, "Sent again")
    assert closed.state == "resolved"
    assert rig.work.settles_here(closed)
    self_settled = await rig.ask(actions=())
    assert not rig.work.settles_here(self_settled)
