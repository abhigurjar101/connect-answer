"""An opportunity's and a CRM task's plain stored details over HTTP: the old forms'
facility type, description, monthly goal and total, competitors' locations and notes; a
task's opportunity, start date and description.

Looking needs `crm.see`; changing needs `crm.change`. Team scope (C9) holds as on the
accounts.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.crm.api.dependencies import CrmClient, get_crm
from connect.modules.crm.api.permissions import CHANGE, SEE
from connect.modules.crm.domain.details import OpportunityDetails, TaskDetails

router = APIRouter(prefix="/tenants/{tenant_id}/crm", tags=["crm"])

Client = Annotated[CrmClient, Depends(get_crm)]


class CrmOpportunityDetailsModel(BaseModel):
    facility_type: str = Field(default="", max_length=60)
    description: str = Field(default="", max_length=2000)
    monthly_goal: int = Field(default=0, ge=0, le=1_000_000)
    """Units a month the rep aims for."""
    monthly_opportunity: int = Field(default=0, ge=0, le=1_000_000)
    """Units a month the account could send in all."""
    locations: str = Field(default="", max_length=500)
    """Where the competitors are."""
    location_notes: str = Field(default="", max_length=2000)

    @classmethod
    def of(cls, details: OpportunityDetails) -> CrmOpportunityDetailsModel:
        return cls(
            facility_type=details.facility_type,
            description=details.description,
            monthly_goal=details.monthly_goal,
            monthly_opportunity=details.monthly_opportunity,
            locations=details.locations,
            location_notes=details.location_notes,
        )

    def domain(self) -> OpportunityDetails:
        return OpportunityDetails(
            facility_type=self.facility_type,
            description=self.description,
            monthly_goal=self.monthly_goal,
            monthly_opportunity=self.monthly_opportunity,
            locations=self.locations,
            location_notes=self.location_notes,
        )


class CrmOpportunityTasksResponse(BaseModel):
    task_ids: list[UUID]


class CrmTaskDetailsModel(BaseModel):
    task_id: UUID
    account_id: UUID
    opportunity_id: UUID | None
    start_on: date | None
    description: str
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, details: TaskDetails) -> CrmTaskDetailsModel:
        return cls(
            task_id=details.task_id,
            account_id=details.account_id,
            opportunity_id=details.opportunity_id,
            start_on=details.start_on,
            description=details.description,
            updated_at=details.updated_at,
            updated_by=details.updated_by,
        )


class CrmTaskDetailsBody(BaseModel):
    opportunity_id: UUID | None = None
    """One of the same account's opportunities."""
    start_on: date | None = None
    description: str = Field(default="", max_length=2000)


@router.get("/opportunities/{opportunity_id}/details", **SEE)
async def get_crm_opportunity_details(
    opportunity_id: UUID, client: Client
) -> CrmOpportunityDetailsModel:
    found = await client.extras.opportunity_details(client.tenant_id, opportunity_id)
    return CrmOpportunityDetailsModel.of(found)


@router.put("/opportunities/{opportunity_id}/details", **CHANGE)
async def save_crm_opportunity_details(
    opportunity_id: UUID, body: CrmOpportunityDetailsModel, client: Client
) -> CrmOpportunityDetailsModel:
    saved = await client.extras.save_opportunity_details(
        client.tenant_id, opportunity_id, body.domain()
    )
    return CrmOpportunityDetailsModel.of(saved)


@router.get("/opportunities/{opportunity_id}/tasks", **SEE)
async def list_crm_opportunity_tasks(
    opportunity_id: UUID, client: Client
) -> CrmOpportunityTasksResponse:
    """The CRM tasks said to be for the opportunity, by id."""
    found = await client.extras.opportunity_tasks(client.tenant_id, opportunity_id)
    return CrmOpportunityTasksResponse(task_ids=found)


@router.get("/accounts/{account_id}/tasks/{task_id}/details", **SEE)
async def get_crm_task_details(
    account_id: UUID, task_id: UUID, client: Client
) -> CrmTaskDetailsModel:
    found = await client.extras.task_details(client.tenant_id, client.user_id, account_id, task_id)
    return CrmTaskDetailsModel.of(found)


@router.put("/accounts/{account_id}/tasks/{task_id}/details", **CHANGE)
async def save_crm_task_details(
    account_id: UUID, task_id: UUID, body: CrmTaskDetailsBody, client: Client
) -> CrmTaskDetailsModel:
    saved = await client.extras.save_task_details(
        client.tenant_id,
        client.user_id,
        TaskDetails(
            task_id=task_id,
            tenant_id=client.tenant_id,
            account_id=account_id,
            opportunity_id=body.opportunity_id,
            start_on=body.start_on,
            description=body.description,
        ),
    )
    return CrmTaskDetailsModel.of(saved)
