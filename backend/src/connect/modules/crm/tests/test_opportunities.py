"""Opportunities, their stages and approval, task comments, check-ins and the map, with no
database. All people, accounts and places are invented."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from connect.modules.crm.application.opportunities import CrmOpportunities, OpportunityInput
from connect.modules.crm.application.opportunity_ports import OpportunityQuery
from connect.modules.crm.application.ports import TaskSummary
from connect.modules.crm.application.service import AccountView, CrmService
from connect.modules.crm.domain.accounts import Account, DirectoryKind
from connect.modules.crm.domain.opportunities import (
    CheckIn,
    Opportunity,
    OpportunityChange,
    Place,
    Stage,
    TaskComment,
    default_stages,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
REP = UUID("33333333-3333-4333-8333-333333333333")
BOSS = UUID("44444444-4444-4444-8444-444444444444")
STRANGER = UUID("55555555-5555-4555-8555-555555555555")
NOW = datetime(2026, 12, 3, 15, tzinfo=UTC)


class MemoryOpportunityStore:
    def __init__(self) -> None:
        self.stage_list: tuple[Stage, ...] = ()
        self.rows: dict[UUID, Opportunity] = {}
        self.history: list[OpportunityChange] = []
        self.notes: list[TaskComment] = []
        self.visits: list[CheckIn] = []
        self.spots: dict[UUID, Place] = {}

    async def stages(self, tenant_id: UUID) -> tuple[Stage, ...]:
        return self.stage_list

    async def save_stages(self, tenant_id: UUID, stages: Sequence[Stage]) -> None:
        self.stage_list = tuple(stages)

    async def opportunities(
        self, tenant_id: UUID, query: OpportunityQuery
    ) -> tuple[list[Opportunity], int]:
        found = [
            o
            for o in self.rows.values()
            if o.tenant_id == tenant_id
            and (query.account_id is None or o.account_id == query.account_id)
            and (not query.stage or o.stage == query.stage)
            and (query.approval is None or o.approval == query.approval)
            and (not query.open_only or o.closed_at is None)
            and (query.owners is None or o.owner_user_id in query.owners)
        ]
        return found[query.offset : query.offset + query.limit], len(found)

    async def get(self, tenant_id: UUID, opportunity_id: UUID) -> Opportunity | None:
        return self.rows.get(opportunity_id)

    lock = get

    async def add(self, opportunity: Opportunity) -> None:
        self.rows[opportunity.id] = opportunity

    save = add

    async def add_change(self, change: OpportunityChange) -> None:
        self.history.append(change)

    async def changes(self, tenant_id: UUID, opportunity_id: UUID) -> list[OpportunityChange]:
        return [c for c in self.history if c.opportunity_id == opportunity_id]

    async def add_comment(self, comment: TaskComment) -> None:
        self.notes.append(comment)

    async def comments(self, tenant_id: UUID, task_id: UUID) -> list[TaskComment]:
        return [c for c in self.notes if c.task_id == task_id]

    async def add_check_in(self, check_in: CheckIn) -> None:
        self.visits.append(check_in)

    async def check_ins(self, tenant_id: UUID, plan_id: UUID) -> list[CheckIn]:
        return [c for c in self.visits if c.plan_id == plan_id]

    async def place(self, tenant_id: UUID, account_id: UUID) -> Place | None:
        return self.spots.get(account_id)

    async def save_place(self, place: Place) -> None:
        self.spots[place.account_id] = place

    async def places(self, tenant_id: UUID, account_ids: Sequence[UUID]) -> list[Place]:
        return [self.spots[a] for a in account_ids if a in self.spots]


@dataclass
class FakePlan:
    status: str = "planned"


@dataclass
class FakeStop:
    id: UUID


class FakeCrm:
    """The parts of the CRM service opportunities use: accounts in scope, tasks, plans."""

    def __init__(self) -> None:
        self.accounts_by_id: dict[UUID, Account] = {}
        self.task_ids: set[UUID] = set()
        self.stop = FakeStop(uuid4())
        self.plan_id = uuid4()
        self.limit: tuple[UUID, ...] | None = None

    def account_for(self, owner: UUID | None = REP) -> Account:
        account = Account(
            id=uuid4(),
            tenant_id=TENANT,
            directory_kind="place",
            directory_id=uuid4(),
            status="active",
            created_at=NOW,
            updated_at=NOW,
            owner_user_id=owner,
        )
        self.accounts_by_id[account.id] = account
        return account

    async def existing_account(self, tenant_id: UUID, account_id: UUID) -> Account:
        found = self.accounts_by_id.get(account_id)
        if found is None or (self.limit is not None and found.owner_user_id not in self.limit):
            raise NotFoundError("that account is not in your records")
        return found

    def scope(self) -> tuple[UUID, ...] | None:
        return self.limit

    async def tasks(self, tenant_id: UUID, by: UUID, account_id: UUID) -> list[TaskSummary]:
        await self.existing_account(tenant_id, account_id)
        return [TaskSummary(id=t, title="Call", status="open") for t in self.task_ids]

    async def plan(self, tenant_id: UUID, plan_id: UUID) -> tuple[FakePlan, list[FakeStop]]:
        if plan_id != self.plan_id:
            raise NotFoundError("that visit plan is not in your records")
        return FakePlan(), [self.stop]

    async def accounts(self, tenant_id: UUID, **_: Any) -> tuple[list[AccountView], int]:
        views = [AccountView(a, "Example Clinic", True) for a in self.accounts_by_id.values()]
        return views, len(views)


class Everyone:
    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool:
        return user_id != STRANGER


class FakeLocator:
    async def locate(
        self, tenant_id: UUID, kind: DirectoryKind, directory_id: UUID
    ) -> tuple[float, float, str] | None:
        return 41.88, -87.63, "Faketown, IL"


def _deals(
    locator: FakeLocator | None = None,
) -> tuple[CrmOpportunities, FakeCrm, MemoryOpportunityStore]:
    store = MemoryOpportunityStore()
    crm = FakeCrm()
    deals = CrmOpportunities(
        store, cast(CrmService, crm), members=Everyone(), locator=locator, now=lambda: NOW
    )
    return deals, crm, store


async def test_an_opportunity_starts_at_the_first_open_stage_with_its_chance() -> None:
    deals, crm, store = _deals()
    account = crm.account_for()
    found = await deals.add(
        TENANT,
        REP,
        account.id,
        OpportunityInput(
            name="  Sleep lab  refit ",
            amount="1250.5",
            competitors=["Other Supply", "Other Supply", ""],
            products=["E0601"],
        ),
    )
    assert (found.name, found.stage, found.probability) == ("Sleep lab refit", "qualify", 10)
    assert found.amount == Decimal("1250.50") and found.competitors == ("Other Supply",)
    assert found.owner_user_id == REP
    assert [c.action for c in store.history] == ["added"]
    with pytest.raises(ValidationError):
        await deals.add(TENANT, REP, account.id, OpportunityInput(name="x", stage="won"))
    with pytest.raises(ValidationError):
        await deals.add(TENANT, REP, account.id, OpportunityInput(name="x", owner_user_id=STRANGER))


async def test_changes_are_history_and_reset_an_approval() -> None:
    deals, crm, store = _deals()
    account = crm.account_for()
    found = await deals.add(TENANT, REP, account.id, OpportunityInput(name="Refit", amount=100))
    await deals.submit(TENANT, REP, found.id)
    approved = await deals.decide(TENANT, BOSS, found.id, approve=True)
    assert approved.approval == "approved"
    changed = await deals.change(
        TENANT, REP, found.id, OpportunityInput(name="Refit", amount=900, next_step="Call")
    )
    assert changed.approval == "none"
    assert store.history[-1].fields == ("amount", "next_step")


async def test_approval_is_never_by_the_submitter_and_a_rejection_says_why() -> None:
    deals, crm, _ = _deals()
    account = crm.account_for()
    found = await deals.add(TENANT, REP, account.id, OpportunityInput(name="Refit"))
    with pytest.raises(ConflictError):
        await deals.decide(TENANT, BOSS, found.id, approve=True)
    await deals.submit(TENANT, REP, found.id)
    with pytest.raises(ConflictError):
        await deals.submit(TENANT, REP, found.id)
    with pytest.raises(PermissionDeniedError):
        await deals.decide(TENANT, REP, found.id, approve=True)
    with pytest.raises(ValidationError):
        await deals.decide(TENANT, BOSS, found.id, approve=False)
    with pytest.raises(ConflictError, match="approval"):
        await deals.move(TENANT, REP, found.id, "won")
    rejected = await deals.decide(TENANT, BOSS, found.id, approve=False, reason="Price")
    assert rejected.approval == "rejected" and rejected.decision_reason == "Price"


async def test_moves_close_lost_needs_a_reason_and_reopening_too() -> None:
    deals, crm, store = _deals()
    account = crm.account_for()
    found = await deals.add(TENANT, REP, account.id, OpportunityInput(name="Refit"))
    moved = await deals.move(TENANT, REP, found.id, "propose")
    assert moved.probability == 50 and moved.closed_at is None
    with pytest.raises(ValidationError):
        await deals.move(TENANT, REP, found.id, "lost")
    lost = await deals.move(TENANT, REP, found.id, "lost", "Went elsewhere")
    assert lost.closed_at == NOW
    with pytest.raises(ConflictError):
        await deals.change(TENANT, REP, found.id, OpportunityInput(name="Again"))
    with pytest.raises(ValidationError):
        await deals.move(TENANT, REP, found.id, "qualify")
    reopened = await deals.move(TENANT, REP, found.id, "qualify", "They called back")
    assert reopened.closed_at is None
    assert [c.action for c in store.history] == ["added", "moved", "moved", "reopened"]


async def test_stages_are_the_organizations_and_one_in_use_stays() -> None:
    deals, crm, _ = _deals()
    assert await deals.stages(TENANT) == default_stages()
    account = crm.account_for()
    await deals.add(TENANT, REP, account.id, OpportunityInput(name="Refit", stage="meet"))
    own = [
        Stage("intro", "Intro", "open", 20, 0),
        Stage("won", "Won", "won", 100, 1),
        Stage("lost", "Lost", "lost", 0, 2),
    ]
    with pytest.raises(ConflictError):
        await deals.save_stages(TENANT, own)
    with pytest.raises(ValidationError):
        await deals.save_stages(TENANT, own[:2])
    saved = await deals.save_stages(TENANT, [Stage("meet", "Met", "open", 30, 0), *own])
    assert [s.key for s in saved] == ["meet", "intro", "won", "lost"]


async def test_team_scope_holds_and_the_pipeline_counts_what_the_person_sees() -> None:
    deals, crm, _ = _deals()
    mine = crm.account_for(REP)
    theirs = crm.account_for(BOSS)
    one = await deals.add(TENANT, REP, mine.id, OpportunityInput(name="Mine", amount=200))
    other = await deals.add(TENANT, BOSS, theirs.id, OpportunityInput(name="Theirs", amount=50))
    crm.limit = (REP,)
    with pytest.raises(NotFoundError):
        await deals.opportunity(TENANT, other.id)
    found, total = await deals.opportunities(TENANT)
    assert total == 1 and found[0].id == one.id
    qualify = next(t for t in await deals.pipeline(TENANT) if t.stage.key == "qualify")
    assert (qualify.count, qualify.amount, qualify.weighted) == (1, Decimal(200), Decimal("20.00"))


async def test_task_comments_only_on_the_accounts_tasks() -> None:
    deals, crm, _ = _deals()
    account = crm.account_for()
    task = uuid4()
    crm.task_ids.add(task)
    comment = await deals.comment(TENANT, REP, account.id, task, "  Left a sample  ")
    assert comment.text == "Left a sample"
    assert [c.id for c in await deals.comments(TENANT, REP, account.id, task)] == [comment.id]
    with pytest.raises(NotFoundError):
        await deals.comment(TENANT, REP, account.id, uuid4(), "x")
    with pytest.raises(ValidationError):
        await deals.comment(TENANT, REP, account.id, task, "  ")


async def test_check_in_and_the_map() -> None:
    deals, crm, _ = _deals(FakeLocator())
    found = await deals.check_in(
        TENANT, REP, crm.plan_id, crm.stop.id, latitude=41.1234567, longitude=-87.5, accuracy_m=12
    )
    assert found.latitude == 41.123457
    with pytest.raises(NotFoundError):
        await deals.check_in(
            TENANT, REP, crm.plan_id, uuid4(), latitude=1, longitude=1, accuracy_m=1
        )
    with pytest.raises(ValidationError):
        await deals.check_in(
            TENANT, REP, crm.plan_id, crm.stop.id, latitude=91, longitude=1, accuracy_m=1
        )
    placed = crm.account_for()
    crm.account_for()
    spot = await deals.locate(TENANT, placed.id)
    assert spot.label == "Faketown, IL"
    points, missing = await deals.map(TENANT)
    assert [p.account_id for p in points] == [placed.id] and missing == 1


async def test_the_map_says_when_no_provider_is_set_up() -> None:
    deals, crm, _ = _deals()
    with pytest.raises(ServiceUnavailableError):
        await deals.locate(TENANT, crm.account_for().id)
