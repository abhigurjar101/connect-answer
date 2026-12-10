"""What the CRM use cases need from storage and from the modules around them.

The people and places are kept by `directory`, the organization's people by `tenants`,
the orders a referral source sent by `orders`, tasks and "Needs you" items by `workqueue`
and appointments by `scheduling`. The host wires each port, so crm imports no other
module, and crm keeps no copy of any of their records.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol
from uuid import UUID

from connect.modules.crm.domain.accounts import (
    Account,
    AccountContact,
    AccountStatus,
    Activity,
    ActivityKind,
    DirectoryKind,
    RecordKind,
    StatusMove,
    Tier,
)
from connect.modules.crm.domain.plans import (
    Goal,
    GoalMetric,
    PlanStatus,
    Settings,
    Stop,
    VisitPlan,
)

AccountSort = Literal[
    "created_at",
    "-created_at",
    "updated_at",
    "-updated_at",
    "status",
    "-status",
    "tier",
    "-tier",
    "territory",
    "-territory",
]
ActivitySort = Literal["occurred_at", "-occurred_at", "kind", "-kind"]
PlanSort = Literal["day", "-day", "status", "-status"]
GoalSort = Literal["period_start", "-period_start", "metric", "-metric"]
Period = Literal["day", "week", "month"]


@dataclass(frozen=True, slots=True)
class AccountQuery:
    q: str = ""
    """Matches the territory, or (with `directory_ids`) the directory record's name."""
    directory_ids: tuple[UUID, ...] = ()
    """The directory records whose name matched `q`."""
    statuses: tuple[AccountStatus, ...] = ()
    owner_user_id: UUID | None = None
    owners: tuple[UUID, ...] | None = None
    """Team scope (C9): only accounts these people own. None is every account."""
    tier: Tier | None = None
    kind: DirectoryKind | None = None
    created_from: date | None = None
    created_to: date | None = None
    sort: AccountSort = "-updated_at"
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class ActivityQuery:
    q: str = ""
    """Matches the outcome."""
    kinds: tuple[ActivityKind, ...] = ()
    account_id: UUID | None = None
    by_user: UUID | None = None
    by_users: tuple[UUID, ...] | None = None
    """Team scope (C9): only what these people recorded. None is everyone's."""
    occurred_from: date | None = None
    occurred_to: date | None = None
    sort: ActivitySort = "-occurred_at"
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class PlanQuery:
    q: str = ""
    """Matches the notes."""
    rep_user_id: UUID | None = None
    reps: tuple[UUID, ...] | None = None
    """Team scope (C9): only these reps' plans. None is every rep's."""
    statuses: tuple[PlanStatus, ...] = ()
    day_from: date | None = None
    day_to: date | None = None
    sort: PlanSort = "-day"
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class GoalQuery:
    rep_user_id: UUID | None = None
    metric: GoalMetric | None = None
    period_from: date | None = None
    period_to: date | None = None
    sort: GoalSort = "-period_start"
    limit: int = 50
    offset: int = 0


class CrmStore(Protocol):
    async def add_account(self, account: Account) -> None:
        """A second account for one directory record is refused (`ConflictError`)."""
        ...

    async def get_account(self, tenant_id: UUID, account_id: UUID) -> Account | None: ...

    async def lock_account(self, tenant_id: UUID, account_id: UUID) -> Account | None: ...

    async def save_account(self, account: Account) -> None: ...

    async def accounts(
        self, tenant_id: UUID, query: AccountQuery
    ) -> tuple[builtins.list[Account], int]: ...

    async def accounts_with_status(
        self, tenant_id: UUID, statuses: Sequence[AccountStatus]
    ) -> builtins.list[Account]: ...

    async def owned_by(self, tenant_id: UUID, user_id: UUID) -> builtins.list[Account]: ...

    async def add_move(self, move: StatusMove) -> None: ...

    async def moves(
        self, tenant_id: UUID, kind: RecordKind, record_id: UUID
    ) -> builtins.list[StatusMove]:
        """Oldest first."""
        ...

    async def won(self, tenant_id: UUID, owner: UUID, start: date, end: date) -> int:
        """How many accounts the rep owns moved from prospect to active in the period."""
        ...

    async def add_contact(self, contact: AccountContact) -> None: ...

    async def get_contact(self, tenant_id: UUID, contact_id: UUID) -> AccountContact | None: ...

    async def save_contact(self, contact: AccountContact) -> None: ...

    async def contacts(
        self, tenant_id: UUID, account_id: UUID, *, include_inactive: bool
    ) -> builtins.list[AccountContact]: ...

    async def add_activity(self, activity: Activity) -> None: ...

    async def activities(
        self, tenant_id: UUID, query: ActivityQuery
    ) -> tuple[builtins.list[Activity], int]: ...

    async def count_activities(
        self,
        tenant_id: UUID,
        by_user: UUID,
        kinds: Sequence[ActivityKind],
        start: date,
        end: date,
    ) -> int: ...

    async def add_plan(self, plan: VisitPlan) -> None:
        """A second plan for one rep and day that is not cancelled is refused."""
        ...

    async def get_plan(self, tenant_id: UUID, plan_id: UUID) -> VisitPlan | None: ...

    async def lock_plan(self, tenant_id: UUID, plan_id: UUID) -> VisitPlan | None: ...

    async def save_plan(self, plan: VisitPlan) -> None: ...

    async def plans(
        self, tenant_id: UUID, query: PlanQuery
    ) -> tuple[builtins.list[VisitPlan], int]: ...

    async def add_stop(self, stop: Stop) -> None: ...

    async def get_stop(self, tenant_id: UUID, stop_id: UUID) -> Stop | None: ...

    async def save_stop(self, stop: Stop) -> None: ...

    async def stops(self, tenant_id: UUID, plan_id: UUID) -> builtins.list[Stop]: ...

    async def add_goal(self, goal: Goal) -> None:
        """A second goal for one rep, measure and period start is refused."""
        ...

    async def get_goal(self, tenant_id: UUID, goal_id: UUID) -> Goal | None: ...

    async def save_goal(self, goal: Goal) -> None: ...

    async def goals(self, tenant_id: UUID, query: GoalQuery) -> tuple[builtins.list[Goal], int]: ...

    async def settings(self, tenant_id: UUID) -> Settings | None: ...

    async def save_settings(self, settings: Settings) -> None: ...


@dataclass(frozen=True, slots=True)
class DirectoryEntry:
    kind: DirectoryKind
    id: UUID
    name: str
    active: bool = True
    rep_user_id: UUID | None = None
    """The directory's marketing rep for the record: a new account's owner by default."""


class Directory(Protocol):
    """The people and places kept by `directory`."""

    async def entries(
        self, tenant_id: UUID, refs: Sequence[tuple[DirectoryKind, UUID]]
    ) -> dict[tuple[DirectoryKind, UUID], DirectoryEntry]: ...

    async def search(
        self, tenant_id: UUID, q: str, limit: int
    ) -> builtins.list[tuple[DirectoryKind, UUID]]:
        """The people and places whose name matches."""
        ...


class Members(Protocol):
    """Whether someone is one of the organization's people, asked of `tenants`."""

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool: ...


class TeamScope(Protocol):
    """Whose work a person sees through their teams, asked of `identity` (C9): themselves,
    everyone in a team they are in, and everyone in a team they manage."""

    async def people_in_view(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID]: ...


@dataclass(frozen=True, slots=True)
class ReferralSource:
    account_id: UUID
    kind: DirectoryKind
    directory_id: UUID
    people: tuple[UUID, ...] = ()
    """The directory people among the account's contacts: a place counts what they send."""


class Referrals(Protocol):
    """How many orders each referral source sent, read from `orders` (never copied)."""

    async def counts(
        self, tenant_id: UUID, sources: Sequence[ReferralSource], start: date, end: date
    ) -> dict[UUID, int]:
        """By account id; the days are inclusive."""
        ...

    async def series(
        self, tenant_id: UUID, source: ReferralSource, start: date, end: date, period: Period
    ) -> builtins.list[tuple[date, int]]:
        """The count for each period that starts in the days, oldest first."""
        ...


@dataclass(frozen=True, slots=True)
class TaskSummary:
    id: UUID
    title: str
    status: str
    due_on: str = ""
    assigned_to: UUID | None = None


class Tasks(Protocol):
    """Tasks on an account, kept by `workqueue`."""

    async def add(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        account_id: UUID,
        title: str,
        due_on: date | None,
        assigned_to: UUID | None,
    ) -> UUID: ...

    async def of_account(
        self, tenant_id: UUID, by: UUID, account_id: UUID
    ) -> builtins.list[TaskSummary]: ...


class Appointments(Protocol):
    """A stop's appointment, booked through `scheduling`."""

    async def book(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        stop_id: UUID,
        starts_at: datetime,
        minutes: int,
        resource_id: UUID | None,
        type_id: UUID | None,
        purpose: str,
    ) -> UUID:
        """`starts_at` is the local time; scheduling puts it in the branch's time zone."""
        ...

    async def cancel(
        self, tenant_id: UUID, by: UUID, appointment_id: UUID, reason: str
    ) -> None: ...


class NeedsYou(Protocol):
    async def raise_item(self, account: Account, kind: str, summary: str) -> None: ...
