"""The CRM use cases: accounts and their status, contacts, activities, visit plans, goals,
tasks, referral counts and the "gone quiet" job.

Who may do it is decided before the call, by the route's permission. Every call names the
organization; a record of another organization is answered as not found. `_move` is the
only way an account's or a visit plan's status changes, with a history line. Referral
counts are asked of orders each time and never kept here.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from uuid import UUID, uuid4

from connect.modules.crm.application.ports import (
    AccountQuery,
    AccountSort,
    ActivityQuery,
    ActivitySort,
    Appointments,
    CrmStore,
    Directory,
    GoalQuery,
    GoalSort,
    Members,
    NeedsYou,
    Period,
    PlanQuery,
    PlanSort,
    Referrals,
    ReferralSource,
    Tasks,
    TaskSummary,
)
from connect.modules.crm.domain.accounts import (
    MAX_NAME,
    MAX_OUTCOME,
    MAX_ROLE,
    MAX_TERRITORY,
    Account,
    AccountContact,
    AccountStatus,
    Activity,
    ActivityKind,
    DirectoryKind,
    Origin,
    RecordKind,
    StatusMove,
    Tier,
    check_account_move,
    clean_email,
    clean_line,
    clean_notes,
    clean_phone,
)
from connect.modules.crm.domain.plans import (
    MAX_STOPS,
    Goal,
    GoalMetric,
    PlanStatus,
    Settings,
    Stop,
    VisitPlan,
    check_goal,
    check_plan_move,
    check_settings,
    check_stop,
    gone_quiet,
    quiet_windows,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
MAX_RANKED = 2000
"""The most accounts ranked by referrals at once."""
MAX_SPAN_DAYS = 731
GONE_QUIET = "crm_gone_quiet"
"""The kind of "Needs you" item crm raises."""


@dataclass(frozen=True, slots=True)
class AccountView:
    account: Account
    name: str
    """The directory record's name, read when asked; "" when it is no longer there."""
    directory_active: bool


@dataclass(frozen=True, slots=True)
class RankedAccount:
    view: AccountView
    referrals: int


@dataclass(frozen=True, slots=True)
class GoalProgress:
    goal: Goal
    actual: int


def _search(q: str) -> str:
    return " ".join(q.split())[:80]


def _page(limit: int, offset: int) -> tuple[int, int]:
    return max(1, min(limit, MAX_PAGE)), max(0, offset)


def _span(start: date, end: date) -> None:
    if end < start:
        raise ValidationError("the end of the dates is before their start")
    if (end - start).days + 1 > MAX_SPAN_DAYS:
        raise ValidationError(f"at most {MAX_SPAN_DAYS} days at once")


def _dates(start: date | None, end: date | None) -> None:
    if start is not None and end is not None and end < start:
        raise ValidationError("the end of the dates is before their start")


class CrmService:
    def __init__(
        self,
        store: CrmStore,
        *,
        directory: Directory,
        members: Members,
        referrals: Referrals,
        tasks: Tasks | None = None,
        appointments: Appointments | None = None,
        queue: NeedsYou | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._directory = directory
        self._members = members
        self._referrals = referrals
        self._tasks = tasks
        self._appointments = appointments
        self._queue = queue
        self._now = now
        self._new_id = new_id
        # Team scope (C9): the people whose accounts, activities and plans the caller sees,
        # or None for everything. Set per request by `limit_to`.
        self._scope: frozenset[UUID] | None = None

    def limit_to(self, people: frozenset[UUID] | None) -> None:
        """Show only the accounts these people own, the activities they recorded and their
        visit plans. None (a person who may see every account) lifts the limit."""
        self._scope = people

    def _in_scope(self, user_id: UUID | None) -> bool:
        return self._scope is None or (user_id is not None and user_id in self._scope)

    def _scoped(self) -> tuple[UUID, ...] | None:
        return None if self._scope is None else tuple(sorted(self._scope))

    def today(self) -> date:
        return self._now().date()

    # ---- accounts ---------------------------------------------------------------------

    async def _views(self, tenant_id: UUID, accounts: Sequence[Account]) -> list[AccountView]:
        refs: list[tuple[DirectoryKind, UUID]] = [
            (a.directory_kind, a.directory_id) for a in accounts
        ]
        found = await self._directory.entries(tenant_id, refs) if refs else {}
        views: list[AccountView] = []
        for account in accounts:
            entry = found.get((account.directory_kind, account.directory_id))
            views.append(
                AccountView(
                    account=account,
                    name=entry.name if entry else "",
                    directory_active=entry.active if entry else False,
                )
            )
        return views

    async def _existing(self, tenant_id: UUID, account_id: UUID) -> Account:
        found = await self._store.get_account(tenant_id, account_id)
        if found is None or found.tenant_id != tenant_id or not self._in_scope(found.owner_user_id):
            raise NotFoundError("that account is not in your records")
        return found

    async def existing_account(self, tenant_id: UUID, account_id: UUID) -> Account:
        """The account, when the person may see it (team scope); else not found."""
        return await self._existing(tenant_id, account_id)

    def scope(self) -> tuple[UUID, ...] | None:
        """The people whose records the person sees, or None for everyone's."""
        return self._scoped()

    async def _locked(self, tenant_id: UUID, account_id: UUID) -> Account:
        found = await self._store.lock_account(tenant_id, account_id)
        if found is None or found.tenant_id != tenant_id or not self._in_scope(found.owner_user_id):
            raise NotFoundError("that account is not in your records")
        return found

    async def _owner(self, tenant_id: UUID, user_id: UUID | None) -> UUID | None:
        if user_id is not None and not await self._members.is_member(tenant_id, user_id):
            raise ValidationError("that person is not one of your people")
        if self._scope is not None and not self._in_scope(user_id):
            raise ValidationError("give the account to yourself or someone in your teams")
        return user_id

    async def _query(
        self,
        tenant_id: UUID,
        *,
        q: str,
        statuses: Collection[AccountStatus],
        owner_user_id: UUID | None,
        tier: Tier | None,
        kind: DirectoryKind | None,
        created_from: date | None,
        created_to: date | None,
        sort: AccountSort,
        limit: int,
        offset: int,
    ) -> AccountQuery:
        _dates(created_from, created_to)
        text = _search(q)
        ids: tuple[UUID, ...] = ()
        if text:
            ids = tuple(i for _k, i in await self._directory.search(tenant_id, text, 200))
        return AccountQuery(
            q=text,
            directory_ids=ids,
            statuses=tuple(statuses),
            owner_user_id=owner_user_id,
            owners=self._scoped(),
            tier=tier,
            kind=kind,
            created_from=created_from,
            created_to=created_to,
            sort=sort,
            limit=limit,
            offset=offset,
        )

    async def accounts(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        statuses: Collection[AccountStatus] = (),
        owner_user_id: UUID | None = None,
        tier: Tier | None = None,
        kind: DirectoryKind | None = None,
        created_from: date | None = None,
        created_to: date | None = None,
        sort: AccountSort = "-updated_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AccountView], int]:
        """One page of accounts. `q` matches the directory record's name or the
        territory."""
        size, start = _page(limit, offset)
        query = await self._query(
            tenant_id,
            q=q,
            statuses=statuses,
            owner_user_id=owner_user_id,
            tier=tier,
            kind=kind,
            created_from=created_from,
            created_to=created_to,
            sort=sort,
            limit=size,
            offset=start,
        )
        found, total = await self._store.accounts(tenant_id, query)
        return await self._views(tenant_id, found), total

    async def account(self, tenant_id: UUID, account_id: UUID) -> AccountView:
        (view,) = await self._views(tenant_id, [await self._existing(tenant_id, account_id)])
        return view

    async def add_account(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        directory_kind: DirectoryKind,
        directory_id: UUID,
        owner_user_id: UUID | None = None,
        territory: str = "",
        tier: Tier = "b",
    ) -> AccountView:
        """An account for a directory person or place that is in use. One per record."""
        entry = (await self._directory.entries(tenant_id, [(directory_kind, directory_id)])).get(
            (directory_kind, directory_id)
        )
        if entry is None:
            raise ValidationError(f"that {directory_kind} is not in the directory")
        if not entry.active:
            raise ValidationError(f"that {directory_kind} is switched off in the directory")
        rep = entry.rep_user_id
        if (
            owner_user_id is None
            and rep is not None
            and await self._members.is_member(tenant_id, rep)
            and (self._scope is None or self._in_scope(rep))
        ):
            # No owner chosen: the directory's marketing rep for the record owns it.
            owner_user_id = rep
        now = self._now()
        account = Account(
            id=self._new_id(),
            tenant_id=tenant_id,
            directory_kind=directory_kind,
            directory_id=directory_id,
            status="prospect",
            created_at=now,
            updated_at=now,
            owner_user_id=await self._owner(tenant_id, owner_user_id),
            territory=clean_line(territory, MAX_TERRITORY, "a territory"),
            tier=tier,
            created_by=by,
        )
        await self._store.add_account(account)
        await self._history("account", account.id, tenant_id, None, "prospect", by=by)
        return AccountView(account=account, name=entry.name, directory_active=True)

    async def change_account(
        self,
        tenant_id: UUID,
        account_id: UUID,
        *,
        owner_user_id: UUID | None,
        territory: str,
        tier: Tier,
    ) -> AccountView:
        found = await self._locked(tenant_id, account_id)
        changed = replace(
            found,
            owner_user_id=await self._owner(tenant_id, owner_user_id),
            territory=clean_line(territory, MAX_TERRITORY, "a territory"),
            tier=tier,
            updated_at=self._now(),
        )
        await self._store.save_account(changed)
        return await self.account(tenant_id, account_id)

    async def _history(
        self,
        kind: RecordKind,
        record_id: UUID,
        tenant_id: UUID,
        before: str | None,
        to: str,
        *,
        by: UUID | None,
        origin: Origin = "person",
        reason: str = "",
    ) -> None:
        await self._store.add_move(
            StatusMove(
                id=self._new_id(),
                tenant_id=tenant_id,
                record_kind=kind,
                record_id=record_id,
                from_status=before,
                to_status=to,
                at=self._now(),
                origin=origin,
                by_user=by,
                reason=reason,
            )
        )

    async def move_account(
        self, tenant_id: UUID, by: UUID, account_id: UUID, to: AccountStatus, reason: str = ""
    ) -> AccountView:
        """The one place an account's status changes, with a history line."""
        found = await self._locked(tenant_id, account_id)
        cleaned = check_account_move(found.status, to, reason)
        await self._store.save_account(
            replace(found, status=to, status_reason=cleaned, updated_at=self._now())
        )
        await self._history("account", found.id, tenant_id, found.status, to, by=by, reason=cleaned)
        return await self.account(tenant_id, account_id)

    async def history(self, tenant_id: UUID, kind: RecordKind, record_id: UUID) -> list[StatusMove]:
        if kind == "account":
            await self._existing(tenant_id, record_id)
        else:
            await self._plan(tenant_id, record_id)
        return await self._store.moves(tenant_id, kind, record_id)

    # ---- contacts at an account -------------------------------------------------------

    async def contacts(
        self, tenant_id: UUID, account_id: UUID, *, include_inactive: bool = False
    ) -> list[AccountContact]:
        await self._existing(tenant_id, account_id)
        return await self._store.contacts(tenant_id, account_id, include_inactive=include_inactive)

    async def _contact_person(self, tenant_id: UUID, person_id: UUID | None) -> UUID | None:
        if person_id is None:
            return None
        if not (await self._directory.entries(tenant_id, [("person", person_id)])):
            raise ValidationError("that person is not in the directory")
        return person_id

    async def add_contact(
        self,
        tenant_id: UUID,
        account_id: UUID,
        *,
        name: str,
        role: str = "",
        phone: str = "",
        email: str = "",
        directory_person_id: UUID | None = None,
    ) -> AccountContact:
        await self._existing(tenant_id, account_id)
        cleaned = clean_line(name, MAX_NAME, "a name")
        if not cleaned:
            raise ValidationError("give the contact's name")
        now = self._now()
        contact = AccountContact(
            id=self._new_id(),
            tenant_id=tenant_id,
            account_id=account_id,
            name=cleaned,
            created_at=now,
            updated_at=now,
            role=clean_line(role, MAX_ROLE, "a role"),
            phone=clean_phone(phone),
            email=clean_email(email),
            directory_person_id=await self._contact_person(tenant_id, directory_person_id),
        )
        await self._store.add_contact(contact)
        return contact

    async def change_contact(
        self,
        tenant_id: UUID,
        account_id: UUID,
        contact_id: UUID,
        *,
        name: str,
        role: str,
        phone: str,
        email: str,
        directory_person_id: UUID | None,
        active: bool,
    ) -> AccountContact:
        found = await self._store.get_contact(tenant_id, contact_id)
        if found is None or found.tenant_id != tenant_id or found.account_id != account_id:
            raise NotFoundError("that contact is not at this account")
        cleaned = clean_line(name, MAX_NAME, "a name")
        if not cleaned:
            raise ValidationError("give the contact's name")
        changed = replace(
            found,
            name=cleaned,
            role=clean_line(role, MAX_ROLE, "a role"),
            phone=clean_phone(phone),
            email=clean_email(email),
            directory_person_id=await self._contact_person(tenant_id, directory_person_id),
            active=active,
            updated_at=self._now(),
        )
        await self._store.save_contact(changed)
        return changed

    # ---- activities -------------------------------------------------------------------

    async def activities(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        kinds: Collection[ActivityKind] = (),
        account_id: UUID | None = None,
        by_user: UUID | None = None,
        occurred_from: date | None = None,
        occurred_to: date | None = None,
        sort: ActivitySort = "-occurred_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Activity], int]:
        _dates(occurred_from, occurred_to)
        size, start = _page(limit, offset)
        if account_id is not None:
            await self._existing(tenant_id, account_id)
        return await self._store.activities(
            tenant_id,
            ActivityQuery(
                q=_search(q),
                kinds=tuple(kinds),
                account_id=account_id,
                by_user=by_user,
                # On an account the caller sees, every activity; elsewhere, their teams'.
                by_users=self._scoped() if account_id is None else None,
                occurred_from=occurred_from,
                occurred_to=occurred_to,
                sort=sort,
                limit=size,
                offset=start,
            ),
        )

    async def record_activity(
        self,
        tenant_id: UUID,
        by: UUID,
        account_id: UUID,
        *,
        kind: ActivityKind,
        occurred_at: datetime | None = None,
        outcome: str = "",
        notes: str = "",
        follow_up_on: date | None = None,
        contact_id: UUID | None = None,
        stop_id: UUID | None = None,
    ) -> Activity:
        """Keep what happened. A follow-up date makes a task in the work queue for the
        person who recorded it, due that day."""
        account = await self._existing(tenant_id, account_id)
        now = self._now()
        when = occurred_at or now
        if when.tzinfo is None:
            raise ValidationError("give the time with its time zone")
        if when > now + timedelta(minutes=5):
            raise ValidationError("an activity cannot be in the future")
        if follow_up_on is not None and follow_up_on < when.date():
            raise ValidationError("the follow-up is before the activity")
        if contact_id is not None:
            contact = await self._store.get_contact(tenant_id, contact_id)
            if contact is None or contact.account_id != account.id:
                raise ValidationError("that contact is not at this account")
        outcome_text = clean_line(outcome, MAX_OUTCOME, "an outcome")
        task_id: UUID | None = None
        if follow_up_on is not None and self._tasks is not None:
            task_id = await self._tasks.add(
                tenant_id,
                by,
                account_id=account.id,
                title=f"Follow up: {outcome_text or kind.replace('_', ' ')}"[:200],
                due_on=follow_up_on,
                assigned_to=by,
            )
        activity = Activity(
            id=self._new_id(),
            tenant_id=tenant_id,
            account_id=account.id,
            kind=kind,
            occurred_at=when,
            created_at=now,
            by_user=by,
            outcome=outcome_text,
            notes=clean_notes(notes),
            follow_up_on=follow_up_on,
            contact_id=contact_id,
            task_id=task_id,
            stop_id=stop_id,
        )
        await self._store.add_activity(activity)
        return activity

    # ---- tasks ------------------------------------------------------------------------

    async def tasks(self, tenant_id: UUID, by: UUID, account_id: UUID) -> list[TaskSummary]:
        await self._existing(tenant_id, account_id)
        return await self._tasks.of_account(tenant_id, by, account_id) if self._tasks else []

    async def add_task(
        self,
        tenant_id: UUID,
        by: UUID,
        account_id: UUID,
        *,
        title: str,
        due_on: date | None = None,
        assigned_to: UUID | None = None,
    ) -> UUID:
        await self._existing(tenant_id, account_id)
        if self._tasks is None:
            raise ValidationError("tasks are not available here")
        return await self._tasks.add(
            tenant_id,
            by,
            account_id=account_id,
            title=title,
            due_on=due_on,
            assigned_to=assigned_to,
        )

    # ---- referrals --------------------------------------------------------------------

    async def _source(self, account: Account) -> ReferralSource:
        people: tuple[UUID, ...] = ()
        if account.directory_kind == "place":
            contacts = await self._store.contacts(
                account.tenant_id, account.id, include_inactive=False
            )
            people = tuple(c.directory_person_id for c in contacts if c.directory_person_id)
        return ReferralSource(account.id, account.directory_kind, account.directory_id, people)

    async def ranked(
        self,
        tenant_id: UUID,
        *,
        start: date,
        end: date,
        q: str = "",
        statuses: Collection[AccountStatus] = (),
        owner_user_id: UUID | None = None,
        tier: Tier | None = None,
        kind: DirectoryKind | None = None,
        descending: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RankedAccount], int]:
        """Accounts by how many orders they sent in the days, most first."""
        _span(start, end)
        size, first = _page(limit, offset)
        query = await self._query(
            tenant_id,
            q=q,
            statuses=statuses,
            owner_user_id=owner_user_id,
            tier=tier,
            kind=kind,
            created_from=None,
            created_to=None,
            sort="created_at",
            limit=MAX_RANKED,
            offset=0,
        )
        found, total = await self._store.accounts(tenant_id, query)
        if total > MAX_RANKED:
            raise ValidationError(f"narrow the list to at most {MAX_RANKED:,} accounts")
        sources = [await self._source(a) for a in found]
        counts = await self._referrals.counts(tenant_id, sources, start, end)
        order = sorted(
            found,
            key=lambda a: ((-1 if descending else 1) * counts.get(a.id, 0), a.created_at, a.id),
        )
        page = order[first : first + size]
        views = await self._views(tenant_id, page)
        return [RankedAccount(v, counts.get(v.account.id, 0)) for v in views], total

    async def referral_series(
        self, tenant_id: UUID, account_id: UUID, start: date, end: date, period: Period
    ) -> list[tuple[date, int]]:
        _span(start, end)
        account = await self._existing(tenant_id, account_id)
        return await self._referrals.series(
            tenant_id, await self._source(account), start, end, period
        )

    # ---- visit plans ------------------------------------------------------------------

    async def _plan(self, tenant_id: UUID, plan_id: UUID) -> VisitPlan:
        found = await self._store.get_plan(tenant_id, plan_id)
        if found is None or found.tenant_id != tenant_id or not self._in_scope(found.rep_user_id):
            raise NotFoundError("that visit plan is not in your records")
        return found

    async def _locked_plan(self, tenant_id: UUID, plan_id: UUID) -> VisitPlan:
        found = await self._store.lock_plan(tenant_id, plan_id)
        if found is None or found.tenant_id != tenant_id or not self._in_scope(found.rep_user_id):
            raise NotFoundError("that visit plan is not in your records")
        return found

    async def plans(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        rep_user_id: UUID | None = None,
        statuses: Collection[PlanStatus] = (),
        day_from: date | None = None,
        day_to: date | None = None,
        sort: PlanSort = "-day",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[VisitPlan], int]:
        _dates(day_from, day_to)
        size, start = _page(limit, offset)
        return await self._store.plans(
            tenant_id,
            PlanQuery(
                q=_search(q),
                rep_user_id=rep_user_id,
                reps=self._scoped(),
                statuses=tuple(statuses),
                day_from=day_from,
                day_to=day_to,
                sort=sort,
                limit=size,
                offset=start,
            ),
        )

    async def plan(self, tenant_id: UUID, plan_id: UUID) -> tuple[VisitPlan, list[Stop]]:
        found = await self._plan(tenant_id, plan_id)
        return found, await self._store.stops(tenant_id, plan_id)

    async def add_plan(
        self, tenant_id: UUID, by: UUID, *, rep_user_id: UUID, day: date, notes: str = ""
    ) -> VisitPlan:
        await self._owner(tenant_id, rep_user_id)
        if day < self.today() - timedelta(days=1):
            raise ValidationError("a visit plan is for today or a later day")
        now = self._now()
        plan = VisitPlan(
            id=self._new_id(),
            tenant_id=tenant_id,
            rep_user_id=rep_user_id,
            day=day,
            status="planned",
            created_at=now,
            updated_at=now,
            notes=clean_line(notes, MAX_OUTCOME, "the notes"),
            created_by=by,
        )
        await self._store.add_plan(plan)
        await self._history("visit_plan", plan.id, tenant_id, None, "planned", by=by)
        return plan

    async def add_stop(
        self,
        tenant_id: UUID,
        by: UUID,
        plan_id: UUID,
        *,
        account_id: UUID,
        planned_at: time | None = None,
        minutes: int = 30,
        book: bool = False,
        resource_id: UUID | None = None,
        type_id: UUID | None = None,
    ) -> Stop:
        """A stop at an account. With `book`, an appointment is booked through scheduling
        at the planned time (the branch's local time)."""
        plan = await self._locked_plan(tenant_id, plan_id)
        if plan.status != "planned":
            raise ConflictError("stops are added only to a plan still planned")
        account = await self._existing(tenant_id, account_id)
        if account.status == "lost":
            raise ValidationError("that account is lost")
        stops = await self._store.stops(tenant_id, plan_id)
        if len(stops) >= MAX_STOPS:
            raise ValidationError(f"a visit plan has at most {MAX_STOPS} stops")
        if any(s.account_id == account_id and s.status == "planned" for s in stops):
            raise ConflictError("that account is already a stop on this plan")
        length = check_stop(minutes)
        now = self._now()
        stop = Stop(
            id=self._new_id(),
            tenant_id=tenant_id,
            plan_id=plan_id,
            account_id=account_id,
            position=len(stops) + 1,
            created_at=now,
            updated_at=now,
            planned_at=planned_at,
            minutes=length,
        )
        if book:
            if planned_at is None:
                raise ValidationError("give the time to book an appointment")
            if self._appointments is None:
                raise ValidationError("appointments are not available here")
            entry = (await self._views(tenant_id, [account]))[0]
            appointment = await self._appointments.book(
                tenant_id,
                by,
                stop_id=stop.id,
                starts_at=datetime.combine(plan.day, planned_at),
                minutes=length,
                resource_id=resource_id,
                type_id=type_id,
                purpose=f"Visit: {entry.name}"[:120] if entry.name else "Visit",
            )
            stop = replace(stop, appointment_id=appointment)
        await self._store.add_stop(stop)
        return stop

    async def _stop(self, tenant_id: UUID, plan_id: UUID, stop_id: UUID) -> Stop:
        found = await self._store.get_stop(tenant_id, stop_id)
        if found is None or found.tenant_id != tenant_id or found.plan_id != plan_id:
            raise NotFoundError("that stop is not on this plan")
        return found

    async def visit_stop(
        self,
        tenant_id: UUID,
        by: UUID,
        plan_id: UUID,
        stop_id: UUID,
        *,
        kind: ActivityKind = "visit",
        outcome: str = "",
        notes: str = "",
        follow_up_on: date | None = None,
        contact_id: UUID | None = None,
    ) -> tuple[Stop, Activity]:
        """The rep was there: an activity is kept and the stop is visited."""
        plan = await self._locked_plan(tenant_id, plan_id)
        if plan.status != "planned":
            raise ConflictError("the visit plan is no longer planned")
        stop = await self._stop(tenant_id, plan_id, stop_id)
        if stop.status != "planned":
            raise ConflictError(f"the stop is already {stop.status}")
        activity = await self.record_activity(
            tenant_id,
            by,
            stop.account_id,
            kind=kind,
            outcome=outcome,
            notes=notes,
            follow_up_on=follow_up_on,
            contact_id=contact_id,
            stop_id=stop.id,
        )
        visited = replace(stop, status="visited", activity_id=activity.id, updated_at=self._now())
        await self._store.save_stop(visited)
        return visited, activity

    async def skip_stop(
        self, tenant_id: UUID, by: UUID, plan_id: UUID, stop_id: UUID, reason: str
    ) -> Stop:
        plan = await self._locked_plan(tenant_id, plan_id)
        if plan.status != "planned":
            raise ConflictError("the visit plan is no longer planned")
        stop = await self._stop(tenant_id, plan_id, stop_id)
        if stop.status != "planned":
            raise ConflictError(f"the stop is already {stop.status}")
        cleaned = clean_line(reason, 500, "a reason")
        if not cleaned:
            raise ValidationError("say why")
        if stop.appointment_id is not None and self._appointments is not None:
            await self._appointments.cancel(tenant_id, by, stop.appointment_id, cleaned)
        skipped = replace(stop, status="skipped", reason=cleaned, updated_at=self._now())
        await self._store.save_stop(skipped)
        return skipped

    async def move_plan(
        self, tenant_id: UUID, by: UUID, plan_id: UUID, to: PlanStatus, reason: str = ""
    ) -> VisitPlan:
        """Done or cancelled, with a history line. Cancelling skips the stops still planned
        and cancels their appointments."""
        plan = await self._locked_plan(tenant_id, plan_id)
        cleaned = check_plan_move(plan.status, to, reason)
        if to == "cancelled":
            for stop in await self._store.stops(tenant_id, plan_id):
                if stop.status != "planned":
                    continue
                if stop.appointment_id is not None and self._appointments is not None:
                    await self._appointments.cancel(tenant_id, by, stop.appointment_id, cleaned)
                await self._store.save_stop(
                    replace(stop, status="skipped", reason=cleaned, updated_at=self._now())
                )
        moved = replace(plan, status=to, status_reason=cleaned, updated_at=self._now())
        await self._store.save_plan(moved)
        await self._history(
            "visit_plan", plan.id, tenant_id, plan.status, to, by=by, reason=cleaned
        )
        return moved

    # ---- goals ------------------------------------------------------------------------

    async def _progress(self, goal: Goal) -> int:
        tenant_id, rep = goal.tenant_id, goal.rep_user_id
        start, end = goal.period_start, goal.period_end
        match goal.metric:
            case "visits":
                return await self._store.count_activities(tenant_id, rep, ("visit",), start, end)
            case "activities":
                return await self._store.count_activities(tenant_id, rep, (), start, end)
            case "new_accounts":
                return await self._store.won(tenant_id, rep, start, end)
            case "referrals":
                owned = await self._store.owned_by(tenant_id, rep)
                if not owned:
                    return 0
                sources = [await self._source(a) for a in owned]
                counts = await self._referrals.counts(tenant_id, sources, start, end)
                return sum(counts.values())

    async def goals(
        self,
        tenant_id: UUID,
        *,
        rep_user_id: UUID | None = None,
        metric: GoalMetric | None = None,
        period_from: date | None = None,
        period_to: date | None = None,
        sort: GoalSort = "-period_start",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[GoalProgress], int]:
        _dates(period_from, period_to)
        size, start = _page(limit, offset)
        found, total = await self._store.goals(
            tenant_id,
            GoalQuery(
                rep_user_id=rep_user_id,
                metric=metric,
                period_from=period_from,
                period_to=period_to,
                sort=sort,
                limit=size,
                offset=start,
            ),
        )
        return [GoalProgress(g, await self._progress(g)) for g in found], total

    async def add_goal(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        rep_user_id: UUID,
        metric: GoalMetric,
        period_start: date,
        period_end: date,
        target: int,
    ) -> GoalProgress:
        await self._owner(tenant_id, rep_user_id)
        check_goal(period_start, period_end, target)
        now = self._now()
        goal = Goal(
            id=self._new_id(),
            tenant_id=tenant_id,
            rep_user_id=rep_user_id,
            metric=metric,
            period_start=period_start,
            period_end=period_end,
            target=target,
            created_at=now,
            updated_at=now,
            created_by=by,
        )
        await self._store.add_goal(goal)
        return GoalProgress(goal, await self._progress(goal))

    async def change_goal(self, tenant_id: UUID, goal_id: UUID, *, target: int) -> GoalProgress:
        found = await self._store.get_goal(tenant_id, goal_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that goal is not in your records")
        check_goal(found.period_start, found.period_end, target)
        changed = replace(found, target=target, updated_at=self._now())
        await self._store.save_goal(changed)
        return GoalProgress(changed, await self._progress(changed))

    # ---- settings and the job ---------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> Settings:
        return await self._store.settings(tenant_id) or Settings(tenant_id=tenant_id)

    async def save_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        quiet_days: int,
        history_days: int,
        min_referrals: int,
        alerts: bool,
    ) -> Settings:
        saved = check_settings(
            Settings(
                tenant_id=tenant_id,
                quiet_days=quiet_days,
                history_days=history_days,
                min_referrals=min_referrals,
                alerts=alerts,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._store.save_settings(saved)
        return saved

    async def find_quiet(self, tenant_id: UUID) -> int:
        """Raise a "Needs you" item, once, for each active or dormant account that sent no
        order in the quiet days after sending at least the minimum in the days before;
        an account that sends again is watched afresh. Returns how many were raised."""
        settings = await self.settings(tenant_id)
        accounts = await self._store.accounts_with_status(tenant_id, ("active", "dormant"))
        if not accounts:
            return 0
        windows = quiet_windows(settings, self.today())
        sources = [await self._source(a) for a in accounts]
        recent = await self._referrals.counts(
            tenant_id, sources, windows.recent_start, windows.today
        )
        before = await self._referrals.counts(
            tenant_id, sources, windows.before_start, windows.before_end
        )
        raised = 0
        for account in accounts:
            quiet = gone_quiet(settings, recent.get(account.id, 0), before.get(account.id, 0))
            if quiet and account.quiet_alerted_at is None:
                if settings.alerts and self._queue is not None:
                    (view,) = await self._views(tenant_id, [account])
                    await self._queue.raise_item(
                        account,
                        GONE_QUIET,
                        f"{view.name or 'An account'} sent no order in"
                        f" {settings.quiet_days} days; it sent"
                        f" {before.get(account.id, 0)} in the {settings.history_days}"
                        " days before",
                    )
                    raised += 1
                locked = await self._locked(tenant_id, account.id)
                await self._store.save_account(
                    replace(locked, quiet_alerted_at=self._now(), updated_at=self._now())
                )
            elif not quiet and account.quiet_alerted_at is not None and recent.get(account.id):
                locked = await self._locked(tenant_id, account.id)
                await self._store.save_account(
                    replace(locked, quiet_alerted_at=None, updated_at=self._now())
                )
        return raised
