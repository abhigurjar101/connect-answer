"""Tasks given to a team: who may give them, and the "my teams" view. All names invented."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.workqueue.application.service import WorkQueueService
from connect.modules.workqueue.domain.lists import DEFAULT_LISTS
from connect.modules.workqueue.domain.work import Task
from connect.modules.workqueue.tests.fakes import FixedLists, FixedMembers, MemoryWorkStore
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ADMIN = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
LONER = UUID("55555555-5555-4555-8555-555555555555")
RECORD = UUID("77777777-7777-4777-8777-777777777771")
BILLING = UUID("99999999-9999-4999-8999-999999999991")
SHIPPING = UUID("99999999-9999-4999-8999-999999999992")
CLOSED = UUID("99999999-9999-4999-8999-999999999993")


class FixedTeams:
    def __init__(self) -> None:
        self.mine = {MEMBER: frozenset({BILLING})}
        self.active = {BILLING, SHIPPING}

    async def teams_of(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID]:
        return self.mine.get(user_id, frozenset())

    async def takes_work(self, tenant_id: UUID, team_id: UUID) -> bool:
        return team_id in self.active


def _work() -> WorkQueueService:
    return WorkQueueService(
        MemoryWorkStore(),
        FixedLists(DEFAULT_LISTS),
        FixedMembers({ADMIN: "admin", MEMBER: "member", LONER: "member"}),
        teams=FixedTeams(),
        now=lambda: datetime(2026, 12, 1, 9, tzinfo=UTC),
    )


async def _task(work: WorkQueueService, by: UUID, team: UUID | None = None) -> Task:
    return await work.add_task(
        TENANT,
        by,
        title="Check the claim",
        record_type="order",
        record_id=RECORD,
        assigned_team_id=team,
    )


async def test_a_member_gives_work_to_their_own_team_and_it_shows_for_the_team() -> None:
    work = _work()
    task = await _task(work, MEMBER, BILLING)
    assert task.assigned_team_id == BILLING
    found, total = await work.tasks(TENANT, MEMBER, view="teams")
    assert total == 1 and found[0].id == task.id
    # Someone in no team has nothing in this view.
    assert await work.tasks(TENANT, LONER, view="teams") == ([], 0)


async def test_only_an_administrator_gives_work_to_a_team_they_are_not_in() -> None:
    work = _work()
    with pytest.raises(PermissionDeniedError):
        await _task(work, MEMBER, SHIPPING)
    task = await _task(work, ADMIN, SHIPPING)
    assert task.assigned_team_id == SHIPPING
    with pytest.raises(ValidationError, match="active teams"):
        await _task(work, ADMIN, CLOSED)


async def test_a_task_moves_between_teams_and_off_them_while_open() -> None:
    work = _work()
    task = await _task(work, MEMBER)
    moved = await work.give_task_to_team(TENANT, MEMBER, task.id, BILLING)
    assert moved.assigned_team_id == BILLING
    with pytest.raises(PermissionDeniedError):
        await work.give_task_to_team(TENANT, LONER, task.id, None)
    cleared = await work.give_task_to_team(TENANT, MEMBER, task.id, None)
    assert cleared.assigned_team_id is None
    await work.move_task(TENANT, MEMBER, task.id, "done")
    with pytest.raises(ConflictError, match="done or cancelled"):
        await work.give_task_to_team(TENANT, ADMIN, task.id, SHIPPING)
