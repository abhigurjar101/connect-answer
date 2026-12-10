"""The scheduling use cases: resources, hours, blocks, types, free slots, and the one booking
path for people, AI employees and contacts on a secure link.

Who may do it is decided before the call, by the route's permission or by the calling
module. Every call names the organization; a record of another organization is answered as
not found. `book` is the only way an appointment is made and `move`, `assign` and
`reschedule` the only ways its status changes, each with a history line. A booking with a
resource must fall inside the resource's working hours (its own, else its branch's) and
outside every holiday and time off; the lowest free seat is taken under a lock on the
resource, and the database refuses a seat held twice whatever the code does.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

from connect.modules.scheduling.application.ports import (
    AppointmentWatcher,
    Branches,
    NoticeKind,
    Notices,
    OrderEvents,
    SchedulingStore,
    WorkQueue,
)
from connect.modules.scheduling.domain.appointments import (
    KEPT,
    LIVE,
    RELEASES,
    STATUSES,
    Appointment,
    Booker,
    BookingDraft,
    Move,
    Status,
    check_move,
    clean_purpose,
    clean_record_type,
)
from connect.modules.scheduling.domain.calendar import (
    DEFAULT_TIME_ZONE,
    AppointmentType,
    Block,
    BlockKind,
    HoursException,
    HoursOwner,
    HoursRule,
    Interval,
    Load,
    Mode,
    Resource,
    ResourceKind,
    Settings,
    Slot,
    Stretch,
    WorkingTime,
    blocked,
    check_block,
    check_capacity,
    check_exception_rules,
    check_rule,
    check_settings,
    check_type,
    clean_code,
    clean_feed_ref,
    clean_name,
    clean_reason,
    clean_stretches,
    clean_week,
    day_load,
    free_seat,
    free_slots,
    hold_range,
    next_year,
    within_hours,
    zone,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
MAX_ADDRESS = 300
MAX_LENGTH = timedelta(hours=24)
UNCONFIRMED = "appointment_unconfirmed"
"""The kind of "Needs you" item for an appointment not confirmed close to its time."""
CLASH_DAYS = 90
"""How far ahead a change of working hours is checked against the appointments booked."""
MAX_CALENDAR_DAYS = 62
YEAR_AHEAD = timedelta(days=366)
"""A yearly holiday's next date is added once it is less than this far ahead."""


class SchedulingService:
    def __init__(
        self,
        store: SchedulingStore,
        branches: Branches,
        *,
        notices: Notices | None = None,
        queue: WorkQueue | None = None,
        self_alerting: Collection[str] = (),
        order_events: OrderEvents | None = None,
        watchers: Sequence[AppointmentWatcher] = (),
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        # Told of every booking and move, in the same transaction (integrations' HL7 feed).
        self._watchers = tuple(watchers)
        self._branches = branches
        self._notices = notices
        self._queue = queue
        # Moves an appointment's order on a booking event, as the client chose. None: no
        # order moves (a module's own port, a test).
        self._order_events = order_events
        # The modules that raise their own item for an unconfirmed appointment (Intake).
        self._self_alerting = frozenset(self_alerting)
        self._now = now
        self._new_id = new_id

    def now(self) -> datetime:
        return self._now()

    # ---- resources ---------------------------------------------------------------------

    async def resource(self, tenant_id: UUID, resource_id: UUID) -> Resource:
        found = await self._store.get_resource(tenant_id, resource_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("resource not found")
        return found

    async def resources(
        self,
        tenant_id: UUID,
        *,
        branch_id: UUID | None = None,
        kind: ResourceKind | None = None,
        active_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Resource], int]:
        return await self._store.resources(
            tenant_id,
            branch_id=branch_id,
            kind=kind,
            active_only=active_only,
            limit=min(limit, MAX_PAGE),
            offset=offset,
        )

    async def zone_of(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        """The time zone a branch's times are read in."""
        return await self._check_branch(tenant_id, branch_id)

    async def _check_branch(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        """The branch's time zone, else the organization's, else the default."""
        if branch_id is not None:
            found = await self._branches.time_zone(tenant_id, branch_id)
            if found is None:
                raise ValidationError("that branch is not one of the organization's")
            if found:
                return found
        return await self._branches.default_zone(tenant_id) or DEFAULT_TIME_ZONE

    async def add_resource(
        self,
        tenant_id: UUID,
        *,
        name: str,
        kind: ResourceKind,
        branch_id: UUID | None,
        capacity: int = 1,
        user_id: UUID | None = None,
        feed_ref: str = "",
        vehicle_id: UUID | None = None,
    ) -> Resource:
        await self._check_branch(tenant_id, branch_id)
        vehicle_id = await self._vehicle(tenant_id, kind, vehicle_id)
        now = self._now()
        resource = Resource(
            id=self._new_id(),
            tenant_id=tenant_id,
            name=clean_name(name),
            kind=kind,
            branch_id=branch_id,
            capacity=check_capacity(capacity),
            user_id=user_id if kind == "person" else None,
            created_at=now,
            updated_at=now,
            feed_ref=clean_feed_ref(feed_ref),
            vehicle_id=vehicle_id,
        )
        await self._store.add_resource(resource)
        return resource

    async def change_resource(
        self,
        tenant_id: UUID,
        resource_id: UUID,
        *,
        name: str,
        branch_id: UUID | None,
        capacity: int,
        user_id: UUID | None = None,
        feed_ref: str | None = None,
        vehicle_id: UUID | None = None,
    ) -> Resource:
        """A lower capacity applies to bookings made from now; those already held keep
        their seats. A route feed id of None is kept as it is."""
        found = await self.resource(tenant_id, resource_id)
        await self._check_branch(tenant_id, branch_id)
        vehicle_id = await self._vehicle(tenant_id, found.kind, vehicle_id)
        changed = replace(
            found,
            name=clean_name(name),
            branch_id=branch_id,
            capacity=check_capacity(capacity),
            user_id=user_id if found.kind == "person" else None,
            feed_ref=found.feed_ref if feed_ref is None else clean_feed_ref(feed_ref),
            vehicle_id=vehicle_id,
            updated_at=self._now(),
        )
        await self._store.save_resource(changed)
        return changed

    async def _vehicle(
        self, tenant_id: UUID, kind: ResourceKind, vehicle_id: UUID | None
    ) -> UUID | None:
        """The truck a person drives: a vehicle resource of the organization."""
        if vehicle_id is None or kind != "person":
            return None
        vehicle = await self.resource(tenant_id, vehicle_id)
        if vehicle.kind != "vehicle":
            raise ValidationError("the truck a person drives is a vehicle resource")
        return vehicle.id

    async def set_resource_active(
        self, tenant_id: UUID, resource_id: UUID, active: bool
    ) -> Resource:
        """An inactive resource takes no new bookings; its booked appointments stay."""
        found = await self.resource(tenant_id, resource_id)
        changed = replace(found, active=active, updated_at=self._now())
        await self._store.save_resource(changed)
        return changed

    # ---- hours -------------------------------------------------------------------------

    async def week(self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID) -> list[Interval]:
        if owner == "resource":
            await self.resource(tenant_id, owner_id)
        else:
            await self._check_branch(tenant_id, owner_id)
        return await self._store.week(tenant_id, owner, owner_id)

    async def set_week(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID, intervals: Sequence[Interval]
    ) -> list[Interval]:
        """Replace the week. Appointments already booked stay booked."""
        await self.week(tenant_id, owner, owner_id)
        week = clean_week(intervals)
        await self._store.replace_week(tenant_id, owner, owner_id, week)
        return list(week)

    async def _working(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID, first: date, last: date
    ) -> WorkingTime:
        return WorkingTime(
            week=tuple(await self._store.week(tenant_id, owner, owner_id)),
            rules=tuple(r for r in await self._store.rules(tenant_id, owner, owner_id) if r.active),
            exceptions=tuple(
                e
                for e in await self._store.exceptions(tenant_id, owner, owner_id, first, last)
                if e.active
            ),
        )

    async def _uses_branch_hours(self, resource: Resource) -> bool:
        if resource.branch_id is None:
            return False
        own = await self._store.week(resource.tenant_id, "resource", resource.id)
        rules = await self._store.rules(resource.tenant_id, "resource", resource.id)
        return not own and not any(r.active for r in rules)

    async def _hours(
        self, resource: Resource, first: date | None = None, last: date | None = None
    ) -> WorkingTime:
        """The resource's own week and series, else its branch's; the one-day changes of
        both, its own winning."""
        start = first or self._now().date() - timedelta(days=1)
        end = last or start + timedelta(days=CLASH_DAYS)
        own = await self._working(resource.tenant_id, "resource", resource.id, start, end)
        if resource.branch_id is None or own.week or own.rules:
            return own
        branch = await self._working(resource.tenant_id, "branch", resource.branch_id, start, end)
        return replace(branch, exceptions=branch.exceptions + own.exceptions)

    async def working_now(self, resource: Resource, moment: datetime) -> bool:
        """The moment falls inside one of the resource's working stretches."""
        time_zone = await self._check_branch(resource.tenant_id, resource.branch_id)
        day = moment.astimezone(zone(time_zone)).date()
        hours = await self._hours(resource, day, day)
        return within_hours(hours, moment, moment + timedelta(minutes=1), time_zone)

    # ---- repeating hours and one-day changes ----------------------------------------------

    async def _owner(self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID) -> None:
        if owner == "resource":
            await self.resource(tenant_id, owner_id)
        else:
            await self._check_branch(tenant_id, owner_id)

    async def hour_rules(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID
    ) -> list[HoursRule]:
        await self._owner(tenant_id, owner, owner_id)
        return await self._store.rules(tenant_id, owner, owner_id)

    async def _rule(self, tenant_id: UUID, rule_id: UUID) -> HoursRule:
        found = await self._store.get_rule(tenant_id, rule_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("series not found")
        return found

    async def add_hour_rule(
        self,
        tenant_id: UUID,
        by: UUID,
        owner: HoursOwner,
        owner_id: UUID,
        *,
        starts_on: date,
        intervals: Sequence[Interval],
        every_weeks: int = 1,
        ends_on: date | None = None,
        note: str = "",
    ) -> tuple[HoursRule, list[Appointment]]:
        """A repeating series of working hours. Appointments already booked stay booked;
        those it leaves outside the hours are listed for a person to move."""
        await self._owner(tenant_id, owner, owner_id)
        rule = check_rule(
            HoursRule(
                id=self._new_id(),
                tenant_id=tenant_id,
                owner=owner,
                owner_id=owner_id,
                starts_on=starts_on,
                ends_on=ends_on,
                every_weeks=every_weeks,
                intervals=clean_week(intervals),
                note=clean_reason(note, needed=False),
                created_at=self._now(),
                created_by=by,
            )
        )
        await self._store.add_rule(rule)
        return rule, await self.clashes(tenant_id, owner, owner_id, starts_on)

    async def end_hour_rule(
        self, tenant_id: UUID, by: UUID, rule_id: UUID, last_day: date
    ) -> tuple[HoursRule, list[Appointment]]:
        """The series stops after `last_day`; ended before it started, it is switched off."""
        found = await self._rule(tenant_id, rule_id)
        if not found.active:
            raise ConflictError("the series is already switched off")
        if last_day < found.starts_on:
            ended = replace(found, active=False)
        else:
            ended = replace(found, ends_on=min(last_day, found.ends_on or last_day))
        await self._store.save_rule(ended)
        start = max(last_day + timedelta(days=1), found.starts_on)
        return ended, await self.clashes(tenant_id, found.owner, found.owner_id, start)

    def _split(
        self,
        rule: HoursRule,
        by: UUID | None,
        *,
        from_day: date,
        intervals: Sequence[Interval],
        every_weeks: int | None,
        note: str,
    ) -> tuple[HoursRule, HoursRule]:
        if not rule.active:
            raise ConflictError("the series is switched off")
        if from_day <= rule.starts_on:
            raise ValidationError("split a series on a day after it starts")
        if rule.ends_on is not None and from_day > rule.ends_on:
            raise ValidationError("split a series on a day before it ends")
        ended = replace(rule, ends_on=from_day - timedelta(days=1))
        new = check_rule(
            HoursRule(
                id=self._new_id(),
                tenant_id=rule.tenant_id,
                owner=rule.owner,
                owner_id=rule.owner_id,
                starts_on=from_day,
                ends_on=rule.ends_on,
                every_weeks=every_weeks or rule.every_weeks,
                intervals=clean_week(intervals),
                note=clean_reason(note, needed=False),
                split_from=rule.id,
                created_at=self._now(),
                created_by=by,
            )
        )
        return ended, new

    async def preview_split(
        self,
        tenant_id: UUID,
        rule_id: UUID,
        *,
        from_day: date,
        intervals: Sequence[Interval],
        every_weeks: int | None = None,
    ) -> list[Appointment]:
        """What a split would leave outside the hours: nothing is saved."""
        rule = await self._rule(tenant_id, rule_id)
        ended, new = self._split(
            rule, None, from_day=from_day, intervals=intervals, every_weeks=every_weeks, note=""
        )
        last = from_day + timedelta(days=CLASH_DAYS)
        current = await self._working(tenant_id, rule.owner, rule.owner_id, from_day, last)
        rules = (*(r for r in current.rules if r.id != rule.id), ended, new)
        return await self.clashes(
            tenant_id, rule.owner, rule.owner_id, from_day, hours=replace(current, rules=rules)
        )

    async def split_rule(
        self,
        tenant_id: UUID,
        by: UUID,
        rule_id: UUID,
        *,
        from_day: date,
        intervals: Sequence[Interval],
        every_weeks: int | None = None,
        note: str = "",
    ) -> tuple[HoursRule, HoursRule, list[Appointment]]:
        """The series ends the day before `from_day` and a new one with these hours starts
        that day. Appointments already booked stay booked; those now outside the hours are
        listed for a person to give to another resource or move."""
        rule = await self._rule(tenant_id, rule_id)
        ended, new = self._split(
            rule, by, from_day=from_day, intervals=intervals, every_weeks=every_weeks, note=note
        )
        await self._store.save_rule(ended)
        await self._store.add_rule(new)
        return ended, new, await self.clashes(tenant_id, rule.owner, rule.owner_id, from_day)

    async def hour_exceptions(
        self, tenant_id: UUID, owner: HoursOwner, owner_id: UUID, first: date, last: date
    ) -> list[HoursException]:
        await self._owner(tenant_id, owner, owner_id)
        if (last - first).days > 400:
            raise ValidationError("look at most 400 days at a time")
        found = await self._store.exceptions(tenant_id, owner, owner_id, first, last)
        return [e for e in found if e.active]

    async def add_hour_exception(
        self,
        tenant_id: UUID,
        by: UUID,
        owner: HoursOwner,
        owner_id: UUID,
        *,
        day: date,
        stretches: Sequence[Stretch],
        reason: str = "",
        capacity: int | None = None,
        type_ids: Sequence[UUID] = (),
    ) -> tuple[HoursException, list[Appointment]]:
        """One day with other hours, or none. It replaces an earlier change of the same
        day. Appointments that day outside the new hours are listed for a person. The
        hours may take their own number of appointments at once, and may be kept for some
        appointment types only."""
        await self._owner(tenant_id, owner, owner_id)
        capacity, kept = check_exception_rules(capacity, type_ids)
        for type_id in kept:
            await self.appointment_type(tenant_id, type_id)
        for earlier in await self._store.exceptions(tenant_id, owner, owner_id, day, day):
            if earlier.active:
                await self._store.save_exception(replace(earlier, active=False))
        change = HoursException(
            id=self._new_id(),
            tenant_id=tenant_id,
            owner=owner,
            owner_id=owner_id,
            day=day,
            stretches=clean_stretches(stretches),
            reason=clean_reason(reason, needed=False),
            created_at=self._now(),
            created_by=by,
            capacity=capacity,
            type_ids=kept,
        )
        await self._store.add_exception(change)
        return change, await self.clashes(tenant_id, owner, owner_id, day, last_day=day)

    async def remove_hour_exception(self, tenant_id: UUID, exception_id: UUID) -> HoursException:
        found = await self._store.get_exception(tenant_id, exception_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that change of hours was not found")
        if not found.active:
            raise ConflictError("that change of hours is already removed")
        removed = replace(found, active=False)
        await self._store.save_exception(removed)
        return removed

    async def clashes(
        self,
        tenant_id: UUID,
        owner: HoursOwner,
        owner_id: UUID,
        first_day: date,
        *,
        last_day: date | None = None,
        hours: WorkingTime | None = None,
    ) -> list[Appointment]:
        """The appointments still to happen, from `first_day` (for 90 days unless a last
        day is given), with a resource working these hours, that fall outside them. With
        `hours`, the owner's hours as they would be."""
        last = last_day or first_day + timedelta(days=CLASH_DAYS)
        if owner == "resource":
            resources = [await self.resource(tenant_id, owner_id)]
        else:
            await self._check_branch(tenant_id, owner_id)
            found, _total = await self._store.resources(
                tenant_id,
                branch_id=owner_id,
                kind=None,
                active_only=False,
                limit=MAX_PAGE,
                offset=0,
            )
            resources = [r for r in found if await self._uses_branch_hours(r)]
        start = datetime.combine(first_day, datetime.min.time(), UTC) - timedelta(days=1)
        end = datetime.combine(last, datetime.min.time(), UTC) + timedelta(days=2)
        out: list[Appointment] = []
        for resource in resources:
            working = hours
            if working is None:
                working = await self._hours(resource, first_day, last)
            elif owner == "branch":
                own = await self._working(tenant_id, "resource", resource.id, first_day, last)
                working = replace(working, exceptions=working.exceptions + own.exceptions)
            booked, _total = await self._store.appointments(
                tenant_id,
                starts=start,
                ends=end,
                statuses=LIVE,
                resource_id=resource.id,
                branch_id=None,
                record_type=None,
                record_id=None,
                order_id=None,
                contact_id=None,
                limit=2000,
                offset=0,
            )
            for appointment in booked:
                local = appointment.starts_at.astimezone(zone(appointment.time_zone)).date()
                if not first_day <= local <= last:
                    continue
                if not within_hours(
                    working, appointment.starts_at, appointment.ends_at, appointment.time_zone
                ):
                    out.append(appointment)
        return sorted(out, key=lambda a: (a.starts_at, a.id))

    # ---- blocks ------------------------------------------------------------------------

    async def add_block(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        kind: BlockKind,
        starts_at: datetime,
        ends_at: datetime,
        reason: str,
        branch_id: UUID | None = None,
        resource_id: UUID | None = None,
        yearly: bool = False,
    ) -> Block:
        """A holiday or time off. It blocks new bookings at once; appointments already
        booked in it stay booked and are listed with it, for a person to move. A yearly
        holiday also gets next year's date once that is less than a year ahead."""
        if resource_id is not None:
            resource = await self.resource(tenant_id, resource_id)
            branch_id = resource.branch_id
        elif branch_id is not None:
            await self._check_branch(tenant_id, branch_id)
        block_id = self._new_id()
        block = check_block(
            Block(
                id=block_id,
                tenant_id=tenant_id,
                kind=kind,
                starts_at=_utc(starts_at),
                ends_at=_utc(ends_at),
                reason=clean_reason(reason, needed=False),
                branch_id=branch_id if kind == "holiday" else None,
                resource_id=resource_id,
                created_by=by,
                created_at=self._now(),
                yearly=yearly,
                series_id=block_id if yearly else None,
            )
        )
        await self._store.add_block(block)
        if yearly:
            await self.roll_yearly(tenant_id)
        return block

    async def remove_block(
        self, tenant_id: UUID, by: UUID, block_id: UUID, *, every_year: bool = False
    ) -> Block:
        """Removes the block. For a yearly holiday with `every_year`, it stops repeating:
        this year's and every later year's are removed, earlier years' are kept."""
        found = await self._store.get_block(tenant_id, block_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("block not found")
        if not found.active and not every_year:
            raise ConflictError("the block is already removed")
        now = self._now()
        removed = replace(found, active=False, removed_at=found.removed_at or now, removed_by=by)
        if every_year and found.series_id is not None:
            for other in await self._store.yearly(tenant_id):
                if other.series_id != found.series_id or other.id == found.id:
                    continue
                later = other.starts_at >= found.starts_at
                await self._store.save_block(
                    replace(
                        other,
                        yearly=False,
                        active=other.active and not later,
                        removed_at=other.removed_at or (now if later else None),
                        removed_by=other.removed_by or (by if later else None),
                    )
                )
            removed = replace(removed, yearly=False)
        await self._store.save_block(removed)
        return removed

    async def change_block(
        self,
        tenant_id: UUID,
        by: UUID,
        block_id: UUID,
        *,
        starts_at: datetime,
        ends_at: datetime,
        reason: str,
    ) -> Block:
        """Moves time off to other times, or gives it another note. The block is kept and
        marked removed, and a new one takes its place, so what it was stays on record. A
        holiday is changed by removing it and adding another."""
        found = await self._store.get_block(tenant_id, block_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("block not found")
        if not found.active:
            raise ConflictError("the block is already removed")
        if found.kind != "time_off":
            raise ValidationError("a holiday is changed by removing it and adding another")
        now = self._now()
        changed = check_block(
            replace(
                found,
                id=self._new_id(),
                starts_at=_utc(starts_at),
                ends_at=_utc(ends_at),
                reason=clean_reason(reason, needed=False),
                created_by=by,
                created_at=now,
                source="person",
                legacy_id=None,
            )
        )
        await self._store.save_block(replace(found, active=False, removed_at=now, removed_by=by))
        await self._store.add_block(changed)
        return changed

    async def roll_yearly(self, tenant_id: UUID) -> int:
        """Add next year's date of each yearly holiday once it is less than a year ahead.
        A year a person removed stays removed; a holiday that stopped repeating adds none.
        Returns how many were added."""
        series: dict[UUID, list[Block]] = {}
        for block in await self._store.yearly(tenant_id):
            if block.series_id is not None:
                series.setdefault(block.series_id, []).append(block)
        horizon = self._now() + YEAR_AHEAD
        added = 0
        for blocks in series.values():
            if not all(b.yearly for b in blocks):
                continue
            latest = max(blocks, key=lambda b: b.starts_at)
            time_zone = await self._check_branch(tenant_id, latest.branch_id)
            while True:
                starts_at, ends_at = next_year(latest, time_zone)
                if starts_at > horizon:
                    break
                latest = replace(
                    latest,
                    id=self._new_id(),
                    starts_at=starts_at,
                    ends_at=ends_at,
                    active=True,
                    removed_at=None,
                    removed_by=None,
                    created_by=None,
                    created_at=self._now(),
                    legacy_id=None,
                    source="person",
                )
                await self._store.add_block(latest)
                added += 1
        return added

    async def blocks(self, tenant_id: UUID, starts: datetime, ends: datetime) -> list[Block]:
        return await self._store.blocks(tenant_id, _utc(starts), _utc(ends), active_only=True)

    async def booked_in(self, tenant_id: UUID, block: Block) -> list[Appointment]:
        """The appointments still to happen that a block falls on."""
        found, _total = await self._store.appointments(
            tenant_id,
            starts=block.starts_at - MAX_LENGTH,
            ends=block.ends_at,
            statuses=LIVE,
            resource_id=block.resource_id,
            branch_id=block.branch_id,
            record_type=None,
            record_id=None,
            order_id=None,
            contact_id=None,
            limit=MAX_PAGE,
            offset=0,
        )
        return [a for a in found if a.ends_at > block.starts_at and a.starts_at < block.ends_at]

    # ---- types -------------------------------------------------------------------------

    async def appointment_type(self, tenant_id: UUID, type_id: UUID) -> AppointmentType:
        found = await self._store.get_type(tenant_id, type_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("appointment type not found")
        return found

    async def types(self, tenant_id: UUID, *, active_only: bool = False) -> list[AppointmentType]:
        return await self._store.types(tenant_id, active_only=active_only)

    async def add_type(
        self,
        tenant_id: UUID,
        *,
        code: str,
        name: str,
        minutes: int,
        mode: Mode,
        buffer_minutes: int = 0,
        resource_kinds: Sequence[ResourceKind] = ("person",),
    ) -> AppointmentType:
        now = self._now()
        kind = check_type(
            AppointmentType(
                id=self._new_id(),
                tenant_id=tenant_id,
                code=clean_code(code),
                name=clean_name(name),
                minutes=minutes,
                mode=mode,
                buffer_minutes=buffer_minutes,
                resource_kinds=tuple(dict.fromkeys(resource_kinds)),
                created_at=now,
                updated_at=now,
            )
        )
        await self._store.add_type(kind)
        return kind

    async def change_type(
        self,
        tenant_id: UUID,
        type_id: UUID,
        *,
        name: str,
        minutes: int,
        mode: Mode,
        buffer_minutes: int,
        resource_kinds: Sequence[ResourceKind],
        active: bool,
    ) -> AppointmentType:
        """Applies to bookings made from now."""
        found = await self.appointment_type(tenant_id, type_id)
        changed = check_type(
            replace(
                found,
                name=clean_name(name),
                minutes=minutes,
                mode=mode,
                buffer_minutes=buffer_minutes,
                resource_kinds=tuple(dict.fromkeys(resource_kinds)),
                active=active,
                updated_at=self._now(),
            )
        )
        await self._store.save_type(changed)
        return changed

    # ---- settings ----------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> Settings:
        return await self._store.settings(tenant_id) or Settings(tenant_id=tenant_id)

    async def save_settings(self, settings: Settings, by: UUID) -> Settings:
        saved = check_settings(replace(settings, updated_at=self._now(), updated_by=by))
        await self._store.save_settings(saved)
        return saved

    # ---- free slots --------------------------------------------------------------------

    async def slots(
        self,
        tenant_id: UUID,
        *,
        type_id: UUID,
        first_day: date,
        last_day: date,
        branch_id: UUID | None = None,
        resource_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Slot], int]:
        """The free slots of a type, soonest first, a page at a time, and how many fit."""
        kind = await self.appointment_type(tenant_id, type_id)
        if not kind.active:
            raise ValidationError("that appointment type is switched off")
        if resource_id is not None:
            resources = [await self.resource(tenant_id, resource_id)]
        else:
            await self._check_branch(tenant_id, branch_id)
            resources, _total = await self._store.resources(
                tenant_id,
                branch_id=branch_id,
                kind=None,
                active_only=True,
                limit=MAX_PAGE,
                offset=0,
            )
        weeks: dict[UUID, WorkingTime] = {}
        zones: dict[UUID, str] = {}
        for resource in resources:
            weeks[resource.id] = await self._hours(resource, first_day, last_day)
            zones[resource.id] = await self._check_branch(tenant_id, resource.branch_id)
        start = datetime.combine(first_day, datetime.min.time(), UTC) - timedelta(days=1)
        end = datetime.combine(last_day, datetime.min.time(), UTC) + timedelta(days=2)
        blocks = await self._store.blocks(tenant_id, start, end, active_only=True)
        held = await self._store.held(tenant_id, [r.id for r in resources], start, end)
        found = free_slots(
            kind,
            resources,
            weeks,
            zones,
            blocks,
            held,
            first_day=first_day,
            last_day=last_day,
            now=self._now(),
        )
        limit = min(limit, MAX_PAGE)
        return found[offset : offset + limit], len(found)

    # ---- appointments ------------------------------------------------------------------

    async def appointment(self, tenant_id: UUID, appointment_id: UUID) -> Appointment:
        found = await self._store.get_appointment(tenant_id, appointment_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("appointment not found")
        return found

    async def _locked(self, tenant_id: UUID, appointment_id: UUID) -> Appointment:
        found = await self._store.lock_appointment(tenant_id, appointment_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("appointment not found")
        return found

    async def page(
        self,
        tenant_id: UUID,
        *,
        starts: datetime | None = None,
        ends: datetime | None = None,
        status: Status | None = None,
        resource_id: UUID | None = None,
        branch_id: UUID | None = None,
        record_type: str | None = None,
        record_id: UUID | None = None,
        order_id: UUID | None = None,
        contact_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
        mode: Mode | None = None,
    ) -> tuple[list[Appointment], int]:
        return await self._store.appointments(
            tenant_id,
            starts=_utc(starts) if starts is not None else None,
            ends=_utc(ends) if ends is not None else None,
            statuses=(status,) if status is not None else STATUSES,
            resource_id=resource_id,
            branch_id=branch_id,
            record_type=clean_record_type(record_type) if record_type else None,
            record_id=record_id,
            order_id=order_id,
            contact_id=contact_id,
            limit=min(limit, MAX_PAGE),
            offset=offset,
            mode=mode,
        )

    async def calendar(
        self,
        tenant_id: UUID,
        *,
        first_day: date,
        last_day: date,
        resource_id: UUID | None = None,
        branch_id: UUID | None = None,
    ) -> tuple[str, list[tuple[date, Status, int]]]:
        """How many appointments start on each day, by status, in the branch's time zone
        (else the organization's): a week or a month at a glance."""
        if last_day < first_day:
            raise ValidationError("the range ends before it starts")
        if (last_day - first_day).days >= MAX_CALENDAR_DAYS:
            raise ValidationError(f"look at most {MAX_CALENDAR_DAYS} days at a time")
        if resource_id is not None and branch_id is None:
            branch_id = (await self.resource(tenant_id, resource_id)).branch_id
        time_zone = await self._check_branch(tenant_id, branch_id)
        where = zone(time_zone)
        starts = datetime.combine(first_day, datetime.min.time(), where).astimezone(UTC)
        ends = datetime.combine(
            last_day + timedelta(days=1), datetime.min.time(), where
        ).astimezone(UTC)
        counts = await self._store.day_counts(
            tenant_id,
            starts=starts,
            ends=ends,
            time_zone=time_zone,
            resource_id=resource_id,
            branch_id=branch_id,
        )
        return time_zone, sorted(counts, key=lambda c: (c[0], c[1]))

    async def capacity(
        self, tenant_id: UUID, day: date, *, branch_id: UUID | None = None
    ) -> list[tuple[Resource, Load]]:
        """Each active resource's day: its working minutes (less holidays and time off),
        the minutes held and its appointments."""
        if branch_id is not None:
            await self._check_branch(tenant_id, branch_id)
        resources, _total = await self._store.resources(
            tenant_id, branch_id=branch_id, kind=None, active_only=True, limit=MAX_PAGE, offset=0
        )
        start = datetime.combine(day, datetime.min.time(), UTC) - timedelta(days=1)
        end = start + timedelta(days=3)
        blocks = await self._store.blocks(tenant_id, start, end, active_only=True)
        held = await self._store.held(tenant_id, [r.id for r in resources], start, end)
        out: list[tuple[Resource, Load]] = []
        for resource in resources:
            time_zone = await self._check_branch(tenant_id, resource.branch_id)
            hours = await self._hours(resource, day, day)
            out.append(
                (
                    resource,
                    day_load(
                        resource,
                        hours,
                        held.get(resource.id, []),
                        blocks,
                        day=day,
                        time_zone=time_zone,
                    ),
                )
            )
        return out

    async def candidates(
        self, tenant_id: UUID, appointment_id: UUID
    ) -> tuple[Appointment, list[tuple[Resource, Load]]]:
        """The active resources, other than its own, that could take the appointment at its
        time (the kind its type takes, its branch, working, not blocked, a seat free), each
        with its load that day. Nothing is booked: a person chooses."""
        found = await self.appointment(tenant_id, appointment_id)
        if found.status not in LIVE:
            raise ConflictError("the appointment is no longer to happen")
        kind = await self.appointment_type(tenant_id, found.type_id) if found.type_id else None
        resources, _total = await self._store.resources(
            tenant_id, branch_id=None, kind=None, active_only=True, limit=MAX_PAGE, offset=0
        )
        day = found.starts_at.astimezone(zone(found.time_zone)).date()
        window = hold_range(found.starts_at, found.ends_at, kind.buffer_minutes if kind else 0)
        start = datetime.combine(day, datetime.min.time(), UTC) - timedelta(days=1)
        end = start + timedelta(days=3)
        blocks = await self._store.blocks(tenant_id, start, end, active_only=True)
        held = await self._store.held(tenant_id, [r.id for r in resources], start, end)
        out: list[tuple[Resource, Load]] = []
        for resource in resources:
            if resource.id == found.resource_id:
                continue
            if kind is not None and not kind.takes(resource):
                continue
            if kind is None and resource.kind not in ("person", "vehicle", "team"):
                continue
            if found.branch_id is not None and resource.branch_id not in (None, found.branch_id):
                continue
            hours = await self._hours(resource, day, day)
            if not within_hours(hours, found.starts_at, found.ends_at, found.time_zone):
                continue
            if blocked(blocks, resource, window) is not None:
                continue
            own = held.get(resource.id, [])
            seats = hours.seats(day, resource, kind)
            if not seats or free_seat(own, window, seats) is None:
                continue
            time_zone = await self._check_branch(tenant_id, resource.branch_id)
            load = day_load(resource, hours, own, blocks, day=day, time_zone=time_zone)
            out.append((resource, load))
        return found, out

    async def of_record(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> list[Appointment]:
        """Every appointment of one record, oldest booked first."""
        found, _total = await self._store.appointments(
            tenant_id,
            starts=None,
            ends=None,
            statuses=STATUSES,
            resource_id=None,
            branch_id=None,
            record_type=clean_record_type(record_type),
            record_id=record_id,
            order_id=None,
            contact_id=None,
            limit=2000,
            offset=0,
        )
        return sorted(found, key=lambda a: a.created_at)

    async def kept_for_order(self, tenant_id: UUID, order_id: UUID) -> list[Appointment]:
        """The order's appointments booked and not given up."""
        found, _total = await self._store.appointments(
            tenant_id,
            starts=None,
            ends=None,
            statuses=KEPT,
            resource_id=None,
            branch_id=None,
            record_type=None,
            record_id=None,
            order_id=order_id,
            contact_id=None,
            limit=MAX_PAGE,
            offset=0,
        )
        return found

    async def starts_between(
        self, tenant_id: UUID, record_type: str, starts: datetime, ends: datetime
    ) -> list[datetime]:
        return await self._store.starts_between(
            tenant_id, clean_record_type(record_type), starts, ends
        )

    async def history(self, tenant_id: UUID, appointment_id: UUID) -> list[Move]:
        await self.appointment(tenant_id, appointment_id)
        return await self._store.moves(tenant_id, appointment_id)

    async def _record_move(
        self,
        appointment: Appointment,
        before: Status | None,
        by: Booker,
        reason: str = "",
    ) -> None:
        await self._store.add_move(
            Move(
                id=self._new_id(),
                tenant_id=appointment.tenant_id,
                appointment_id=appointment.id,
                at=self._now(),
                from_status=before,
                to_status=appointment.status,
                origin=by.origin,
                by_user=by.user_id,
                by_module=by.module,
                reason=reason,
            )
        )
        for watcher in self._watchers:
            await watcher.appointment_moved(appointment, before)

    async def _seat(
        self,
        resource: Resource,
        kind: AppointmentType | None,
        starts_at: datetime,
        ends_at: datetime,
        time_zone: str,
    ) -> tuple[int, datetime]:
        """The seat and the end of the hold for a booking on this resource, or why not."""
        if not resource.active:
            raise ValidationError("that resource is switched off")
        if kind is not None and not kind.takes(resource):
            raise ValidationError(f"a {kind.name} does not take a {resource.kind}")
        day = starts_at.astimezone(zone(time_zone)).date()
        hours = await self._hours(resource, day, day)
        if not within_hours(hours, starts_at, ends_at, time_zone):
            raise ValidationError("that time is outside the resource's working hours")
        seats = hours.seats(day, resource, kind)
        if seats == 0:
            raise ValidationError("those hours are kept for other appointment types")
        window = hold_range(starts_at, ends_at, kind.buffer_minutes if kind else 0)
        found = await self._store.blocks(resource.tenant_id, window[0], window[1], active_only=True)
        if (hit := blocked(found, resource, window)) is not None:
            what = "a holiday" if hit.kind == "holiday" else "time off"
            raise ValidationError(f"that time falls on {what}")
        await self._store.lock_resource(resource.tenant_id, resource.id)
        held = await self._store.held(resource.tenant_id, [resource.id], window[0], window[1])
        seat = free_seat(held.get(resource.id, []), window, seats)
        if seat is None:
            raise ConflictError("that time is already taken; choose another")
        return seat, window[1]

    async def book(self, tenant_id: UUID, draft: BookingDraft, by: Booker) -> Appointment:
        """The one booking path. With a resource the appointment is booked (or confirmed)
        and holds its seat; without one it is a request a person books later."""
        kind = await self.appointment_type(tenant_id, draft.type_id) if draft.type_id else None
        if kind is not None and not kind.active:
            raise ValidationError("that appointment type is switched off")
        resource = await self.resource(tenant_id, draft.resource_id) if draft.resource_id else None
        branch_id = draft.branch_id
        if resource is not None:
            if branch_id is not None and resource.branch_id not in (None, branch_id):
                raise ValidationError("that resource works from another branch")
            branch_id = resource.branch_id or branch_id
        time_zone = await self._check_branch(tenant_id, branch_id)
        starts_at = _aware(draft.starts_at, time_zone)
        if kind is not None:
            ends_at = starts_at + timedelta(minutes=kind.minutes)
            mode: Mode = kind.mode
        else:
            if draft.ends_at is None or draft.mode is None:
                raise ValidationError("choose an appointment type")
            ends_at = _aware(draft.ends_at, time_zone)
            mode = draft.mode
        if ends_at <= starts_at or ends_at - starts_at > MAX_LENGTH:
            raise ValidationError("an appointment ends after it starts, within a day")
        now = self._now()
        # A person may record a past appointment. A module that gives its own time of
        # request (Intake) checked the time against its own clock.
        if by.origin != "person" and draft.requested_at is None and starts_at <= now:
            raise ValidationError("that time has passed; choose another")
        address = " ".join(draft.address.split())
        if len(address) > MAX_ADDRESS:
            raise ValidationError(f"an address is at most {MAX_ADDRESS} characters")
        seat: int | None = None
        held_until: datetime | None = None
        if resource is not None:
            seat, held_until = await self._seat(resource, kind, starts_at, ends_at, time_zone)
            status: Status = "confirmed" if draft.status == "confirmed" else "booked"
        else:
            status = "confirmed" if draft.status == "confirmed" else "requested"
        appointment = Appointment(
            id=draft.id or self._new_id(),
            tenant_id=tenant_id,
            record_type=clean_record_type(draft.record_type),
            record_id=draft.record_id,
            mode=mode,
            starts_at=starts_at,
            ends_at=ends_at,
            time_zone=time_zone,
            status=status,
            created_at=draft.requested_at or now,
            updated_at=now,
            order_id=draft.order_id,
            contact_id=draft.contact_id,
            type_id=kind.id if kind else None,
            purpose=clean_purpose(draft.purpose),
            branch_id=branch_id,
            resource_id=resource.id if resource else None,
            seat=seat,
            held_until=held_until,
            address=address,
            reminder=draft.reminder,
            notify=draft.notify,
            booked_origin=by.origin,
            booked_by=by.user_id,
            booked_by_module=by.module,
            decided_at=now if status == "confirmed" else None,
            decided_by=by.user_id if status == "confirmed" else None,
            rescheduled_from=draft.rescheduled_from,
            source=draft.source,
        )
        await self._store.add_appointment(appointment)
        await self._record_move(appointment, None, by)
        if status in KEPT:
            await self._notify(appointment, "confirmation")
            await self._order_event(appointment, status)
        return appointment

    async def _order_event(self, appointment: Appointment, event: str) -> None:
        """Move the appointment's order to the status the client chose for this event."""
        if self._order_events is None or appointment.order_id is None:
            return
        to = (await self.settings(appointment.tenant_id)).order_moves.get(event)
        if to:
            await self._order_events.appointment_event(appointment, event, to)

    async def _notify(self, appointment: Appointment, kind: NoticeKind) -> bool:
        if self._notices is None or not appointment.notify or appointment.contact_id is None:
            return False
        if (
            kind == "confirmation"
            and not (await self.settings(appointment.tenant_id)).send_confirmations
        ):
            return False
        return await self._notices.send(appointment, kind)

    async def assign(
        self, tenant_id: UUID, appointment_id: UUID, resource_id: UUID, by: Booker
    ) -> Appointment:
        """Book a requested appointment with a resource: it then holds its seat."""
        found = await self._locked(tenant_id, appointment_id)
        check_move(found.status, "booked", "")
        resource = await self.resource(tenant_id, resource_id)
        if found.branch_id is not None and resource.branch_id not in (None, found.branch_id):
            raise ValidationError("that resource works from another branch")
        kind = await self.appointment_type(tenant_id, found.type_id) if found.type_id else None
        seat, held_until = await self._seat(
            resource, kind, found.starts_at, found.ends_at, found.time_zone
        )
        booked = replace(
            found,
            status="booked",
            resource_id=resource.id,
            branch_id=found.branch_id or resource.branch_id,
            seat=seat,
            held_until=held_until,
            updated_at=self._now(),
        )
        await self._store.save_appointment(booked)
        await self._record_move(booked, found.status, by)
        await self._notify(booked, "confirmation")
        await self._order_event(booked, "booked")
        return booked

    async def reassign(
        self,
        tenant_id: UUID,
        appointment_id: UUID,
        resource_id: UUID,
        by: Booker,
        reason: str = "",
    ) -> Appointment:
        """Give a booked or confirmed appointment to another resource at the same time: it
        holds a seat there and gives its old one back. A history line says to whom."""
        found = await self._locked(tenant_id, appointment_id)
        if found.status not in ("booked", "confirmed"):
            raise ConflictError("only a booked or confirmed appointment goes to another resource")
        if found.resource_id == resource_id:
            raise ConflictError("the appointment is already with that resource")
        resource = await self.resource(tenant_id, resource_id)
        if found.branch_id is not None and resource.branch_id not in (None, found.branch_id):
            raise ValidationError("that resource works from another branch")
        cleaned = clean_reason(reason, needed=False)
        kind = await self.appointment_type(tenant_id, found.type_id) if found.type_id else None
        seat, held_until = await self._seat(
            resource, kind, found.starts_at, found.ends_at, found.time_zone
        )
        moved = replace(
            found,
            resource_id=resource.id,
            branch_id=found.branch_id or resource.branch_id,
            seat=seat,
            held_until=held_until,
            updated_at=self._now(),
        )
        await self._store.save_appointment(moved)
        said = f"Given to {resource.name}" + (f": {cleaned}" if cleaned else "")
        await self._record_move(moved, found.status, by, said[:500])
        return moved

    async def move(
        self, tenant_id: UUID, appointment_id: UUID, to: Status, by: Booker, reason: str = ""
    ) -> Appointment:
        """Every status move but booking a request (`assign`) and rescheduling
        (`reschedule`). Cancelling gives the resource's time back."""
        if to == "booked":
            raise ValidationError("book a request by choosing its resource")
        if to == "rescheduled":
            raise ValidationError("reschedule by choosing the new time")
        found = await self._locked(tenant_id, appointment_id)
        cleaned = check_move(found.status, to, reason)
        now = self._now()
        moved = replace(
            found,
            status=to,
            updated_at=now,
            decided_at=now if to in ("confirmed", "cancelled") else found.decided_at,
            decided_by=by.user_id if to in ("confirmed", "cancelled") else found.decided_by,
        )
        if to in RELEASES:
            moved = replace(moved, held_until=None, seat=None)
        await self._store.save_appointment(moved)
        await self._record_move(moved, found.status, by, cleaned)
        await self._order_event(moved, to)
        return moved

    async def reschedule(
        self,
        tenant_id: UUID,
        appointment_id: UUID,
        by: Booker,
        *,
        starts_at: datetime,
        reason: str,
        resource_id: UUID | None = None,
    ) -> Appointment:
        """A new appointment at the new time, for the same record, contact and type; the old
        one becomes `rescheduled`, points at the new one and gives its time back first."""
        found = await self._locked(tenant_id, appointment_id)
        cleaned = check_move(found.status, "rescheduled", reason)
        released = replace(found, held_until=None, seat=None, updated_at=self._now())
        await self._store.save_appointment(released)
        length = found.ends_at - found.starts_at
        start = _aware(starts_at, found.time_zone)
        new = await self.book(
            tenant_id,
            BookingDraft(
                record_type=found.record_type,
                record_id=found.record_id,
                starts_at=start,
                type_id=found.type_id,
                ends_at=start + length if found.type_id is None else None,
                mode=found.mode,
                branch_id=found.branch_id,
                resource_id=resource_id or found.resource_id,
                order_id=found.order_id,
                contact_id=found.contact_id,
                address=found.address,
                purpose=found.purpose,
                reminder=found.reminder,
                notify=found.notify,
                rescheduled_from=found.id,
                source=found.source,
            ),
            by,
        )
        old = replace(released, status="rescheduled", rescheduled_to=new.id)
        await self._store.save_appointment(old)
        await self._record_move(old, found.status, by, cleaned)
        return new

    # ---- what a job does ---------------------------------------------------------------

    async def watch(self, tenant_id: UUID) -> int:
        """Send each reminder that is due, and raise a "Needs you" item once for each
        appointment not confirmed close to its time. Returns how many were handled."""
        settings = await self.settings(tenant_id)
        now = self._now()
        handled = await self.roll_yearly(tenant_id)
        if settings.reminder_hours > 0:
            due = await self._store.due_reminders(
                tenant_id, now, now + timedelta(hours=settings.reminder_hours)
            )
            for appointment in due:
                await self._notify(appointment, "reminder")
                await self._store.save_appointment(replace(appointment, reminder_sent_at=now))
                handled += 1
        if settings.confirm_alert_hours > 0 and self._queue is not None:
            waiting = await self._store.unconfirmed(
                tenant_id, now, now + timedelta(hours=settings.confirm_alert_hours)
            )
            for appointment in waiting:
                if appointment.booked_by_module in self._self_alerting:
                    continue
                local = appointment.starts_at.astimezone(zone(appointment.time_zone))
                summary = f"Not confirmed yet: the appointment on {local:%a %d %b at %H:%M}"
                await self._queue.raise_unconfirmed(appointment, summary)
                await self._store.save_appointment(replace(appointment, alerted_at=now))
                handled += 1
        return handled


def _utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValidationError("give the time with its time zone")
    return moment.astimezone(UTC)


def _aware(moment: datetime, time_zone: str) -> datetime:
    """A time without a zone is read in the branch's time zone; every time is kept in
    UTC."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=zone(time_zone))
    return moment.astimezone(UTC)
