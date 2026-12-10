"""Edit locks: one person edits a record (an order, a contact) at a time.

A person who opens a record to change it asks for its lock. While they hold it, the
screen sends a heartbeat every 30 seconds; a lock not heard from for `LOCK_SECONDS` is
free again, so a closed tab or a lost connection never keeps a record locked. Anyone else
sees who is editing and the record opens read-only; a person's change through the API is
refused while someone else holds the lock. A person with `records.take_over` may take
the lock over (the screen of the person who held it turns read-only at their next
heartbeat). Releasing gives it back at once.

The lock is a convenience against two people overwriting each other, not a security
boundary: permissions still decide who may change what.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal, Protocol, get_args
from uuid import UUID

from connect.platform.common.errors import ConflictError, ValidationError
from connect.platform.common.time import utcnow

RecordType = Literal["order", "contact"]
RECORD_TYPES: tuple[RecordType, ...] = get_args(RecordType)
LOCK_SECONDS = 120
HEARTBEAT_SECONDS = 30


@dataclass(frozen=True, slots=True)
class EditLock:
    tenant_id: UUID
    record_type: RecordType
    record_id: UUID
    held_by: UUID
    acquired_at: datetime
    heartbeat_at: datetime
    expires_at: datetime
    taken_from: UUID | None = None

    def live(self, now: datetime) -> bool:
        return self.expires_at > now


@dataclass(frozen=True, slots=True)
class LockState:
    """What a screen shows: who holds the record, and whether it is the person asking."""

    record_type: RecordType
    record_id: UUID
    lock: EditLock | None
    mine: bool

    @property
    def held(self) -> bool:
        return self.lock is not None


class LockStore(Protocol):
    async def get(
        self, tenant_id: UUID, record_type: str, record_id: UUID, *, for_update: bool = False
    ) -> EditLock | None: ...

    async def claim(self, lock: EditLock, now: datetime) -> bool:
        """Write the lock unless someone else holds a live one; False when they do."""
        ...

    async def put(self, lock: EditLock) -> None: ...

    async def remove(self, tenant_id: UUID, record_type: str, record_id: UUID) -> None: ...


def record_type_of(value: str) -> RecordType:
    for kind in RECORD_TYPES:
        if kind == value:
            return kind
    raise ValidationError("only orders and contacts are locked for editing")


class EditLocks:
    def __init__(
        self,
        store: LockStore,
        *,
        seconds: int = LOCK_SECONDS,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._ttl = timedelta(seconds=seconds)
        self._now = now

    async def state(
        self, tenant_id: UUID, record_type: str, record_id: UUID, user_id: UUID
    ) -> LockState:
        kind = record_type_of(record_type)
        found = await self._store.get(tenant_id, kind, record_id)
        if found is None or not found.live(self._now()):
            return LockState(kind, record_id, None, False)
        return LockState(kind, record_id, found, found.held_by == user_id)

    async def held_by_other(
        self, tenant_id: UUID, record_type: str, record_id: UUID, user_id: UUID
    ) -> UUID | None:
        state = await self.state(tenant_id, record_type, record_id, user_id)
        if state.lock is not None and not state.mine:
            return state.lock.held_by
        return None

    async def try_lock(
        self, tenant_id: UUID, record_type: str, record_id: UUID, user_id: UUID
    ) -> LockState:
        """Take the lock when it is free (or ours, which renews it). When someone else
        holds it, nothing changes: the answer names them."""
        kind = record_type_of(record_type)
        now = self._now()
        found = await self._store.get(tenant_id, kind, record_id, for_update=True)
        if found is not None and found.live(now) and found.held_by != user_id:
            return LockState(kind, record_id, found, False)
        if found is not None and found.live(now):
            lock = replace(found, heartbeat_at=now, expires_at=now + self._ttl)
        else:
            lock = EditLock(tenant_id, kind, record_id, user_id, now, now, now + self._ttl)
        if not await self._store.claim(lock, now):
            return await self.state(tenant_id, kind, record_id, user_id)
        return LockState(kind, record_id, lock, True)

    async def heartbeat(
        self, tenant_id: UUID, record_type: str, record_id: UUID, user_id: UUID
    ) -> LockState:
        """Keep our lock. A lock that lapsed is taken again when still free; one taken over
        by someone else answers who holds it now."""
        return await self.try_lock(tenant_id, record_type, record_id, user_id)

    async def release(
        self, tenant_id: UUID, record_type: str, record_id: UUID, user_id: UUID
    ) -> LockState:
        """Give our lock back. Someone else's is left as it is."""
        kind = record_type_of(record_type)
        found = await self._store.get(tenant_id, kind, record_id, for_update=True)
        if found is not None and found.held_by == user_id:
            await self._store.remove(tenant_id, kind, record_id)
            return LockState(kind, record_id, None, False)
        if found is not None and found.live(self._now()):
            return LockState(kind, record_id, found, False)
        return LockState(kind, record_id, None, False)

    async def take_over(
        self, tenant_id: UUID, record_type: str, record_id: UUID, user_id: UUID
    ) -> LockState:
        """Take the lock from whoever holds it. The route checks `records.take_over`."""
        kind = record_type_of(record_type)
        now = self._now()
        found = await self._store.get(tenant_id, kind, record_id, for_update=True)
        if found is not None and found.live(now) and found.held_by == user_id:
            raise ConflictError("you already hold this record")
        taken_from = found.held_by if found is not None and found.live(now) else None
        lock = EditLock(
            tenant_id, kind, record_id, user_id, now, now, now + self._ttl, taken_from=taken_from
        )
        await self._store.put(lock)
        return LockState(kind, record_id, lock, True)
