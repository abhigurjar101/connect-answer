"""A person's own preferences (`GET/PUT /me/preferences`) and the organization's defaults.

A person changes only their own choices. The organization's default is changed by an owner
or administrator, and applies to everyone who never chose.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from connect.modules.identity.domain.preferences import KNOWN, Preference, check
from connect.platform.common.errors import PermissionDeniedError

MANAGERS = frozenset({"owner", "admin"})


class PreferenceStore(Protocol):
    async def person(self, user_id: UUID) -> dict[str, str]: ...

    async def organization(self) -> dict[str, str]: ...

    async def set_person(
        self, user_id: UUID, key: str, value: str | None, *, now: datetime
    ) -> None:
        """`None` removes the person's choice, so the organization's default applies again."""
        ...

    async def set_organization(
        self, key: str, value: str | None, *, by: UUID, now: datetime
    ) -> None: ...


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(slots=True)
class Preferences:
    store: PreferenceStore
    clock: Callable[[], datetime] = field(default=_now)

    async def read(self, user_id: UUID) -> list[Preference]:
        mine = await self.store.person(user_id)
        defaults = await self.store.organization()
        return [
            Preference(key=key, chosen=mine.get(key), organization_default=defaults.get(key))
            for key in KNOWN
        ]

    async def choose(self, user_id: UUID, choices: dict[str, str | None]) -> list[Preference]:
        for key, value in choices.items():
            await self.store.set_person(
                user_id, key, None if value is None else check(key, value), now=self.clock()
            )
        return await self.read(user_id)

    async def set_defaults(
        self, user_id: UUID, role: str | None, defaults: dict[str, str | None]
    ) -> list[Preference]:
        if role not in MANAGERS:
            raise PermissionDeniedError("only an owner or administrator sets the defaults")
        for key, value in defaults.items():
            await self.store.set_organization(
                key, None if value is None else check(key, value), by=user_id, now=self.clock()
            )
        return await self.read(user_id)
