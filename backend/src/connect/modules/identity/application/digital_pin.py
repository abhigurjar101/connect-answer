"""A person's digital PIN, and the check other features ask for before a signature.

- Setting a first PIN needs only the signed-in session; changing it needs the current PIN.
- A wrong PIN counts; after the organization's number in a row the PIN locks. A right PIN
  resets the count. Only an administrator unlocks, by clearing the PIN; the person then
  sets a new one. Nobody else ever sees or chooses it.
- When the organization has the PIN switched off, the check passes without one.

The audit log gets `pin.set`, `pin.changed`, `pin.confirmed`, `pin.wrong`, `pin.locked` and
`pin.cleared`, with the purpose for confirmations. Never the PIN.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from connect.modules.identity.application.ports import PasswordHasher
from connect.modules.identity.application.sign_in_codes import OptionsReader
from connect.modules.identity.domain.digital_pin import DigitalPin, check_pin
from connect.platform.audit import ActorKind, AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, ValidationError
from connect.platform.common.time import utcnow


class DigitalPinStore(Protocol):
    async def get(self, user_id: UUID) -> DigitalPin | None: ...

    async def put(self, user_id: UUID, pin_hash: str, *, now: datetime) -> None:
        """Set or replace; clears the count and any lock."""
        ...

    async def failed(self, user_id: UUID, *, lock_at: int, now: datetime) -> int:
        """One more wrong try; locks at `lock_at`. Returns the count."""
        ...

    async def used(self, user_id: UUID, *, now: datetime) -> None: ...

    async def clear(self, user_id: UUID) -> bool: ...


@dataclass(frozen=True, slots=True)
class PinStatus:
    required: bool
    is_set: bool
    locked: bool
    set_at: datetime | None


PinOutcome = Literal["off", "confirmed", "not_set", "missing", "wrong", "locked"]


@dataclass(frozen=True, slots=True)
class PinCheck:
    outcome: PinOutcome
    tries_left: int = 0


class DigitalPins:
    def __init__(
        self,
        *,
        store: DigitalPinStore,
        hasher: PasswordHasher,
        options: OptionsReader,
        audit: AuditLog,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._hasher = hasher
        self._options = options
        self._audit = audit
        self._clock = clock or utcnow

    async def status(self, user_id: UUID) -> PinStatus:
        options = await self._options.options()
        found = await self._store.get(user_id)
        return PinStatus(
            required=options.digital_pin,
            is_set=found is not None,
            locked=bool(found and found.locked),
            set_at=found.set_at if found else None,
        )

    async def set(self, user_id: UUID, *, pin: str, current: str = "") -> None:
        wanted = check_pin(pin.strip())
        found = await self._store.get(user_id)
        if found is not None:
            if found.locked:
                raise ConflictError("your PIN is locked. Ask an administrator to clear it")
            if not current or not await asyncio.to_thread(
                self._hasher.verify, found.pin_hash, current.strip()
            ):
                await self._wrong(user_id, purpose="change")
                raise ValidationError("your current PIN is not right")
        pin_hash = await asyncio.to_thread(self._hasher.hash, wanted)
        await self._store.put(user_id, pin_hash, now=self._clock())
        await self._record(user_id, user_id, "pin.changed" if found else "pin.set")

    async def confirm(self, user_id: UUID, pin: str | None, *, purpose: str) -> PinCheck:
        """The check before a signature or another sensitive action."""
        options = await self._options.options()
        if not options.digital_pin:
            return PinCheck("off")
        found = await self._store.get(user_id)
        if found is None:
            return PinCheck("not_set")
        if found.locked:
            return PinCheck("locked")
        if not pin:
            return PinCheck("missing")
        if not await asyncio.to_thread(self._hasher.verify, found.pin_hash, pin.strip()):
            count = await self._wrong(user_id, purpose=purpose)
            left = max(options.pin_lockout - count, 0)
            return PinCheck("locked" if left == 0 else "wrong", tries_left=left)
        await self._store.used(user_id, now=self._clock())
        await self._record(user_id, user_id, "pin.confirmed", purpose=purpose)
        return PinCheck("confirmed")

    async def clear(self, *, by: UUID, by_kind: ActorKind, user_id: UUID) -> None:
        """An administrator clears a forgotten or locked PIN; the person sets a new one."""
        if not await self._store.clear(user_id):
            raise ConflictError("this person has no PIN to clear")
        await self._record(by, user_id, "pin.cleared", actor_kind=by_kind)

    async def _wrong(self, user_id: UUID, *, purpose: str) -> int:
        options = await self._options.options()
        count = await self._store.failed(user_id, lock_at=options.pin_lockout, now=self._clock())
        await self._record(user_id, user_id, "pin.wrong", purpose=purpose)
        if count >= options.pin_lockout:
            await self._record(user_id, user_id, "pin.locked")
        return count

    async def _record(
        self,
        actor: UUID,
        user_id: UUID,
        action: str,
        *,
        purpose: str = "",
        actor_kind: ActorKind = "user",
    ) -> None:
        await self._audit.record(
            AuditRecord(
                actor_kind=actor_kind,
                actor_id=actor,
                action=action,
                target_type="person",
                target_id=str(user_id),
                detail={"purpose": purpose[:60]} if purpose else {},
            )
        )
