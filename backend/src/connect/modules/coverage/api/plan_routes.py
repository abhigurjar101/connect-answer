"""A payer's plans and groups over HTTP (t_0095).

Looking needs `coverage.see`; adding and changing need `coverage.change`. The payer record
is not changed by these routes. A plan or a group is switched off, never deleted.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field

from connect.modules.coverage.api.dependencies import CoverageClient, get_coverage
from connect.modules.coverage.api.permissions import CHANGE, SEE
from connect.modules.coverage.domain.plans import PLAN_KIND_LABEL, PayerPlan
from connect.platform.common.time import utcnow

router = APIRouter(prefix="/tenants/{tenant_id}/coverage", tags=["coverage"])

Client = Annotated[CoverageClient, Depends(get_coverage)]
PayerId = Annotated[str, Path(min_length=1, max_length=40)]
KindName = Literal["plan", "group"]


class CoveragePlanBody(BaseModel):
    code: str = Field(min_length=1, max_length=45)
    """The plan number or group number as a policy writes it."""
    name: str = Field(default="", max_length=200)
    plan_id: UUID | None = None
    """For a group: the plan it is under, when known."""
    plan_type: str = Field(default="", max_length=200)
    administrator: str = Field(default="", max_length=200)
    employer: str = Field(default="", max_length=200)
    network: str = Field(default="", max_length=200)
    notes: str = Field(default="", max_length=1000)
    active: bool = True
    end_date: date | None = None
    """The day the plan or group stops being used (t_0107). Left out when changing: it
    stays as it was."""
    administrator_id: UUID | None = None
    """The administrator as a record (`/plan-parties`). Left out when changing: it stays."""
    network_id: UUID | None = None
    """The network as a record (`/plan-parties`). Left out when changing: it stays."""
    payer_class: str | None = Field(default=None, max_length=40)
    """The plan's own class (GF1), a code of the `payer_class` list, when it is not its
    payer's (a Medicare Advantage plan of a commercial payer). Empty: the payer's. Left out
    when changing: it stays."""

    def plan(self, tenant_id: UUID, payer_id: str, kind: KindName) -> PayerPlan:
        now = utcnow()
        return PayerPlan(
            id=UUID(int=0),
            tenant_id=tenant_id,
            payer_id=payer_id,
            kind=kind,
            code=self.code,
            created_at=now,
            updated_at=now,
            name=self.name,
            plan_id=self.plan_id,
            plan_type=self.plan_type,
            administrator=self.administrator,
            employer=self.employer,
            network=self.network,
            notes=self.notes,
            active=self.active,
            end_date=self.end_date,
            administrator_id=self.administrator_id,
            network_id=self.network_id,
            payer_class=self.payer_class or "",
        )


class CoveragePlanAddBody(CoveragePlanBody):
    kind: KindName


class CoveragePlanModel(BaseModel):
    id: UUID
    payer_id: str
    kind: KindName
    kind_label: str
    code: str
    name: str
    plan_id: UUID | None
    plan_type: str
    administrator: str
    employer: str
    network: str
    notes: str
    active: bool
    source: str
    created_at: datetime
    updated_at: datetime
    end_date: date | None = None
    administrator_id: UUID | None = None
    network_id: UUID | None = None
    payer_class: str = ""
    """The plan's own class (GF1). Empty: its payer's."""

    @classmethod
    def of(cls, plan: PayerPlan) -> CoveragePlanModel:
        return cls(
            id=plan.id,
            payer_id=plan.payer_id,
            kind=plan.kind,
            kind_label=PLAN_KIND_LABEL[plan.kind],
            code=plan.code,
            name=plan.name,
            plan_id=plan.plan_id,
            plan_type=plan.plan_type,
            administrator=plan.administrator,
            employer=plan.employer,
            network=plan.network,
            notes=plan.notes,
            active=plan.active,
            source=plan.source,
            created_at=plan.created_at,
            updated_at=plan.updated_at,
            end_date=plan.end_date,
            administrator_id=plan.administrator_id,
            network_id=plan.network_id,
            payer_class=plan.payer_class,
        )


class CoveragePlansResponse(BaseModel):
    plans: list[CoveragePlanModel]


@router.get("/payers/{payer_id}/plans", **SEE)
async def list_coverage_payer_plans(
    payer_id: PayerId,
    client: Client,
    kind: Annotated[KindName | None, Query()] = None,
) -> CoveragePlansResponse:
    """The payer's plans and groups, active ones first."""
    found = await client.need_plans().plans(client.tenant_id, payer_id, kind=kind)
    return CoveragePlansResponse(plans=[CoveragePlanModel.of(p) for p in found])


@router.post("/payers/{payer_id}/plans", status_code=201, **CHANGE)
async def add_coverage_payer_plan(
    payer_id: PayerId, body: CoveragePlanAddBody, client: Client
) -> CoveragePlanModel:
    added = await client.need_plans().add(
        client.tenant_id, client.user_id, body.plan(client.tenant_id, payer_id, body.kind)
    )
    return CoveragePlanModel.of(added)


@router.put("/plans/{plan_id}", **CHANGE)
async def change_coverage_payer_plan(
    plan_id: UUID, body: CoveragePlanBody, client: Client
) -> CoveragePlanModel:
    """A plan or group changed; its payer and kind stay. `active` false switches it off."""
    plans = client.need_plans()
    before = await plans.plan(client.tenant_id, plan_id)
    plan = body.plan(client.tenant_id, before.payer_id, before.kind)
    given = body.model_fields_set
    plan = replace(
        plan,
        end_date=plan.end_date if "end_date" in given else before.end_date,
        administrator_id=plan.administrator_id
        if "administrator_id" in given
        else before.administrator_id,
        network_id=plan.network_id if "network_id" in given else before.network_id,
        payer_class=plan.payer_class
        if "payer_class" in given and body.payer_class is not None
        else before.payer_class,
    )
    changed = await plans.change(client.tenant_id, client.user_id, plan_id, plan)
    return CoveragePlanModel.of(changed)
