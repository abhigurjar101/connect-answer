"""An opportunity's and a CRM task's plain stored details, with no database. All people,
accounts and tasks are invented."""

from __future__ import annotations

from datetime import date
from typing import cast
from uuid import UUID, uuid4

import pytest

from connect.modules.crm.application.details import CrmDetails
from connect.modules.crm.application.opportunities import CrmOpportunities, OpportunityInput
from connect.modules.crm.application.service import CrmService
from connect.modules.crm.domain.details import (
    OpportunityDetails,
    TaskDetails,
    opportunity_details_of,
)
from connect.modules.crm.tests.test_opportunities import (
    BOSS,
    NOW,
    REP,
    TENANT,
    Everyone,
    FakeCrm,
    MemoryOpportunityStore,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError


class MemoryDetailStore:
    def __init__(self) -> None:
        self.opportunities: dict[UUID, OpportunityDetails] = {}
        self.tasks: dict[UUID, TaskDetails] = {}

    async def opportunity_details(
        self, tenant_id: UUID, opportunity_id: UUID
    ) -> OpportunityDetails:
        return self.opportunities.get(opportunity_id, OpportunityDetails())

    async def save_opportunity_details(
        self, tenant_id: UUID, opportunity_id: UUID, details: OpportunityDetails
    ) -> None:
        self.opportunities[opportunity_id] = details

    async def task_details(self, tenant_id: UUID, task_id: UUID) -> TaskDetails | None:
        return self.tasks.get(task_id)

    async def save_task_details(self, details: TaskDetails) -> None:
        self.tasks[details.task_id] = details

    async def opportunity_tasks(self, tenant_id: UUID, opportunity_id: UUID) -> list[UUID]:
        return [t.task_id for t in self.tasks.values() if t.opportunity_id == opportunity_id]


def _details():
    crm = FakeCrm()
    deals = CrmOpportunities(
        MemoryOpportunityStore(), cast(CrmService, crm), members=Everyone(), now=lambda: NOW
    )
    store = MemoryDetailStore()
    return CrmDetails(store, cast(CrmService, crm), deals, now=lambda: NOW), deals, crm, store


async def test_an_opportunitys_details_are_cleaned_and_kept() -> None:
    details, deals, crm, _ = _details()
    account = crm.account_for()
    found = await deals.add(TENANT, REP, account.id, OpportunityInput(name="Refit"))
    assert await details.opportunity_details(TENANT, found.id) == OpportunityDetails()
    saved = await details.save_opportunity_details(
        TENANT,
        found.id,
        OpportunityDetails(
            facility_type="  Sleep   lab ",
            description=" Two sites ",
            monthly_goal=12,
            monthly_opportunity=40,
            locations="North",
            location_notes="Other Supply at North",
        ),
    )
    assert (saved.facility_type, saved.description, saved.monthly_goal) == (
        "Sleep lab",
        "Two sites",
        12,
    )
    assert (await details.opportunity_details(TENANT, found.id)).monthly_opportunity == 40
    with pytest.raises(ValidationError):
        await details.save_opportunity_details(
            TENANT, found.id, OpportunityDetails(monthly_goal=-1)
        )
    await deals.move(TENANT, REP, found.id, "lost", "Went elsewhere")
    with pytest.raises(ConflictError):
        await details.save_opportunity_details(TENANT, found.id, OpportunityDetails())


async def test_team_scope_holds_on_an_opportunitys_details() -> None:
    details, deals, crm, _ = _details()
    theirs = crm.account_for(BOSS)
    other = await deals.add(TENANT, BOSS, theirs.id, OpportunityInput(name="Theirs"))
    crm.limit = (REP,)
    with pytest.raises(NotFoundError):
        await details.opportunity_details(TENANT, other.id)


async def test_a_tasks_details_name_one_of_the_same_accounts_opportunities() -> None:
    details, deals, crm, _ = _details()
    account = crm.account_for()
    elsewhere = crm.account_for()
    task = uuid4()
    crm.task_ids.add(task)
    mine = await deals.add(TENANT, REP, account.id, OpportunityInput(name="Mine"))
    other = await deals.add(TENANT, REP, elsewhere.id, OpportunityInput(name="Other"))
    empty = await details.task_details(TENANT, REP, account.id, task)
    assert empty.opportunity_id is None and empty.description == ""
    saved = await details.save_task_details(
        TENANT,
        REP,
        TaskDetails(
            task_id=task,
            tenant_id=TENANT,
            account_id=account.id,
            opportunity_id=mine.id,
            start_on=date(2026, 12, 8),
            description=" Bring brochures ",
        ),
    )
    assert (saved.description, saved.updated_by, saved.updated_at) == ("Bring brochures", REP, NOW)
    assert await details.opportunity_tasks(TENANT, mine.id) == [task]
    with pytest.raises(ValidationError):
        await details.save_task_details(
            TENANT,
            REP,
            TaskDetails(
                task_id=task, tenant_id=TENANT, account_id=account.id, opportunity_id=other.id
            ),
        )
    with pytest.raises(NotFoundError):
        await details.task_details(TENANT, REP, account.id, uuid4())


def test_stored_details_read_back_leniently() -> None:
    found = opportunity_details_of({"monthly_goal": "x", "facility_type": "Lab", "extra": 1})
    assert (found.monthly_goal, found.facility_type) == (0, "Lab")
    assert opportunity_details_of(None) == OpportunityDetails()
