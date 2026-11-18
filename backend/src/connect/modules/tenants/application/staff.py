"""What staff do in the admin portal: review tenants, change their status, invite
organizations, and read the audit log. Every change writes an audit entry in the same
transaction, so a change without its entry cannot be committed."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.tenants.application.setup_ports import MemberStore
from connect.modules.tenants.domain.invitation import clean_invitation_email, is_administrator
from connect.modules.tenants.domain.lifecycle import (
    AuditEntry,
    OrganizationInvitation,
    StaffAction,
    clean_reason,
    next_status,
    parse_action,
)
from connect.modules.tenants.domain.tenant import (
    LifecycleStatus,
    Tenant,
    parse_organization_type,
    validate_name,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.contracts import ORGANIZATION_INVITATION_REQUESTED
from connect.platform.messaging.email import queue_email
from connect.platform.messaging.ports import OutboxWriter
from connect.platform.tenancy.directory import PeopleDirectory

SUPPORT_EMAIL = "sales@connectanswer.com"

_ACTION_PERMISSION: dict[StaffAction, str] = {
    "approve": "tenants.approve",
    "return_for_changes": "tenants.approve",
    "suspend": "tenants.suspend",
    "reactivate": "tenants.suspend",
    "archive": "tenants.archive",
}

_NOTICE: dict[StaffAction, tuple[str, str]] = {
    "approve": (
        "Your organization is approved on Connect Answer",
        "Good news: {name} has been approved and is now active on Connect Answer.",
    ),
    "return_for_changes": (
        "Your Connect Answer setup needs a change",
        "We reviewed {name} and need a change before we can approve it:\n\n{reason}\n\n"
        "Sign in, update your setup, and request go-live again.",
    ),
    "suspend": (
        "Your Connect Answer organization is suspended",
        "Access to {name} on Connect Answer has been suspended.",
    ),
    "reactivate": (
        "Your Connect Answer organization is restored",
        "Access to {name} on Connect Answer has been restored.",
    ),
}


MAX_PAGE_SIZE = 100
TENANT_SORTS: frozenset[str] = frozenset({"name", "code", "created_at", "lifecycle_status"})


@dataclass(frozen=True, slots=True)
class TenantPage:
    items: list[Tenant]
    total: int
    counts: dict[str, int]


@dataclass(frozen=True, slots=True)
class StaffActor:
    user_id: UUID
    email: str
    permissions: frozenset[str]

    def require(self, permission: str) -> None:
        if permission not in self.permissions:
            raise PermissionDeniedError("your staff role does not allow this")


class TenantRegistry(Protocol):
    def get(self, tenant_id: UUID) -> Tenant | None: ...

    def search(
        self,
        *,
        status: str | None,
        query: str,
        limit: int,
        offset: int,
        sort: str = "created_at",
        descending: bool = True,
    ) -> list[Tenant]: ...

    def count(self, *, status: str | None, query: str) -> int:
        """How many tenants match the same filter `search` takes."""
        ...

    def counts(self) -> dict[str, int]: ...

    def set_status(
        self, tenant_id: UUID, status: LifecycleStatus, *, approved_at: datetime | None
    ) -> None:
        """`approved_at` is written only when given; None leaves the stored value."""
        ...


class AuditLog(Protocol):
    def record(self, entry: AuditEntry) -> None: ...

    def list(self, *, tenant_id: UUID | None, limit: int, offset: int = 0) -> list[AuditEntry]: ...

    def count(self, *, tenant_id: UUID | None) -> int: ...


class OrganizationInvitationStore(Protocol):
    def list(self, *, limit: int = 200, offset: int = 0) -> list[OrganizationInvitation]: ...

    def count(self) -> int: ...

    def has_open(self, email: str) -> bool:
        """Whether an invitation to this address is neither accepted nor revoked."""
        ...

    def get(self, invitation_id: UUID) -> OrganizationInvitation | None: ...

    def add(self, invitation: OrganizationInvitation) -> None: ...

    def revoke(self, invitation_id: UUID, *, now: datetime) -> None: ...


class StaffDesk:
    def __init__(
        self,
        *,
        tenants: TenantRegistry,
        members: MemberStore,
        people: PeopleDirectory,
        audit: AuditLog,
        invitations: OrganizationInvitationStore,
        outbox: OutboxWriter,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._tenants = tenants
        self._members = members
        self._people = people
        self._audit = audit
        self._invitations = invitations
        self._outbox = outbox
        self._clock = clock or utcnow

    # Tenants

    def tenants(
        self,
        actor: StaffActor,
        *,
        status: str | None,
        query: str,
        limit: int,
        offset: int,
        sort: str = "created_at",
        descending: bool = True,
    ) -> TenantPage:
        """One page of tenants, the number that match, and a count per status."""
        actor.require("tenants.read")
        if sort not in TENANT_SORTS:
            raise ValidationError("unknown sort column")
        text = query.strip()
        found = self._tenants.search(
            status=status,
            query=text,
            limit=min(max(limit, 1), MAX_PAGE_SIZE),
            offset=max(offset, 0),
            sort=sort,
            descending=descending,
        )
        return TenantPage(
            items=found,
            total=self._tenants.count(status=status, query=text),
            counts=self._tenants.counts(),
        )

    def tenant(self, actor: StaffActor, tenant_id: UUID) -> Tenant:
        actor.require("tenants.read")
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            raise NotFoundError("tenant not found")
        return tenant

    def act(self, actor: StaffActor, tenant_id: UUID, *, action: str, reason: str) -> Tenant:
        """Change a tenant's status, record who did it and why, and tell its administrators."""
        chosen = parse_action(action)
        actor.require(_ACTION_PERMISSION[chosen])
        why = clean_reason(reason)
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            raise NotFoundError("tenant not found")
        status = next_status(
            chosen, tenant.lifecycle_status, was_approved=tenant.approved_at is not None
        )
        now = self._clock()
        self._tenants.set_status(
            tenant_id, status, approved_at=now if chosen == "approve" else None
        )
        self._record(
            actor,
            action=f"tenant.{chosen}",
            tenant_id=tenant_id,
            subject=f"{tenant.name} ({tenant.code}): {tenant.lifecycle_status} to {status}",
            reason=why,
            now=now,
        )
        self._notify(tenant, chosen, why, now)
        updated = self._tenants.get(tenant_id)
        if updated is None:
            raise NotFoundError("tenant not found")
        return updated

    def _notify(self, tenant: Tenant, action: StaffAction, reason: str, now: datetime) -> None:
        notice = _NOTICE.get(action)
        if notice is None:
            return
        subject, template = notice
        administrators = [
            item.user_id
            for item in self._members.list(tenant.id.value)
            if is_administrator(item.role)
        ]
        body = (
            "Hello,\n\n"
            + template.format(name=tenant.name, reason=reason)
            + f"\n\nQuestions: {SUPPORT_EMAIL}\n"
        )
        for person in self._people.describe(administrators).values():
            queue_email(
                self._outbox,
                tenant_id=tenant.id.value,
                to=person.email,
                subject=subject,
                body=body,
                occurred_at=now,
            )

    # Audit

    def audit(
        self,
        actor: StaffActor,
        *,
        tenant_id: UUID | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[AuditEntry]:
        actor.require("audit.read")
        return self._audit.list(
            tenant_id=tenant_id, limit=min(max(limit, 1), MAX_PAGE_SIZE), offset=max(offset, 0)
        )

    def audit_total(self, actor: StaffActor, *, tenant_id: UUID | None = None) -> int:
        actor.require("audit.read")
        return self._audit.count(tenant_id=tenant_id)

    def tenant_history(self, actor: StaffActor, tenant_id: UUID) -> list[AuditEntry]:
        """The entries about one tenant, for anyone who may read that tenant."""
        actor.require("tenants.read")
        return self._audit.list(tenant_id=tenant_id, limit=50)

    def _record(
        self,
        actor: StaffActor,
        *,
        action: str,
        tenant_id: UUID | None,
        subject: str,
        reason: str,
        now: datetime,
    ) -> None:
        self._audit.record(
            AuditEntry(
                id=new_id(),
                occurred_at=now,
                actor_id=actor.user_id,
                actor_email=actor.email,
                action=action,
                tenant_id=tenant_id,
                subject=subject,
                reason=reason,
            )
        )

    # Invitations to register an organization

    def invitations(
        self, actor: StaffActor, *, limit: int = 25, offset: int = 0
    ) -> tuple[list[OrganizationInvitation], int]:
        """One page of invitations, newest first, and how many there are in all."""
        actor.require("tenants.read")
        page = self._invitations.list(
            limit=min(max(limit, 1), MAX_PAGE_SIZE), offset=max(offset, 0)
        )
        return page, self._invitations.count()

    def invite(
        self,
        actor: StaffActor,
        *,
        email: str,
        organization_name: str,
        organization_type: str,
        reason: str,
    ) -> OrganizationInvitation:
        actor.require("tenants.invite")
        address = clean_invitation_email(email)
        name = validate_name(organization_name)
        kind = parse_organization_type(organization_type)
        why = clean_reason(reason)
        if self._people.find_by_email(address) is not None:
            raise ConflictError("this address already has an account. They can sign in instead")
        if self._invitations.has_open(address):
            raise ConflictError("an invitation is already open for this address. Resend it instead")
        now = self._clock()
        invitation = OrganizationInvitation(
            id=new_id(),
            email=address,
            organization_name=name,
            organization_type=kind,
            invited_by=actor.user_id,
            created_at=now,
            expires_at=None,
            accepted_at=None,
            revoked_at=None,
        )
        self._invitations.add(invitation)
        self._record(
            actor,
            action="organization.invite",
            tenant_id=None,
            subject=f"{name} ({address})",
            reason=why,
            now=now,
        )
        self._queue(invitation, now)
        return invitation

    def resend_invitation(self, actor: StaffActor, invitation_id: UUID) -> None:
        actor.require("tenants.invite")
        self._queue(self._open(invitation_id), self._clock())

    def revoke_invitation(self, actor: StaffActor, invitation_id: UUID, *, reason: str) -> None:
        actor.require("tenants.invite")
        why = clean_reason(reason)
        invitation = self._open(invitation_id)
        now = self._clock()
        self._invitations.revoke(invitation.id, now=now)
        self._record(
            actor,
            action="organization.invitation_revoked",
            tenant_id=None,
            subject=f"{invitation.organization_name} ({invitation.email})",
            reason=why,
            now=now,
        )

    def _open(self, invitation_id: UUID) -> OrganizationInvitation:
        invitation = self._invitations.get(invitation_id)
        if invitation is None:
            raise NotFoundError("invitation not found")
        if not invitation.is_open:
            raise ConflictError("this invitation is already closed")
        return invitation

    def _queue(self, invitation: OrganizationInvitation, now: datetime) -> None:
        # The event names the invitation only. The worker creates the token when it sends.
        self._outbox.append(
            tenant_id=None,
            event_type=ORGANIZATION_INVITATION_REQUESTED.type,
            payload={"invitation_id": str(invitation.id)},
            occurred_at=now,
        )
