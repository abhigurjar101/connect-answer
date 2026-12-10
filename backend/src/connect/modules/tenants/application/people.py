"""Who belongs to a tenant: members, their roles, and invitations."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.tenants.application.custom_roles import RoleNames
from connect.modules.tenants.application.setup import Actor
from connect.modules.tenants.application.setup_ports import InvitationStore, MemberStore
from connect.modules.tenants.domain.custom_roles import SYSTEM_ROLE_NAMES
from connect.modules.tenants.domain.invitation import (
    MAX_OPEN_INVITATIONS,
    InvitableRole,
    Invitation,
    check_role_change,
    clean_invitation_email,
    is_administrator,
    parse_invitable_role,
)
from connect.modules.tenants.domain.membership import MembershipRole, is_custom_role
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.contracts import INVITATION_REQUESTED
from connect.platform.messaging.ports import OutboxWriter
from connect.platform.tenancy.directory import PeopleDirectory

MAX_BULK_INVITES = 200

BulkOutcome = Literal["invited", "skipped", "failed"]


@dataclass(frozen=True, slots=True)
class BulkInviteResult:
    email: str
    role: str
    outcome: BulkOutcome
    message: str


@dataclass(frozen=True, slots=True)
class MemberView:
    user_id: UUID
    role: MembershipRole
    email: str
    full_name: str
    joined_at: datetime
    role_label: str = ""


class People:
    def __init__(
        self,
        *,
        members: MemberStore,
        invitations: InvitationStore,
        directory: PeopleDirectory,
        outbox: OutboxWriter,
        audit: AuditLog,
        roles: RoleNames | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._members = members
        self._invitations = invitations
        self._directory = directory
        self._outbox = outbox
        self._audit = audit
        # The organization's own roles; without it only the system roles are offered.
        self._roles = roles
        self._clock = clock or utcnow

    async def role_names(self) -> dict[str, str]:
        """Each role's code and the name people read."""
        names = dict(SYSTEM_ROLE_NAMES)
        if self._roles is not None:
            names.update(await self._roles.names())
        return names

    async def _assignable(self, role: str) -> InvitableRole:
        """A role someone may be invited with or given: never the owner, and a custom role
        only while it exists."""
        wanted = parse_invitable_role(role)
        if is_custom_role(wanted) and wanted not in await self.role_names():
            raise ValidationError("that role is not in your organization")
        return wanted

    async def _record(
        self, actor: Actor, action: str, target: str, target_id: UUID, **detail: str
    ) -> None:
        await self._audit.record(
            AuditRecord(
                actor_kind="staff" if actor.is_staff else "user",
                actor_id=actor.user_id,
                action=action,
                target_type=target,
                target_id=str(target_id),
                detail=detail,
            )
        )

    async def members(self, actor: Actor, tenant_id: UUID) -> list[MemberView]:
        actor.require_administrator()
        rows = await self._members.list(tenant_id)
        people = await self._directory.describe([row.user_id for row in rows])
        names = await self.role_names()
        views: list[MemberView] = []
        for row in rows:
            person = people.get(row.user_id)
            views.append(
                MemberView(
                    user_id=row.user_id,
                    role=row.role,
                    email=person.email if person else "",
                    full_name=person.full_name if person else "",
                    joined_at=row.created_at,
                    role_label=names.get(row.role, row.role),
                )
            )
        return views

    async def invitations(self, actor: Actor, tenant_id: UUID) -> list[Invitation]:
        actor.require_administrator()
        return await self._invitations.list(tenant_id)

    async def invite(self, actor: Actor, tenant_id: UUID, *, email: str, role: str) -> Invitation:
        actor.require_administrator()
        address = clean_invitation_email(email)
        invited_role = await self._assignable(role)
        person = await self._directory.find_by_email(address)
        if person is not None and await self._members.get(tenant_id, person.user_id) is not None:
            raise ConflictError("this person is already a member")
        open_invitations = [
            item for item in await self._invitations.list(tenant_id) if item.is_open
        ]
        if any(item.email == address for item in open_invitations):
            raise ConflictError("an invitation is already open for this address. Resend it instead")
        if len(open_invitations) >= MAX_OPEN_INVITATIONS:
            raise ConflictError("too many open invitations. Revoke some first")
        now = self._clock()
        invitation = Invitation(
            id=new_id(),
            tenant_id=tenant_id,
            email=address,
            role=invited_role,
            invited_by=actor.user_id,
            created_at=now,
            expires_at=None,
            accepted_at=None,
            revoked_at=None,
        )
        await self._invitations.add(invitation)
        self._queue(invitation, now)
        # The invitation id, not the address: the log holds ids and labels only.
        await self._record(actor, "people.invite", "invitation", invitation.id, role=invited_role)
        return invitation

    async def invite_many(
        self, actor: Actor, tenant_id: UUID, rows: Sequence[tuple[str, str]]
    ) -> list[BulkInviteResult]:
        """Invite each (email, role) row, as `invite` would, and say how each went. A row
        that cannot be invited (a bad address, an unknown role, already a member or already
        invited) is reported and skipped; the others are still sent. Nobody gets a password:
        each person chooses their own from the emailed link."""
        actor.require_administrator()
        if not rows:
            raise ValidationError("the file has no rows to invite")
        if len(rows) > MAX_BULK_INVITES:
            raise ValidationError(f"invite at most {MAX_BULK_INVITES} people at a time")
        results: list[BulkInviteResult] = []
        seen: set[str] = set()
        for email, role in rows:
            shown = email.strip()
            key = shown.lower()
            if key in seen:
                results.append(BulkInviteResult(shown, role, "skipped", "listed twice in the file"))
                continue
            seen.add(key)
            try:
                await self.invite(actor, tenant_id, email=shown, role=role.strip() or "member")
            except ConflictError as exc:
                results.append(BulkInviteResult(shown, role, "skipped", str(exc)))
            except ValidationError as exc:
                results.append(BulkInviteResult(shown, role, "failed", str(exc)))
            else:
                results.append(BulkInviteResult(shown, role, "invited", ""))
        return results

    async def resend(self, actor: Actor, tenant_id: UUID, invitation_id: UUID) -> None:
        """Send a fresh link. The worker replaces the token, so the old link stops working."""
        actor.require_administrator()
        self._queue(await self._open(tenant_id, invitation_id), self._clock())
        await self._record(actor, "people.invite_resend", "invitation", invitation_id)

    async def revoke(self, actor: Actor, tenant_id: UUID, invitation_id: UUID) -> None:
        actor.require_administrator()
        invitation = await self._open(tenant_id, invitation_id)
        await self._invitations.revoke(invitation.id, now=self._clock())
        await self._record(actor, "people.invite_revoke", "invitation", invitation.id)

    async def change_role(self, actor: Actor, tenant_id: UUID, user_id: UUID, role: str) -> None:
        actor.require_administrator()
        new_role = await self._assignable(role)
        member = await self._members.get(tenant_id, user_id)
        if member is None:
            raise NotFoundError("member not found")
        check_role_change(
            target_role=member.role,
            new_role=new_role,
            administrators=await self._administrators(tenant_id),
        )
        await self._members.set_role(tenant_id, user_id, new_role)
        await self._record(
            actor, "people.role_change", "person", user_id, before=member.role, after=new_role
        )

    async def remove(self, actor: Actor, tenant_id: UUID, user_id: UUID) -> None:
        actor.require_administrator()
        member = await self._members.get(tenant_id, user_id)
        if member is None:
            raise NotFoundError("member not found")
        check_role_change(
            target_role=member.role,
            new_role=None,
            administrators=await self._administrators(tenant_id),
        )
        await self._members.remove(tenant_id, user_id)
        await self._record(actor, "people.remove", "person", user_id, role=member.role)

    async def _administrators(self, tenant_id: UUID) -> int:
        return sum(1 for item in await self._members.list(tenant_id) if is_administrator(item.role))

    async def _open(self, tenant_id: UUID, invitation_id: UUID) -> Invitation:
        invitation = await self._invitations.get(tenant_id, invitation_id)
        if invitation is None:
            raise NotFoundError("invitation not found")
        if not invitation.is_open:
            raise ConflictError("this invitation is already closed")
        return invitation

    def _queue(self, invitation: Invitation, now: datetime) -> None:
        # The event names the invitation only. The worker creates the token when it sends.
        self._outbox.append(
            tenant_id=invitation.tenant_id,
            event_type=INVITATION_REQUESTED.type,
            payload={"invitation_id": str(invitation.id)},
            occurred_at=now,
        )
