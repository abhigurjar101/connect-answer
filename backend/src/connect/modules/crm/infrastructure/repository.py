"""Accounts, contacts, activities, visit plans, goals, history and settings in the tenant's
database.

An activity's notes are sealed, bound to "crm_activities". The database refuses a second
account for one directory record, a second live plan for one rep and day, a second goal
for one rep, measure and period start, and any change to an activity or a history line;
the first three are answered as a `ConflictError`.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from connect.modules.crm.application.ports import (
    AccountQuery,
    ActivityQuery,
    GoalQuery,
    PlanQuery,
)
from connect.modules.crm.domain.accounts import (
    Account,
    AccountContact,
    AccountStatus,
    Activity,
    ActivityKind,
    RecordKind,
    RecordSource,
    StatusMove,
    account_status_of,
    activity_kind_of,
    directory_kind_of,
    tier_of,
)
from connect.modules.crm.domain.plans import (
    Goal,
    Settings,
    Stop,
    VisitPlan,
    goal_metric_of,
    plan_status_of,
    stop_status_of,
)
from connect.modules.crm.infrastructure.models import (
    AccountRow,
    ActivityRow,
    ContactRow,
    GoalRow,
    HistoryRow,
    PlanRow,
    SettingsRow,
    StopRow,
)
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.base import Base
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

SEALED_AT = "crm_activities"
_CONFLICTS = {
    "crm_accounts_one_per_record": "that person or place already has an account",
    "crm_visit_plans_one_per_day": "that rep already has a visit plan for that day",
    "crm_goals_one_per_period": "that rep already has that goal for that period",
}


def _source(value: str) -> RecordSource:
    return "legacy" if value == "legacy" else "person"


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _start(day: date) -> datetime:
    return datetime.combine(day, time(0), UTC)


def _sorted(sort: str, columns: dict[str, InstrumentedAttribute[Any]]) -> Any:
    column = columns[sort.lstrip("-")]
    return column.desc() if sort.startswith("-") else column.asc()


def _account(row: AccountRow) -> Account:
    return Account(
        id=row.id,
        tenant_id=row.tenant_id,
        directory_kind=directory_kind_of(row.directory_kind),
        directory_id=row.directory_id,
        status=account_status_of(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        owner_user_id=row.owner_user_id,
        territory=row.territory,
        tier=tier_of(row.tier),
        status_reason=row.status_reason,
        quiet_alerted_at=row.quiet_alerted_at,
        created_by=row.created_by,
        source=_source(row.source),
        legacy_id=row.legacy_id,
    )


def _contact(row: ContactRow) -> AccountContact:
    return AccountContact(
        id=row.id,
        tenant_id=row.tenant_id,
        account_id=row.account_id,
        name=row.name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        role=row.role,
        phone=row.phone,
        email=row.email,
        directory_person_id=row.directory_person_id,
        active=row.active,
        source=_source(row.source),
        legacy_id=row.legacy_id,
    )


def _activity(row: ActivityRow, cipher: FieldCipher) -> Activity:
    notes = (
        cipher.open(bytes(row.notes_sealed), place(SEALED_AT, "notes", row.id))
        if row.notes_sealed is not None
        else ""
    )
    return Activity(
        id=row.id,
        tenant_id=row.tenant_id,
        account_id=row.account_id,
        kind=activity_kind_of(row.kind),
        occurred_at=row.occurred_at,
        created_at=row.created_at,
        by_user=row.by_user,
        outcome=row.outcome,
        notes=notes,
        follow_up_on=row.follow_up_on,
        contact_id=row.contact_id,
        task_id=row.task_id,
        stop_id=row.stop_id,
        source=_source(row.source),
        legacy_id=row.legacy_id,
    )


def _plan(row: PlanRow) -> VisitPlan:
    return VisitPlan(
        id=row.id,
        tenant_id=row.tenant_id,
        rep_user_id=row.rep_user_id,
        day=row.day,
        status=plan_status_of(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        notes=row.notes,
        status_reason=row.status_reason,
        created_by=row.created_by,
        source=_source(row.source),
        legacy_id=row.legacy_id,
    )


def _stop(row: StopRow) -> Stop:
    return Stop(
        id=row.id,
        tenant_id=row.tenant_id,
        plan_id=row.plan_id,
        account_id=row.account_id,
        position=row.position,
        created_at=row.created_at,
        updated_at=row.updated_at,
        planned_at=row.planned_at,
        minutes=row.minutes,
        status=stop_status_of(row.status),
        reason=row.reason,
        appointment_id=row.appointment_id,
        activity_id=row.activity_id,
    )


def _goal(row: GoalRow) -> Goal:
    return Goal(
        id=row.id,
        tenant_id=row.tenant_id,
        rep_user_id=row.rep_user_id,
        metric=goal_metric_of(row.metric),
        period_start=row.period_start,
        period_end=row.period_end,
        target=row.target,
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
    )


class SqlCrmStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _add(self, row: Base) -> None:
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError as error:
            for name, words in _CONFLICTS.items():
                if name in str(error.orig):
                    raise ConflictError(words) from error
            raise

    # ---- accounts ---------------------------------------------------------------------

    async def add_account(self, account: Account) -> None:
        await self._add(
            AccountRow(
                id=account.id,
                tenant_id=account.tenant_id,
                directory_kind=account.directory_kind,
                directory_id=account.directory_id,
                status=account.status,
                owner_user_id=account.owner_user_id,
                territory=account.territory,
                tier=account.tier,
                status_reason=account.status_reason,
                quiet_alerted_at=account.quiet_alerted_at,
                created_at=account.created_at,
                updated_at=account.updated_at,
                created_by=account.created_by,
                source=account.source,
                legacy_id=account.legacy_id,
            )
        )

    async def _one_account(
        self, tenant_id: UUID, account_id: UUID, *, lock: bool
    ) -> Account | None:
        query = select(AccountRow).where(
            AccountRow.id == account_id, AccountRow.tenant_id == tenant_id
        )
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        return _account(row) if row is not None else None

    async def get_account(self, tenant_id: UUID, account_id: UUID) -> Account | None:
        return await self._one_account(tenant_id, account_id, lock=False)

    async def lock_account(self, tenant_id: UUID, account_id: UUID) -> Account | None:
        return await self._one_account(tenant_id, account_id, lock=True)

    async def save_account(self, account: Account) -> None:
        await self._session.execute(
            update(AccountRow)
            .where(AccountRow.id == account.id, AccountRow.tenant_id == account.tenant_id)
            .values(
                status=account.status,
                owner_user_id=account.owner_user_id,
                territory=account.territory,
                tier=account.tier,
                status_reason=account.status_reason,
                quiet_alerted_at=account.quiet_alerted_at,
                updated_at=account.updated_at,
            )
        )

    async def accounts(
        self, tenant_id: UUID, query: AccountQuery
    ) -> tuple[builtins.list[Account], int]:
        where: list[Any] = [AccountRow.tenant_id == tenant_id]
        if query.statuses:
            where.append(AccountRow.status.in_(list(query.statuses)))
        if query.owner_user_id is not None:
            where.append(AccountRow.owner_user_id == query.owner_user_id)
        if query.owners is not None:
            where.append(AccountRow.owner_user_id.in_(list(query.owners)))
        if query.tier is not None:
            where.append(AccountRow.tier == query.tier)
        if query.kind is not None:
            where.append(AccountRow.directory_kind == query.kind)
        if query.created_from is not None:
            where.append(AccountRow.created_at >= _start(query.created_from))
        if query.created_to is not None:
            where.append(AccountRow.created_at < _start(query.created_to + timedelta(days=1)))
        if query.q:
            matches: list[Any] = [AccountRow.territory.ilike(_like(query.q), escape="\\")]
            if query.directory_ids:
                matches.append(AccountRow.directory_id.in_(list(query.directory_ids)))
            where.append(or_(*matches))
        total = await self._session.scalar(
            select(func.count()).select_from(AccountRow).where(*where)
        )
        order = _sorted(
            query.sort,
            {
                "created_at": AccountRow.created_at,
                "updated_at": AccountRow.updated_at,
                "status": AccountRow.status,
                "tier": AccountRow.tier,
                "territory": AccountRow.territory,
            },
        )
        rows = await self._session.scalars(
            select(AccountRow)
            .where(*where)
            .order_by(order, AccountRow.id)
            .limit(query.limit)
            .offset(query.offset)
        )
        return [_account(r) for r in rows], int(total or 0)

    async def accounts_with_status(
        self, tenant_id: UUID, statuses: Sequence[AccountStatus]
    ) -> builtins.list[Account]:
        rows = await self._session.scalars(
            select(AccountRow)
            .where(AccountRow.tenant_id == tenant_id, AccountRow.status.in_(list(statuses)))
            .order_by(AccountRow.created_at, AccountRow.id)
        )
        return [_account(r) for r in rows]

    async def owned_by(self, tenant_id: UUID, user_id: UUID) -> builtins.list[Account]:
        rows = await self._session.scalars(
            select(AccountRow)
            .where(AccountRow.tenant_id == tenant_id, AccountRow.owner_user_id == user_id)
            .order_by(AccountRow.created_at, AccountRow.id)
        )
        return [_account(r) for r in rows]

    # ---- history ----------------------------------------------------------------------

    async def add_move(self, move: StatusMove) -> None:
        self._session.add(
            HistoryRow(
                id=move.id,
                tenant_id=move.tenant_id,
                record_kind=move.record_kind,
                record_id=move.record_id,
                from_status=move.from_status,
                to_status=move.to_status,
                at=move.at,
                origin=move.origin,
                by_user=move.by_user,
                reason=move.reason,
            )
        )
        await self._session.flush()

    async def moves(
        self, tenant_id: UUID, kind: RecordKind, record_id: UUID
    ) -> builtins.list[StatusMove]:
        rows = await self._session.scalars(
            select(HistoryRow)
            .where(
                HistoryRow.tenant_id == tenant_id,
                HistoryRow.record_kind == kind,
                HistoryRow.record_id == record_id,
            )
            .order_by(HistoryRow.at, HistoryRow.seq)
        )
        return [
            StatusMove(
                id=r.id,
                tenant_id=r.tenant_id,
                record_kind=kind,
                record_id=r.record_id,
                from_status=r.from_status,
                to_status=r.to_status,
                at=r.at,
                origin="person" if r.origin == "person" else "system",
                by_user=r.by_user,
                reason=r.reason,
            )
            for r in rows
        ]

    async def won(self, tenant_id: UUID, owner: UUID, start: date, end: date) -> int:
        found = await self._session.scalar(
            select(func.count(func.distinct(HistoryRow.record_id)))
            .select_from(HistoryRow)
            .join(AccountRow, AccountRow.id == HistoryRow.record_id)
            .where(
                HistoryRow.tenant_id == tenant_id,
                HistoryRow.record_kind == "account",
                HistoryRow.from_status == "prospect",
                HistoryRow.to_status == "active",
                HistoryRow.at >= _start(start),
                HistoryRow.at < _start(end + timedelta(days=1)),
                AccountRow.owner_user_id == owner,
            )
        )
        return int(found or 0)

    # ---- contacts ---------------------------------------------------------------------

    async def add_contact(self, contact: AccountContact) -> None:
        self._session.add(
            ContactRow(
                id=contact.id,
                tenant_id=contact.tenant_id,
                account_id=contact.account_id,
                name=contact.name,
                role=contact.role,
                phone=contact.phone,
                email=contact.email,
                directory_person_id=contact.directory_person_id,
                active=contact.active,
                created_at=contact.created_at,
                updated_at=contact.updated_at,
                source=contact.source,
                legacy_id=contact.legacy_id,
            )
        )
        await self._session.flush()

    async def get_contact(self, tenant_id: UUID, contact_id: UUID) -> AccountContact | None:
        row = await self._session.scalar(
            select(ContactRow)
            .where(ContactRow.id == contact_id, ContactRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _contact(row) if row is not None else None

    async def save_contact(self, contact: AccountContact) -> None:
        await self._session.execute(
            update(ContactRow)
            .where(ContactRow.id == contact.id, ContactRow.tenant_id == contact.tenant_id)
            .values(
                name=contact.name,
                role=contact.role,
                phone=contact.phone,
                email=contact.email,
                directory_person_id=contact.directory_person_id,
                active=contact.active,
                updated_at=contact.updated_at,
            )
        )

    async def contacts(
        self, tenant_id: UUID, account_id: UUID, *, include_inactive: bool
    ) -> builtins.list[AccountContact]:
        where: list[Any] = [ContactRow.tenant_id == tenant_id, ContactRow.account_id == account_id]
        if not include_inactive:
            where.append(ContactRow.active.is_(True))
        rows = await self._session.scalars(
            select(ContactRow).where(*where).order_by(ContactRow.name, ContactRow.id)
        )
        return [_contact(r) for r in rows]

    # ---- activities -------------------------------------------------------------------

    async def add_activity(self, activity: Activity) -> None:
        cipher = await field_cipher(self._session)
        self._session.add(
            ActivityRow(
                id=activity.id,
                tenant_id=activity.tenant_id,
                account_id=activity.account_id,
                kind=activity.kind,
                occurred_at=activity.occurred_at,
                created_at=activity.created_at,
                by_user=activity.by_user,
                outcome=activity.outcome,
                notes_sealed=(
                    cipher.seal(activity.notes, place(SEALED_AT, "notes", activity.id))
                    if activity.notes
                    else None
                ),
                follow_up_on=activity.follow_up_on,
                contact_id=activity.contact_id,
                task_id=activity.task_id,
                stop_id=activity.stop_id,
                source=activity.source,
                legacy_id=activity.legacy_id,
            )
        )
        await self._session.flush()

    async def activities(
        self, tenant_id: UUID, query: ActivityQuery
    ) -> tuple[builtins.list[Activity], int]:
        where: list[Any] = [ActivityRow.tenant_id == tenant_id]
        if query.kinds:
            where.append(ActivityRow.kind.in_(list(query.kinds)))
        if query.account_id is not None:
            where.append(ActivityRow.account_id == query.account_id)
        if query.by_user is not None:
            where.append(ActivityRow.by_user == query.by_user)
        if query.by_users is not None:
            where.append(ActivityRow.by_user.in_(list(query.by_users)))
        if query.occurred_from is not None:
            where.append(ActivityRow.occurred_at >= _start(query.occurred_from))
        if query.occurred_to is not None:
            where.append(ActivityRow.occurred_at < _start(query.occurred_to + timedelta(days=1)))
        if query.q:
            where.append(ActivityRow.outcome.ilike(_like(query.q), escape="\\"))
        total = await self._session.scalar(
            select(func.count()).select_from(ActivityRow).where(*where)
        )
        order = _sorted(
            query.sort, {"occurred_at": ActivityRow.occurred_at, "kind": ActivityRow.kind}
        )
        rows = await self._session.scalars(
            select(ActivityRow)
            .where(*where)
            .order_by(order, ActivityRow.seq.desc())
            .limit(query.limit)
            .offset(query.offset)
        )
        cipher = await field_cipher(self._session)
        return [_activity(r, cipher) for r in rows], int(total or 0)

    async def count_activities(
        self,
        tenant_id: UUID,
        by_user: UUID,
        kinds: Sequence[ActivityKind],
        start: date,
        end: date,
    ) -> int:
        where: list[Any] = [
            ActivityRow.tenant_id == tenant_id,
            ActivityRow.by_user == by_user,
            ActivityRow.occurred_at >= _start(start),
            ActivityRow.occurred_at < _start(end + timedelta(days=1)),
        ]
        if kinds:
            where.append(ActivityRow.kind.in_(list(kinds)))
        found = await self._session.scalar(
            select(func.count()).select_from(ActivityRow).where(*where)
        )
        return int(found or 0)

    # ---- visit plans and stops --------------------------------------------------------

    async def add_plan(self, plan: VisitPlan) -> None:
        await self._add(
            PlanRow(
                id=plan.id,
                tenant_id=plan.tenant_id,
                rep_user_id=plan.rep_user_id,
                day=plan.day,
                status=plan.status,
                notes=plan.notes,
                status_reason=plan.status_reason,
                created_at=plan.created_at,
                updated_at=plan.updated_at,
                created_by=plan.created_by,
                source=plan.source,
                legacy_id=plan.legacy_id,
            )
        )

    async def _one_plan(self, tenant_id: UUID, plan_id: UUID, *, lock: bool) -> VisitPlan | None:
        query = select(PlanRow).where(PlanRow.id == plan_id, PlanRow.tenant_id == tenant_id)
        if lock:
            query = query.with_for_update()
        row = await self._session.scalar(query.execution_options(populate_existing=True))
        return _plan(row) if row is not None else None

    async def get_plan(self, tenant_id: UUID, plan_id: UUID) -> VisitPlan | None:
        return await self._one_plan(tenant_id, plan_id, lock=False)

    async def lock_plan(self, tenant_id: UUID, plan_id: UUID) -> VisitPlan | None:
        return await self._one_plan(tenant_id, plan_id, lock=True)

    async def save_plan(self, plan: VisitPlan) -> None:
        await self._session.execute(
            update(PlanRow)
            .where(PlanRow.id == plan.id, PlanRow.tenant_id == plan.tenant_id)
            .values(
                status=plan.status,
                status_reason=plan.status_reason,
                notes=plan.notes,
                updated_at=plan.updated_at,
            )
        )

    async def plans(
        self, tenant_id: UUID, query: PlanQuery
    ) -> tuple[builtins.list[VisitPlan], int]:
        where: list[Any] = [PlanRow.tenant_id == tenant_id]
        if query.rep_user_id is not None:
            where.append(PlanRow.rep_user_id == query.rep_user_id)
        if query.reps is not None:
            where.append(PlanRow.rep_user_id.in_(list(query.reps)))
        if query.statuses:
            where.append(PlanRow.status.in_(list(query.statuses)))
        if query.day_from is not None:
            where.append(PlanRow.day >= query.day_from)
        if query.day_to is not None:
            where.append(PlanRow.day <= query.day_to)
        if query.q:
            where.append(PlanRow.notes.ilike(_like(query.q), escape="\\"))
        total = await self._session.scalar(select(func.count()).select_from(PlanRow).where(*where))
        order = _sorted(query.sort, {"day": PlanRow.day, "status": PlanRow.status})
        rows = await self._session.scalars(
            select(PlanRow)
            .where(*where)
            .order_by(order, PlanRow.created_at, PlanRow.id)
            .limit(query.limit)
            .offset(query.offset)
        )
        return [_plan(r) for r in rows], int(total or 0)

    async def add_stop(self, stop: Stop) -> None:
        self._session.add(
            StopRow(
                id=stop.id,
                tenant_id=stop.tenant_id,
                plan_id=stop.plan_id,
                account_id=stop.account_id,
                position=stop.position,
                planned_at=stop.planned_at,
                minutes=stop.minutes,
                status=stop.status,
                reason=stop.reason,
                appointment_id=stop.appointment_id,
                activity_id=stop.activity_id,
                created_at=stop.created_at,
                updated_at=stop.updated_at,
            )
        )
        await self._session.flush()

    async def get_stop(self, tenant_id: UUID, stop_id: UUID) -> Stop | None:
        row = await self._session.scalar(
            select(StopRow)
            .where(StopRow.id == stop_id, StopRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _stop(row) if row is not None else None

    async def save_stop(self, stop: Stop) -> None:
        await self._session.execute(
            update(StopRow)
            .where(StopRow.id == stop.id, StopRow.tenant_id == stop.tenant_id)
            .values(
                status=stop.status,
                reason=stop.reason,
                appointment_id=stop.appointment_id,
                activity_id=stop.activity_id,
                updated_at=stop.updated_at,
            )
        )

    async def stops(self, tenant_id: UUID, plan_id: UUID) -> builtins.list[Stop]:
        rows = await self._session.scalars(
            select(StopRow)
            .where(StopRow.tenant_id == tenant_id, StopRow.plan_id == plan_id)
            .order_by(StopRow.position, StopRow.id)
            .execution_options(populate_existing=True)
        )
        return [_stop(r) for r in rows]

    # ---- goals ------------------------------------------------------------------------

    async def add_goal(self, goal: Goal) -> None:
        await self._add(
            GoalRow(
                id=goal.id,
                tenant_id=goal.tenant_id,
                rep_user_id=goal.rep_user_id,
                metric=goal.metric,
                period_start=goal.period_start,
                period_end=goal.period_end,
                target=goal.target,
                created_at=goal.created_at,
                updated_at=goal.updated_at,
                created_by=goal.created_by,
            )
        )

    async def get_goal(self, tenant_id: UUID, goal_id: UUID) -> Goal | None:
        row = await self._session.scalar(
            select(GoalRow)
            .where(GoalRow.id == goal_id, GoalRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return _goal(row) if row is not None else None

    async def save_goal(self, goal: Goal) -> None:
        await self._session.execute(
            update(GoalRow)
            .where(GoalRow.id == goal.id, GoalRow.tenant_id == goal.tenant_id)
            .values(target=goal.target, updated_at=goal.updated_at)
        )

    async def goals(self, tenant_id: UUID, query: GoalQuery) -> tuple[builtins.list[Goal], int]:
        where: list[Any] = [GoalRow.tenant_id == tenant_id]
        if query.rep_user_id is not None:
            where.append(GoalRow.rep_user_id == query.rep_user_id)
        if query.metric is not None:
            where.append(GoalRow.metric == query.metric)
        if query.period_from is not None:
            where.append(GoalRow.period_end >= query.period_from)
        if query.period_to is not None:
            where.append(GoalRow.period_start <= query.period_to)
        total = await self._session.scalar(select(func.count()).select_from(GoalRow).where(*where))
        order = _sorted(
            query.sort, {"period_start": GoalRow.period_start, "metric": GoalRow.metric}
        )
        rows = await self._session.scalars(
            select(GoalRow)
            .where(*where)
            .order_by(order, GoalRow.id)
            .limit(query.limit)
            .offset(query.offset)
        )
        return [_goal(r) for r in rows], int(total or 0)

    # ---- settings ---------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> Settings | None:
        row = await self._session.get(SettingsRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return Settings(
            tenant_id=row.tenant_id,
            quiet_days=row.quiet_days,
            history_days=row.history_days,
            min_referrals=row.min_referrals,
            alerts=row.alerts,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, settings: Settings) -> None:
        values = {
            "quiet_days": settings.quiet_days,
            "history_days": settings.history_days,
            "min_referrals": settings.min_referrals,
            "alerts": settings.alerts,
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
        }
        statement = insert(SettingsRow).values(tenant_id=settings.tenant_id, **values)
        await self._session.execute(
            statement.on_conflict_do_update(index_elements=[SettingsRow.tenant_id], set_=values)
        )
