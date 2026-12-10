"""The organization's roles: the three built in, and the ones it makes by copying a role
and changing its permissions (Azure DevOps style: one role, every permission, its level).

Only owners and administrators look at or change roles. The built-in roles are shown read
only: copy one to change it. A custom role is never an administrator, so it never manages
people or roles. Every change goes into the organization's audit log.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol

from connect.modules.tenants.application.setup import Actor
from connect.modules.tenants.domain.custom_roles import (
    FIXED_FOR_CUSTOM,
    MAX_CUSTOM_ROLES,
    SYSTEM_ROLE_DESCRIPTIONS,
    RoleRecord,
    clean_role_description,
    clean_role_name,
    new_custom_role_code,
    role_name,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from connect.platform.security.catalog import FEATURES, FUNCTIONALITIES, Level


class RoleStore(Protocol):
    async def list(self) -> builtins.list[RoleRecord]: ...

    async def get(self, code: str) -> RoleRecord | None: ...

    async def add(self, record: RoleRecord) -> None:
        """Raises `ConflictError` when another role has the name."""
        ...

    async def save(self, record: RoleRecord) -> None:
        """Raises `ConflictError` when another role has the name."""
        ...

    async def delete(self, code: str) -> None: ...

    async def levels(self, code: str) -> Mapping[str, Level]:
        """The role's level for each active functionality it names."""
        ...

    async def set_level(self, code: str, functionality: str, level: Level) -> None: ...

    async def holders(self) -> dict[str, int]:
        """How many people hold each role."""
        ...

    async def invited(self) -> dict[str, int]:
        """How many open invitations name each role."""
        ...


class RoleNames(Protocol):
    """Role codes and the names people read, for the Users page and invitations."""

    async def names(self) -> dict[str, str]: ...


@dataclass(frozen=True, slots=True)
class RoleSummary:
    record: RoleRecord
    name: str
    description: str
    holders: int


@dataclass(frozen=True, slots=True)
class RoleLevel:
    code: str
    name: str
    level: Level
    # Why this level cannot be changed here, or "" when it can.
    fixed: str


@dataclass(frozen=True, slots=True)
class RoleFeature:
    code: str
    name: str
    functionalities: tuple[RoleLevel, ...]


@dataclass(frozen=True, slots=True)
class RoleAccess:
    summary: RoleSummary
    # Why the whole role cannot be changed here, or "" when it can.
    locked: str
    features: tuple[RoleFeature, ...]


BUILT_IN = "Built-in roles cannot be changed. Copy this role to make one you can change."
OWNER_FULL = "The owner always has full access."


def _description(record: RoleRecord) -> str:
    if record.is_system:
        return SYSTEM_ROLE_DESCRIPTIONS.get(record.code, record.description)
    return record.description


class Roles:
    def __init__(
        self,
        *,
        roles: RoleStore,
        audit: AuditLog,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._roles = roles
        self._audit = audit
        self._clock = clock or utcnow

    async def _record(self, actor: Actor, action: str, code: str, **detail: str) -> None:
        await self._audit.record(
            AuditRecord(
                actor_kind="staff" if actor.is_staff else "user",
                actor_id=actor.user_id,
                action=action,
                target_type="role",
                target_id=code,
                detail=detail,
            )
        )

    async def list(self, actor: Actor) -> builtins.list[RoleSummary]:
        """The built-in roles first, then the organization's own by name."""
        actor.require_administrator()
        holders = await self._roles.holders()
        records = await self._roles.list()
        order = {"owner": 0, "admin": 1, "member": 2}
        records.sort(key=lambda item: (order.get(item.code, 3), role_name(item).lower()))
        return [self._summary(item, holders) for item in records]

    def _summary(self, record: RoleRecord, holders: Mapping[str, int]) -> RoleSummary:
        return RoleSummary(
            record=record,
            name=role_name(record),
            description=_description(record),
            holders=holders.get(record.code, 0),
        )

    async def _existing(self, code: str) -> RoleRecord:
        found = await self._roles.get(code)
        if found is None:
            raise NotFoundError("that role is not in your organization")
        return found

    async def _custom(self, code: str) -> RoleRecord:
        found = await self._existing(code)
        if found.is_system:
            raise ConflictError(BUILT_IN)
        return found

    async def view(self, actor: Actor, code: str) -> RoleAccess:
        """Every permission in the catalog and the role's level for it. A permission the
        role names nothing for is a deny."""
        actor.require_administrator()
        record = await self._existing(code)
        levels = await self._roles.levels(code)
        if record.code == "owner":
            locked = OWNER_FULL
        elif record.is_system:
            locked = BUILT_IN
        else:
            locked = ""
        features = tuple(
            RoleFeature(
                code=feature.code,
                name=feature.name,
                functionalities=tuple(
                    RoleLevel(
                        code=item.code,
                        name=item.name,
                        level=levels.get(item.code, Level.DENY),
                        fixed=("" if record.is_system else FIXED_FOR_CUSTOM.get(item.code, "")),
                    )
                    for item in feature.functionalities
                ),
            )
            for feature in FEATURES
        )
        return RoleAccess(
            summary=self._summary(record, await self._roles.holders()),
            locked=locked,
            features=features,
        )

    async def copy(
        self, actor: Actor, *, from_role: str, name: str, description: str = ""
    ) -> RoleAccess:
        """A new role with the same levels as `from_role`, under a new name. What a custom
        role never holds is set to deny."""
        actor.require_administrator()
        source = await self._existing(from_role)
        cleaned = clean_role_name(name)
        about = clean_role_description(description)
        custom = [item for item in await self._roles.list() if not item.is_system]
        if len(custom) >= MAX_CUSTOM_ROLES:
            raise ConflictError(f"an organization has at most {MAX_CUSTOM_ROLES} of its own roles")
        now = self._clock()
        record = RoleRecord(
            code=new_custom_role_code(),
            name=cleaned,
            description=about,
            is_system=False,
            based_on=source.code,
            updated_at=now,
        )
        await self._roles.add(record)
        levels = dict(await self._roles.levels(source.code))
        for code in FUNCTIONALITIES:
            level = Level.DENY if code in FIXED_FOR_CUSTOM else levels.get(code, Level.DENY)
            await self._roles.set_level(record.code, code, level)
        await self._record(actor, "role.create", record.code, copied_from=source.code)
        return await self.view(actor, record.code)

    async def change(self, actor: Actor, code: str, *, name: str, description: str) -> RoleAccess:
        actor.require_administrator()
        record = await self._custom(code)
        changed = replace(
            record,
            name=clean_role_name(name),
            description=clean_role_description(description),
            updated_at=self._clock(),
        )
        if (changed.name, changed.description) != (record.name, record.description):
            await self._roles.save(changed)
            await self._record(actor, "role.change", code)
        return await self.view(actor, code)

    async def set_level(
        self, actor: Actor, code: str, functionality: str, level: Level
    ) -> RoleAccess:
        actor.require_administrator()
        record = await self._custom(code)
        if functionality not in FUNCTIONALITIES:
            raise ValidationError("this permission does not exist")
        reason = FIXED_FOR_CUSTOM.get(functionality)
        if reason and level is not Level.DENY:
            raise ValidationError(reason)
        before = (await self._roles.levels(code)).get(functionality, Level.DENY)
        if before is not level:
            await self._roles.set_level(code, functionality, level)
            await self._roles.save(replace(record, updated_at=self._clock()))
            await self._record(
                actor,
                "role.permission_set",
                code,
                functionality=functionality,
                before=before.name.lower(),
                after=level.name.lower(),
            )
        return await self.view(actor, code)

    async def delete(self, actor: Actor, code: str) -> None:
        """Only while nobody holds the role and no open invitation names it."""
        actor.require_administrator()
        await self._custom(code)
        held = (await self._roles.holders()).get(code, 0)
        if held:
            raise ConflictError(
                f"{held} {'person holds' if held == 1 else 'people hold'} this role."
                " Give them another role first"
            )
        if (await self._roles.invited()).get(code, 0):
            raise ConflictError("an open invitation names this role. Revoke it first")
        await self._roles.delete(code)
        await self._record(actor, "role.delete", code)
