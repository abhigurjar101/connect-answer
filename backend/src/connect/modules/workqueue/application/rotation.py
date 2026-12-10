"""Automatic assignment by shift: the use cases (3 December 2026).

A queue belongs to the module whose records it holds (Intake's incoming faxes are
`intake_fax`). That module is reached through its `RotationTarget`, which the host wires;
the work queue keeps the shifts, whether the rotation runs, its round robin and the log.
Starting and stopping and the shifts are for those holding `workqueue.rotation.change`;
the route checks it before the call. A person can still give an item to someone else by
hand: the rotation only chooses the first assignee, and taking items back on stop takes
back only those still with the person the rotation gave them to.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, time
from typing import Protocol
from uuid import UUID, uuid4

from connect.modules.workqueue.application.ports import Members
from connect.modules.workqueue.domain.rotation import (
    LogEntry,
    Rotation,
    RotationAction,
    Shift,
    clean_days,
    clean_hours,
    clean_queue,
    clean_time_zone,
    days_text,
    next_person,
    on_shift,
)
from connect.platform.common.errors import ConflictError, ValidationError
from connect.platform.common.time import utcnow

LOG_PAGE = 200


class RotationStore(Protocol):
    async def shifts(self, tenant_id: UUID, queue: str) -> builtins.list[Shift]: ...

    async def save_shift(self, shift: Shift) -> Shift:
        """One shift per person and queue: a second save changes the first. Returns the
        shift as kept."""
        ...

    async def rotation(self, tenant_id: UUID, queue: str, *, lock: bool = False) -> Rotation | None:
        """With `lock`, held until the transaction ends, so two items arriving at once
        are given in turn."""
        ...

    async def save_rotation(self, rotation: Rotation) -> None: ...

    async def add_log(self, entry: LogEntry) -> None: ...

    async def log(self, tenant_id: UUID, queue: str, *, limit: int) -> builtins.list[LogEntry]:
        """Newest first."""
        ...

    async def given_since(
        self, tenant_id: UUID, queue: str, since: datetime
    ) -> builtins.list[LogEntry]:
        """The `assigned` entries since this time, oldest first."""
        ...


class RotationTarget(Protocol):
    """The module that owns a queue's records, as the rotation needs it."""

    label: str
    """The queue in words, such as "Incoming faxes"."""

    async def waiting(self, tenant_id: UUID) -> builtins.list[UUID]:
        """The open records nobody has, oldest first."""
        ...

    async def give(self, tenant_id: UUID, record_id: UUID, to: UUID) -> bool:
        """Give an open record nobody has to this person. False when it is no longer
        open or someone has it."""
        ...

    async def take_back(self, tenant_id: UUID, record_id: UUID, from_user: UUID) -> bool:
        """Leave an open record unassigned, when this person still has it. False
        otherwise (done, or given to someone else by hand)."""
        ...

    async def may_take(self, tenant_id: UUID, user_id: UUID) -> bool:
        """The person may work this queue's records."""
        ...


@dataclass(frozen=True, slots=True)
class Started:
    rotation: Rotation
    given: int
    """Waiting records given out when it started."""


@dataclass(frozen=True, slots=True)
class Stopped:
    rotation: Rotation
    taken_back: int


class RotationService:
    def __init__(
        self,
        store: RotationStore,
        members: Members,
        targets: Mapping[str, RotationTarget],
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._members = members
        self._targets = dict(targets)
        self._now = now
        self._new_id = new_id

    def queues(self) -> list[tuple[str, str]]:
        """The queues that take automatic assignment, with their names."""
        return [(key, target.label) for key, target in sorted(self._targets.items())]

    def _queue(self, queue: str) -> tuple[str, RotationTarget]:
        key = clean_queue(queue, self._targets)
        return key, self._targets[key]

    async def status(self, tenant_id: UUID, queue: str) -> Rotation:
        key, _target = self._queue(queue)
        return await self._store.rotation(tenant_id, key) or Rotation(tenant_id, key)

    async def shifts(self, tenant_id: UUID, queue: str) -> list[Shift]:
        key, _target = self._queue(queue)
        return await self._store.shifts(tenant_id, key)

    async def save_shift(
        self,
        tenant_id: UUID,
        by: UUID,
        queue: str,
        *,
        user_id: UUID,
        days: Sequence[int],
        starts: time,
        ends: time,
        active: bool = True,
    ) -> Shift:
        key, target = self._queue(queue)
        if await self._members.role(tenant_id, user_id) is None:
            raise ValidationError("that person is not one of your organization's people")
        if not await target.may_take(tenant_id, user_id):
            raise ValidationError(f"that person cannot work {target.label.lower()}")
        cleaned_days = clean_days(days)
        start, end = clean_hours(starts, ends)
        now = self._now()
        shift = await self._store.save_shift(
            Shift(
                id=self._new_id(),
                tenant_id=tenant_id,
                queue=key,
                user_id=user_id,
                days=cleaned_days,
                starts=start,
                ends=end,
                active=active,
                updated_at=now,
                updated_by=by,
            )
        )
        state = "" if active else " (off)"
        await self._log(
            tenant_id,
            key,
            "shift_saved",
            by=by,
            user_id=user_id,
            detail=(
                f"{days_text(cleaned_days)} {start.strftime('%H:%M')}-{end.strftime('%H:%M')}"
                f"{state}"
            ),
        )
        return shift

    async def start(
        self,
        tenant_id: UUID,
        by: UUID,
        queue: str,
        *,
        time_zone: str,
        give_waiting: bool,
    ) -> Started:
        """Start giving the queue's new work to the people on shift. With `give_waiting`,
        the open records nobody has are given out now, in turn."""
        key, target = self._queue(queue)
        zone = clean_time_zone(time_zone)
        found = await self._store.rotation(tenant_id, key, lock=True)
        if found is not None and found.running:
            raise ConflictError("automatic assignment is already running for this queue")
        now = self._now()
        rotation = replace(
            found or Rotation(tenant_id, key),
            running=True,
            time_zone=zone,
            started_at=now,
            started_by=by,
            updated_at=now,
        )
        shifts = await self._store.shifts(tenant_id, key)
        if not any(shift.active for shift in shifts):
            raise ValidationError("set at least one person's shift before starting")
        await self._store.save_rotation(rotation)
        await self._log(tenant_id, key, "started", by=by, detail=f"Time zone {zone}")
        given = 0
        if give_waiting:
            for record_id in await target.waiting(tenant_id):
                person = await self._pick(tenant_id, key, shifts)
                if person is None:
                    break
                if await target.give(tenant_id, record_id, person):
                    await self._log(
                        tenant_id, key, "assigned", by=by, user_id=person, record_id=record_id
                    )
                    given += 1
        return Started(await self.status(tenant_id, key), given)

    async def stop(self, tenant_id: UUID, by: UUID, queue: str, *, take_back: bool) -> Stopped:
        """Stop giving out new work. With `take_back`, the open records the rotation gave
        since it started, that are still with the person it gave them to, are left
        unassigned; anything a person reassigned by hand stays as it is."""
        key, target = self._queue(queue)
        found = await self._store.rotation(tenant_id, key, lock=True)
        if found is None or not found.running:
            raise ConflictError("automatic assignment is not running for this queue")
        taken = 0
        if take_back and found.started_at is not None:
            latest: dict[UUID, UUID] = {}
            for entry in await self._store.given_since(tenant_id, key, found.started_at):
                if entry.record_id is not None and entry.user_id is not None:
                    latest[entry.record_id] = entry.user_id
            for record_id, person in latest.items():
                if await target.take_back(tenant_id, record_id, person):
                    await self._log(
                        tenant_id, key, "released", by=by, user_id=person, record_id=record_id
                    )
                    taken += 1
        now = self._now()
        await self._store.save_rotation(
            replace(found, running=False, stopped_at=now, stopped_by=by, updated_at=now)
        )
        detail = f"{taken} taken back" if take_back else "Assignments kept"
        await self._log(tenant_id, key, "stopped", by=by, detail=detail)
        return Stopped(await self.status(tenant_id, key), taken)

    async def give_new(self, tenant_id: UUID, queue: str, record_id: UUID) -> UUID | None:
        """Who a new record of the queue goes to, while the rotation runs: the next person
        on shift. None when it is stopped or nobody is on shift; the record then waits for
        someone to take it. The owning module sets the assignee itself."""
        key = clean_queue(queue, self._targets)
        found = await self._store.rotation(tenant_id, key, lock=True)
        if found is None or not found.running:
            return None
        person = await self._pick(tenant_id, key, await self._store.shifts(tenant_id, key))
        if person is not None:
            await self._log(tenant_id, key, "assigned", user_id=person, record_id=record_id)
        return person

    async def _pick(self, tenant_id: UUID, queue: str, shifts: Sequence[Shift]) -> UUID | None:
        rotation = await self._store.rotation(tenant_id, queue)
        if rotation is None:
            return None
        person = next_person(
            on_shift(shifts, self._now(), rotation.time_zone), rotation.last_user_id
        )
        if person is not None:
            await self._store.save_rotation(
                replace(rotation, last_user_id=person, updated_at=self._now())
            )
        return person

    async def log(self, tenant_id: UUID, queue: str, *, limit: int = 100) -> list[LogEntry]:
        key, _target = self._queue(queue)
        return await self._store.log(tenant_id, key, limit=max(1, min(limit, LOG_PAGE)))

    async def _log(
        self,
        tenant_id: UUID,
        queue: str,
        action: RotationAction,
        *,
        by: UUID | None = None,
        user_id: UUID | None = None,
        record_id: UUID | None = None,
        detail: str = "",
    ) -> None:
        await self._store.add_log(
            LogEntry(
                id=self._new_id(),
                tenant_id=tenant_id,
                queue=queue,
                action=action,
                at=self._now(),
                by=by,
                user_id=user_id,
                record_id=record_id,
                detail=detail[:300],
            )
        )
