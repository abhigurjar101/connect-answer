"""What one person may do in their organization, and changing it (D35).

A person's access comes from their role, and an administrator can set a level on the
person that differs from the role: allow read, allow change, or deny. A deny anywhere wins
(`effective_level`), so an allow is refused where the role itself denies: it would change
nothing. Clearing the level puts the person back on what their role gives.

Two people cannot be changed here. Not yourself, so an administrator cannot raise their own
access or lock themselves out. Not the owner, who always keeps full access, so an
organization always has someone who can fix its permissions.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from connect.modules.tenants.application.setup import Actor
from connect.modules.tenants.application.setup_ports import MemberStore
from connect.modules.tenants.domain.membership import MembershipRole
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError
from connect.platform.security.catalog import FEATURES, FUNCTIONALITIES, Level, effective_level


class PermissionStore(Protocol):
    async def role_levels(self, role: str) -> Mapping[str, Level]: ...

    async def person_levels(self, user_id: UUID) -> Mapping[str, Level]: ...

    async def set_person_level(
        self, user_id: UUID, code: str, level: Level, *, granted_by: UUID
    ) -> None: ...

    async def clear_person_level(self, user_id: UUID, code: str) -> None: ...


@dataclass(frozen=True, slots=True)
class FunctionalityAccess:
    code: str
    name: str
    from_role: Level
    # None when nothing is set on the person.
    on_person: Level | None
    effective: Level


@dataclass(frozen=True, slots=True)
class FeatureAccess:
    code: str
    name: str
    functionalities: tuple[FunctionalityAccess, ...]


@dataclass(frozen=True, slots=True)
class PersonAccess:
    user_id: UUID
    role: MembershipRole
    # Why the person's permissions cannot be changed here, or "" when they can.
    locked: str
    features: tuple[FeatureAccess, ...]


YOURSELF = "You cannot change your own permissions. Ask another administrator."
OWNER = "The owner always has full access."
ROLE_DENIES = "Their role denies this, and a deny always wins. Change their role to give them this."


class PersonPermissions:
    def __init__(
        self, *, members: MemberStore, permissions: PermissionStore, audit: AuditLog
    ) -> None:
        self._members = members
        self._permissions = permissions
        self._audit = audit

    async def view(self, actor: Actor, tenant_id: UUID, user_id: UUID) -> PersonAccess:
        actor.require_administrator()
        role = await self._role(tenant_id, user_id)
        from_role = await self._permissions.role_levels(role)
        on_person = await self._permissions.person_levels(user_id)
        features = tuple(
            FeatureAccess(
                code=feature.code,
                name=feature.name,
                functionalities=tuple(
                    _access(item.code, item.name, from_role, on_person)
                    for item in feature.functionalities
                ),
            )
            for feature in FEATURES
        )
        return PersonAccess(
            user_id=user_id,
            role=role,
            locked=_locked(actor, user_id, role),
            features=features,
        )

    async def set(
        self, actor: Actor, tenant_id: UUID, user_id: UUID, code: str, level: Level | None
    ) -> PersonAccess:
        """Set a level on the person, or clear it (None) to follow their role again."""
        actor.require_administrator()
        if code not in FUNCTIONALITIES:
            raise ValidationError("this permission does not exist")
        role = await self._role(tenant_id, user_id)
        reason = _locked(actor, user_id, role)
        if reason:
            raise PermissionDeniedError(reason)
        if level is not None and level is not Level.DENY:
            from_role = await self._permissions.role_levels(role)
            if from_role.get(code) is Level.DENY:
                raise ValidationError(ROLE_DENIES)
        before = (await self._permissions.person_levels(user_id)).get(code)
        if level is None:
            await self._permissions.clear_person_level(user_id, code)
        else:
            await self._permissions.set_person_level(user_id, code, level, granted_by=actor.user_id)
        await self._audit.record(
            AuditRecord(
                actor_kind="staff" if actor.is_staff else "user",
                actor_id=actor.user_id,
                action="permissions.set" if level is not None else "permissions.clear",
                target_type="person",
                target_id=str(user_id),
                detail={
                    "functionality": code,
                    "before": "role" if before is None else before.name.lower(),
                    "after": "role" if level is None else level.name.lower(),
                },
            )
        )
        return await self.view(actor, tenant_id, user_id)

    async def _role(self, tenant_id: UUID, user_id: UUID) -> MembershipRole:
        member = await self._members.get(tenant_id, user_id)
        if member is None:
            raise NotFoundError("member not found")
        return member.role


def _access(
    code: str, name: str, from_role: Mapping[str, Level], on_person: Mapping[str, Level]
) -> FunctionalityAccess:
    # The same grants the route check counts (`access_snapshot`; the store drops grants on a
    # retired functionality or a feature switched off): a role grant only when it has a row.
    role_level = from_role.get(code)
    person_level = on_person.get(code)
    grants = [int(found) for found in (role_level, person_level) if found is not None]
    return FunctionalityAccess(
        code=code,
        name=name,
        from_role=Level.DENY if role_level is None else role_level,
        on_person=person_level,
        effective=effective_level(grants),
    )


def _locked(actor: Actor, user_id: UUID, role: MembershipRole) -> str:
    if role == "owner":
        return OWNER
    if not actor.is_staff and actor.user_id == user_id:
        return YOURSELF
    return ""
