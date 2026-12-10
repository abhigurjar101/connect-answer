"""The CRM over HTTP: accounts and their status, contacts, activities, tasks, referral
counts, visit plans, goals and the settings.

Looking needs `crm.see`; working accounts, contacts, activities, visit plans and tasks
needs `crm.change`; goals and the settings need `crm.settings.change`. Every route names
the organization in the path, the signed-in person must belong to it, and a record of
another organization is answered as not found. The account's name is read from the
directory each time; `legacy_id` is never returned and nothing is deleted.
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.crm.api.dependencies import CrmClient, get_crm
from connect.modules.crm.api.permissions import CHANGE, SEE, SETTINGS
from connect.modules.crm.application.ports import (
    AccountSort,
    ActivitySort,
    GoalSort,
    Period,
    PlanSort,
    TaskSummary,
)
from connect.modules.crm.application.service import AccountView, GoalProgress
from connect.modules.crm.domain.accounts import (
    AccountContact,
    AccountStatus,
    Activity,
    ActivityKind,
    DirectoryKind,
    StatusMove,
    Tier,
)
from connect.modules.crm.domain.plans import (
    GoalMetric,
    PlanStatus,
    Settings,
    Stop,
    StopStatus,
    VisitPlan,
)

router = APIRouter(prefix="/tenants/{tenant_id}/crm", tags=["crm"])

Client = Annotated[CrmClient, Depends(get_crm)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Search = Annotated[str, Query(max_length=80)]


class CrmAccountModel(BaseModel):
    id: UUID
    directory_kind: DirectoryKind
    directory_id: UUID
    name: str
    """The directory record's name, read now; "" when it is no longer there."""
    directory_active: bool
    status: AccountStatus
    status_reason: str
    owner_user_id: UUID | None
    territory: str
    tier: Tier
    quiet_since: datetime | None
    """When a "gone quiet" item was raised, until referrals come again."""
    created_at: datetime
    updated_at: datetime
    source: str

    @classmethod
    def of(cls, view: AccountView) -> CrmAccountModel:
        a = view.account
        return cls(
            id=a.id,
            directory_kind=a.directory_kind,
            directory_id=a.directory_id,
            name=view.name,
            directory_active=view.directory_active,
            status=a.status,
            status_reason=a.status_reason,
            owner_user_id=a.owner_user_id,
            territory=a.territory,
            tier=a.tier,
            quiet_since=a.quiet_alerted_at,
            created_at=a.created_at,
            updated_at=a.updated_at,
            source=a.source,
        )


class CrmAccountsResponse(BaseModel):
    accounts: list[CrmAccountModel]
    total: int


class CrmAccountBody(BaseModel):
    directory_kind: DirectoryKind
    directory_id: UUID
    owner_user_id: UUID | None = None
    territory: str = Field(default="", max_length=60)
    tier: Tier = "b"


class CrmAccountChangeBody(BaseModel):
    owner_user_id: UUID | None = None
    territory: str = Field(default="", max_length=60)
    tier: Tier = "b"


class CrmAccountMoveBody(BaseModel):
    to: AccountStatus
    reason: str = Field(default="", max_length=500)


class CrmMoveModel(BaseModel):
    from_status: str | None
    to_status: str
    at: datetime
    origin: str
    by_user: UUID | None
    reason: str

    @classmethod
    def of(cls, move: StatusMove) -> CrmMoveModel:
        return cls(
            from_status=move.from_status,
            to_status=move.to_status,
            at=move.at,
            origin=move.origin,
            by_user=move.by_user,
            reason=move.reason,
        )


class CrmContactModel(BaseModel):
    id: UUID
    account_id: UUID
    name: str
    role: str
    phone: str
    email: str
    directory_person_id: UUID | None
    active: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, contact: AccountContact) -> CrmContactModel:
        return cls(
            id=contact.id,
            account_id=contact.account_id,
            name=contact.name,
            role=contact.role,
            phone=contact.phone,
            email=contact.email,
            directory_person_id=contact.directory_person_id,
            active=contact.active,
            created_at=contact.created_at,
            updated_at=contact.updated_at,
        )


class CrmContactBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    role: str = Field(default="", max_length=60)
    phone: str = Field(default="", max_length=25)
    email: str = Field(default="", max_length=254)
    directory_person_id: UUID | None = None
    active: bool = True


class CrmActivityModel(BaseModel):
    id: UUID
    account_id: UUID
    kind: ActivityKind
    occurred_at: datetime
    by_user: UUID | None
    outcome: str
    notes: str
    follow_up_on: date | None
    contact_id: UUID | None
    task_id: UUID | None
    stop_id: UUID | None
    created_at: datetime

    @classmethod
    def of(cls, activity: Activity) -> CrmActivityModel:
        return cls(
            id=activity.id,
            account_id=activity.account_id,
            kind=activity.kind,
            occurred_at=activity.occurred_at,
            by_user=activity.by_user,
            outcome=activity.outcome,
            notes=activity.notes,
            follow_up_on=activity.follow_up_on,
            contact_id=activity.contact_id,
            task_id=activity.task_id,
            stop_id=activity.stop_id,
            created_at=activity.created_at,
        )


class CrmActivitiesResponse(BaseModel):
    activities: list[CrmActivityModel]
    total: int


class CrmActivityBody(BaseModel):
    kind: ActivityKind
    occurred_at: datetime | None = None
    """Now when left out."""
    outcome: str = Field(default="", max_length=500)
    notes: str = Field(default="", max_length=4000)
    follow_up_on: date | None = None
    """Makes a task in the work queue for the person recording it, due that day."""
    contact_id: UUID | None = None


class CrmTaskModel(BaseModel):
    id: UUID
    title: str
    status: str
    due_on: str
    assigned_to: UUID | None

    @classmethod
    def of(cls, task: TaskSummary) -> CrmTaskModel:
        return cls(
            id=task.id,
            title=task.title,
            status=task.status,
            due_on=task.due_on,
            assigned_to=task.assigned_to,
        )


class CrmTaskBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    due_on: date | None = None
    assigned_to: UUID | None = None
    """Someone else only for an administrator, as in the work queue."""


class CrmTaskAddedModel(BaseModel):
    id: UUID


class CrmReferralRowModel(BaseModel):
    account: CrmAccountModel
    referrals: int


class CrmReferralsResponse(BaseModel):
    start: date
    end: date
    rows: list[CrmReferralRowModel]
    total: int


class CrmReferralPointModel(BaseModel):
    period_start: date
    referrals: int


class CrmStopModel(BaseModel):
    id: UUID
    account_id: UUID
    position: int
    planned_at: time | None
    minutes: int
    status: StopStatus
    reason: str
    appointment_id: UUID | None
    activity_id: UUID | None

    @classmethod
    def of(cls, stop: Stop) -> CrmStopModel:
        return cls(
            id=stop.id,
            account_id=stop.account_id,
            position=stop.position,
            planned_at=stop.planned_at,
            minutes=stop.minutes,
            status=stop.status,
            reason=stop.reason,
            appointment_id=stop.appointment_id,
            activity_id=stop.activity_id,
        )


class CrmPlanModel(BaseModel):
    id: UUID
    rep_user_id: UUID
    day: date
    status: PlanStatus
    status_reason: str
    notes: str
    created_at: datetime
    updated_at: datetime
    source: str

    @classmethod
    def of(cls, plan: VisitPlan) -> CrmPlanModel:
        return cls(
            id=plan.id,
            rep_user_id=plan.rep_user_id,
            day=plan.day,
            status=plan.status,
            status_reason=plan.status_reason,
            notes=plan.notes,
            created_at=plan.created_at,
            updated_at=plan.updated_at,
            source=plan.source,
        )


class CrmPlansResponse(BaseModel):
    plans: list[CrmPlanModel]
    total: int


class CrmPlanDetailModel(BaseModel):
    plan: CrmPlanModel
    stops: list[CrmStopModel]


class CrmPlanBody(BaseModel):
    rep_user_id: UUID
    day: date
    notes: str = Field(default="", max_length=500)


class CrmStopBody(BaseModel):
    account_id: UUID
    planned_at: time | None = None
    minutes: int = Field(default=30, ge=5, le=480)
    book: bool = False
    """Book an appointment through scheduling at the planned time."""
    resource_id: UUID | None = None
    appointment_type_id: UUID | None = None


class CrmVisitBody(BaseModel):
    kind: ActivityKind = "visit"
    outcome: str = Field(default="", max_length=500)
    notes: str = Field(default="", max_length=4000)
    follow_up_on: date | None = None
    contact_id: UUID | None = None


class CrmVisitedModel(BaseModel):
    stop: CrmStopModel
    activity: CrmActivityModel


class CrmReasonBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class CrmPlanMoveBody(BaseModel):
    to: PlanStatus
    reason: str = Field(default="", max_length=500)


class CrmGoalModel(BaseModel):
    id: UUID
    rep_user_id: UUID
    metric: GoalMetric
    period_start: date
    period_end: date
    target: int
    actual: int
    """Worked out now, never stored."""
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, found: GoalProgress) -> CrmGoalModel:
        g = found.goal
        return cls(
            id=g.id,
            rep_user_id=g.rep_user_id,
            metric=g.metric,
            period_start=g.period_start,
            period_end=g.period_end,
            target=g.target,
            actual=found.actual,
            created_at=g.created_at,
            updated_at=g.updated_at,
        )


class CrmGoalsResponse(BaseModel):
    goals: list[CrmGoalModel]
    total: int


class CrmGoalBody(BaseModel):
    rep_user_id: UUID
    metric: GoalMetric
    period_start: date
    period_end: date
    target: int = Field(ge=1, le=1_000_000)


class CrmGoalChangeBody(BaseModel):
    target: int = Field(ge=1, le=1_000_000)


class CrmSettingsModel(BaseModel):
    quiet_days: int
    history_days: int
    min_referrals: int
    alerts: bool

    @classmethod
    def of(cls, settings: Settings) -> CrmSettingsModel:
        return cls(
            quiet_days=settings.quiet_days,
            history_days=settings.history_days,
            min_referrals=settings.min_referrals,
            alerts=settings.alerts,
        )


class CrmSettingsBody(BaseModel):
    quiet_days: int = Field(default=60, ge=7, le=365)
    history_days: int = Field(default=180, ge=30, le=730)
    min_referrals: int = Field(default=2, ge=1, le=1000)
    alerts: bool = True


# ---- accounts ---------------------------------------------------------------------------


@router.get("/accounts", **SEE)
async def list_crm_accounts(
    client: Client,
    q: Search = "",
    status: Annotated[list[AccountStatus] | None, Query()] = None,
    owner_user_id: UUID | None = None,
    tier: Tier | None = None,
    kind: DirectoryKind | None = None,
    created_from: date | None = None,
    created_to: date | None = None,
    sort: AccountSort = "-updated_at",
    limit: Limit = 50,
    offset: Offset = 0,
) -> CrmAccountsResponse:
    """`q` matches the directory record's name or the territory."""
    found, total = await client.crm.accounts(
        client.tenant_id,
        q=q,
        statuses=status or (),
        owner_user_id=owner_user_id,
        tier=tier,
        kind=kind,
        created_from=created_from,
        created_to=created_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return CrmAccountsResponse(accounts=[CrmAccountModel.of(v) for v in found], total=total)


@router.post("/accounts", **CHANGE)
async def add_crm_account(body: CrmAccountBody, client: Client) -> CrmAccountModel:
    return CrmAccountModel.of(
        await client.crm.add_account(
            client.tenant_id,
            client.user_id,
            directory_kind=body.directory_kind,
            directory_id=body.directory_id,
            owner_user_id=body.owner_user_id,
            territory=body.territory,
            tier=body.tier,
        )
    )


@router.get("/accounts/{account_id}", **SEE)
async def get_crm_account(account_id: UUID, client: Client) -> CrmAccountModel:
    return CrmAccountModel.of(await client.crm.account(client.tenant_id, account_id))


@router.put("/accounts/{account_id}", **CHANGE)
async def change_crm_account(
    account_id: UUID, body: CrmAccountChangeBody, client: Client
) -> CrmAccountModel:
    return CrmAccountModel.of(
        await client.crm.change_account(
            client.tenant_id,
            account_id,
            owner_user_id=body.owner_user_id,
            territory=body.territory,
            tier=body.tier,
        )
    )


@router.post("/accounts/{account_id}/status", **CHANGE)
async def move_crm_account(
    account_id: UUID, body: CrmAccountMoveBody, client: Client
) -> CrmAccountModel:
    return CrmAccountModel.of(
        await client.crm.move_account(
            client.tenant_id, client.user_id, account_id, body.to, body.reason
        )
    )


@router.get("/accounts/{account_id}/history", **SEE)
async def list_crm_account_history(account_id: UUID, client: Client) -> list[CrmMoveModel]:
    found = await client.crm.history(client.tenant_id, "account", account_id)
    return [CrmMoveModel.of(m) for m in found]


@router.get("/accounts/{account_id}/contacts", **SEE)
async def list_crm_contacts(
    account_id: UUID, client: Client, include_inactive: bool = False
) -> list[CrmContactModel]:
    found = await client.crm.contacts(
        client.tenant_id, account_id, include_inactive=include_inactive
    )
    return [CrmContactModel.of(c) for c in found]


@router.post("/accounts/{account_id}/contacts", **CHANGE)
async def add_crm_contact(
    account_id: UUID, body: CrmContactBody, client: Client
) -> CrmContactModel:
    return CrmContactModel.of(
        await client.crm.add_contact(
            client.tenant_id,
            account_id,
            name=body.name,
            role=body.role,
            phone=body.phone,
            email=body.email,
            directory_person_id=body.directory_person_id,
        )
    )


@router.put("/accounts/{account_id}/contacts/{contact_id}", **CHANGE)
async def change_crm_contact(
    account_id: UUID, contact_id: UUID, body: CrmContactBody, client: Client
) -> CrmContactModel:
    """A contact is never deleted: `active` false takes them off the account's list."""
    return CrmContactModel.of(
        await client.crm.change_contact(
            client.tenant_id,
            account_id,
            contact_id,
            name=body.name,
            role=body.role,
            phone=body.phone,
            email=body.email,
            directory_person_id=body.directory_person_id,
            active=body.active,
        )
    )


@router.post("/accounts/{account_id}/activities", **CHANGE)
async def add_crm_activity(
    account_id: UUID, body: CrmActivityBody, client: Client
) -> CrmActivityModel:
    return CrmActivityModel.of(
        await client.crm.record_activity(
            client.tenant_id,
            client.user_id,
            account_id,
            kind=body.kind,
            occurred_at=body.occurred_at,
            outcome=body.outcome,
            notes=body.notes,
            follow_up_on=body.follow_up_on,
            contact_id=body.contact_id,
        )
    )


@router.get("/accounts/{account_id}/tasks", **SEE)
async def list_crm_tasks(account_id: UUID, client: Client) -> list[CrmTaskModel]:
    found = await client.crm.tasks(client.tenant_id, client.user_id, account_id)
    return [CrmTaskModel.of(t) for t in found]


@router.post("/accounts/{account_id}/tasks", **CHANGE)
async def add_crm_task(account_id: UUID, body: CrmTaskBody, client: Client) -> CrmTaskAddedModel:
    return CrmTaskAddedModel(
        id=await client.crm.add_task(
            client.tenant_id,
            client.user_id,
            account_id,
            title=body.title,
            due_on=body.due_on,
            assigned_to=body.assigned_to,
        )
    )


@router.get("/accounts/{account_id}/referrals", **SEE)
async def list_crm_account_referrals(
    account_id: UUID, client: Client, start: date, end: date, period: Period = "month"
) -> list[CrmReferralPointModel]:
    """Orders the account sent, per period, read from orders now."""
    found = await client.crm.referral_series(client.tenant_id, account_id, start, end, period)
    return [CrmReferralPointModel(period_start=day, referrals=count) for day, count in found]


# ---- activities and referrals -----------------------------------------------------------


@router.get("/activities", **SEE)
async def list_crm_activities(
    client: Client,
    q: Search = "",
    kind: Annotated[list[ActivityKind] | None, Query()] = None,
    account_id: UUID | None = None,
    by_user: UUID | None = None,
    occurred_from: date | None = None,
    occurred_to: date | None = None,
    sort: ActivitySort = "-occurred_at",
    limit: Limit = 50,
    offset: Offset = 0,
) -> CrmActivitiesResponse:
    """`q` matches the outcome."""
    found, total = await client.crm.activities(
        client.tenant_id,
        q=q,
        kinds=kind or (),
        account_id=account_id,
        by_user=by_user,
        occurred_from=occurred_from,
        occurred_to=occurred_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return CrmActivitiesResponse(activities=[CrmActivityModel.of(a) for a in found], total=total)


@router.get("/referrals", **SEE)
async def list_crm_referrals(
    client: Client,
    start: date,
    end: date,
    q: Search = "",
    status: Annotated[list[AccountStatus] | None, Query()] = None,
    owner_user_id: UUID | None = None,
    tier: Tier | None = None,
    kind: DirectoryKind | None = None,
    sort: Literal["referrals", "-referrals"] = "-referrals",
    limit: Limit = 50,
    offset: Offset = 0,
) -> CrmReferralsResponse:
    """Accounts by how many orders they sent in the days, read from orders now."""
    found, total = await client.crm.ranked(
        client.tenant_id,
        start=start,
        end=end,
        q=q,
        statuses=status or (),
        owner_user_id=owner_user_id,
        tier=tier,
        kind=kind,
        descending=sort.startswith("-"),
        limit=limit,
        offset=offset,
    )
    return CrmReferralsResponse(
        start=start,
        end=end,
        rows=[
            CrmReferralRowModel(account=CrmAccountModel.of(r.view), referrals=r.referrals)
            for r in found
        ],
        total=total,
    )


# ---- visit plans ------------------------------------------------------------------------


@router.get("/visit-plans", **SEE)
async def list_crm_visit_plans(
    client: Client,
    q: Search = "",
    rep_user_id: UUID | None = None,
    status: Annotated[list[PlanStatus] | None, Query()] = None,
    day_from: date | None = None,
    day_to: date | None = None,
    sort: PlanSort = "-day",
    limit: Limit = 50,
    offset: Offset = 0,
) -> CrmPlansResponse:
    """`q` matches the notes."""
    found, total = await client.crm.plans(
        client.tenant_id,
        q=q,
        rep_user_id=rep_user_id,
        statuses=status or (),
        day_from=day_from,
        day_to=day_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return CrmPlansResponse(plans=[CrmPlanModel.of(p) for p in found], total=total)


@router.post("/visit-plans", **CHANGE)
async def add_crm_visit_plan(body: CrmPlanBody, client: Client) -> CrmPlanModel:
    return CrmPlanModel.of(
        await client.crm.add_plan(
            client.tenant_id,
            client.user_id,
            rep_user_id=body.rep_user_id,
            day=body.day,
            notes=body.notes,
        )
    )


@router.get("/visit-plans/{plan_id}", **SEE)
async def get_crm_visit_plan(plan_id: UUID, client: Client) -> CrmPlanDetailModel:
    plan, stops = await client.crm.plan(client.tenant_id, plan_id)
    return CrmPlanDetailModel(plan=CrmPlanModel.of(plan), stops=[CrmStopModel.of(s) for s in stops])


@router.get("/visit-plans/{plan_id}/history", **SEE)
async def list_crm_visit_plan_history(plan_id: UUID, client: Client) -> list[CrmMoveModel]:
    found = await client.crm.history(client.tenant_id, "visit_plan", plan_id)
    return [CrmMoveModel.of(m) for m in found]


@router.post("/visit-plans/{plan_id}/status", **CHANGE)
async def move_crm_visit_plan(plan_id: UUID, body: CrmPlanMoveBody, client: Client) -> CrmPlanModel:
    return CrmPlanModel.of(
        await client.crm.move_plan(client.tenant_id, client.user_id, plan_id, body.to, body.reason)
    )


@router.post("/visit-plans/{plan_id}/stops", **CHANGE)
async def add_crm_stop(plan_id: UUID, body: CrmStopBody, client: Client) -> CrmStopModel:
    return CrmStopModel.of(
        await client.crm.add_stop(
            client.tenant_id,
            client.user_id,
            plan_id,
            account_id=body.account_id,
            planned_at=body.planned_at,
            minutes=body.minutes,
            book=body.book,
            resource_id=body.resource_id,
            type_id=body.appointment_type_id,
        )
    )


@router.post("/visit-plans/{plan_id}/stops/{stop_id}/visit", **CHANGE)
async def visit_crm_stop(
    plan_id: UUID, stop_id: UUID, body: CrmVisitBody, client: Client
) -> CrmVisitedModel:
    stop, activity = await client.crm.visit_stop(
        client.tenant_id,
        client.user_id,
        plan_id,
        stop_id,
        kind=body.kind,
        outcome=body.outcome,
        notes=body.notes,
        follow_up_on=body.follow_up_on,
        contact_id=body.contact_id,
    )
    return CrmVisitedModel(stop=CrmStopModel.of(stop), activity=CrmActivityModel.of(activity))


@router.post("/visit-plans/{plan_id}/stops/{stop_id}/skip", **CHANGE)
async def skip_crm_stop(
    plan_id: UUID, stop_id: UUID, body: CrmReasonBody, client: Client
) -> CrmStopModel:
    return CrmStopModel.of(
        await client.crm.skip_stop(client.tenant_id, client.user_id, plan_id, stop_id, body.reason)
    )


# ---- goals and settings -----------------------------------------------------------------


@router.get("/goals", **SEE)
async def list_crm_goals(
    client: Client,
    rep_user_id: UUID | None = None,
    metric: GoalMetric | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
    sort: GoalSort = "-period_start",
    limit: Limit = 50,
    offset: Offset = 0,
) -> CrmGoalsResponse:
    """Goals whose period touches the dates, each with its progress worked out now."""
    found, total = await client.crm.goals(
        client.tenant_id,
        rep_user_id=rep_user_id,
        metric=metric,
        period_from=period_from,
        period_to=period_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return CrmGoalsResponse(goals=[CrmGoalModel.of(g) for g in found], total=total)


@router.post("/goals", **SETTINGS)
async def add_crm_goal(body: CrmGoalBody, client: Client) -> CrmGoalModel:
    return CrmGoalModel.of(
        await client.crm.add_goal(
            client.tenant_id,
            client.user_id,
            rep_user_id=body.rep_user_id,
            metric=body.metric,
            period_start=body.period_start,
            period_end=body.period_end,
            target=body.target,
        )
    )


@router.put("/goals/{goal_id}", **SETTINGS)
async def change_crm_goal(goal_id: UUID, body: CrmGoalChangeBody, client: Client) -> CrmGoalModel:
    return CrmGoalModel.of(
        await client.crm.change_goal(client.tenant_id, goal_id, target=body.target)
    )


@router.get("/settings", **SEE)
async def get_crm_settings(client: Client) -> CrmSettingsModel:
    return CrmSettingsModel.of(await client.crm.settings(client.tenant_id))


@router.put("/settings", **SETTINGS)
async def put_crm_settings(body: CrmSettingsBody, client: Client) -> CrmSettingsModel:
    return CrmSettingsModel.of(
        await client.crm.save_settings(
            client.tenant_id,
            client.user_id,
            quiet_days=body.quiet_days,
            history_days=body.history_days,
            min_referrals=body.min_referrals,
            alerts=body.alerts,
        )
    )
