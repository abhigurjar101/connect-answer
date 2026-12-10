"""Staff portal rules: who may do what, status changes, the audit log, and invitations."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.tenants.application.staff import StaffActor, StaffDesk
from connect.modules.tenants.domain.invitation import is_administrator
from connect.modules.tenants.domain.lifecycle import (
    AuditEntry,
    OrganizationInvitation,
    clean_reason,
    next_status,
)
from connect.modules.tenants.domain.tenant import LifecycleStatus, Tenant
from connect.modules.tenants.infrastructure.handlers import organization_invitation_email
from connect.modules.tenants.tests.setup_fakes import NOW, SetupWorld
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.messaging.contracts import (
    EMAIL_REQUESTED,
    ORGANIZATION_INVITATION_REQUESTED,
)
from connect.platform.security.permissions import permissions_of, require_permission
from connect.platform.tenancy.directory import PersonSummary

REASON = "Reviewed the profile and the BAA"


class MemoryRegistry:
    def __init__(self, world: SetupWorld) -> None:
        self._world = world

    async def get(self, tenant_id: UUID) -> Tenant | None:
        return self._world.tenants.rows.get(tenant_id)

    def _matching(self, status: str | None, query: str) -> list[Tenant]:
        return [
            item
            for item in self._world.tenants.rows.values()
            if (status is None or item.lifecycle_status == status)
            and query.lower() in f"{item.name} {item.code}".lower()
        ]

    async def search(
        self,
        *,
        status: str | None,
        query: str,
        limit: int,
        offset: int,
        sort: str = "created_at",
        descending: bool = True,
    ) -> list[Tenant]:
        found = sorted(
            self._matching(status, query),
            key=lambda item: str(getattr(item, sort)),
            reverse=descending,
        )
        return found[offset : offset + limit]

    async def count(self, *, status: str | None, query: str) -> int:
        return len(self._matching(status, query))

    async def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for item in self._world.tenants.rows.values():
            result[item.lifecycle_status] = result.get(item.lifecycle_status, 0) + 1
        return result

    async def set_status(
        self, tenant_id: UUID, status: LifecycleStatus, *, approved_at: datetime | None
    ) -> None:
        tenant = self._world.tenants.rows[tenant_id]
        self._world.tenants.rows[tenant_id] = replace(
            tenant,
            lifecycle_status=status,
            approved_at=approved_at if approved_at is not None else tenant.approved_at,
        )


class MemoryAudit:
    def __init__(self) -> None:
        self.rows: list[AuditEntry] = []

    async def record(self, entry: AuditEntry) -> None:
        self.rows.append(entry)

    async def list(
        self, *, tenant_id: UUID | None, limit: int, offset: int = 0
    ) -> list[AuditEntry]:
        found = [item for item in self.rows if tenant_id is None or item.tenant_id == tenant_id]
        return list(reversed(found))[offset : offset + limit]

    async def count(self, *, tenant_id: UUID | None) -> int:
        return len([item for item in self.rows if tenant_id is None or item.tenant_id == tenant_id])


class MemoryOrganizationInvitations:
    def __init__(self) -> None:
        self.rows: dict[UUID, OrganizationInvitation] = {}

    async def list(self, *, limit: int = 200, offset: int = 0) -> list[OrganizationInvitation]:
        return list(self.rows.values())[offset : offset + limit]

    async def count(self) -> int:
        return len(self.rows)

    async def has_open(self, email: str) -> bool:
        return any(item.is_open and item.email == email for item in self.rows.values())

    async def get(self, invitation_id: UUID) -> OrganizationInvitation | None:
        return self.rows.get(invitation_id)

    async def add(self, invitation: OrganizationInvitation) -> None:
        self.rows[invitation.id] = invitation

    async def revoke(self, invitation_id: UUID, *, now: datetime) -> None:
        self.rows[invitation_id] = replace(self.rows[invitation_id], revoked_at=now)


def _staff(*roles: str) -> StaffActor:
    principal = Principal(
        user_id=uuid4(),
        email="reviewer@connectanswer.test",
        kind="staff",
        tenant_ids=frozenset(),
        roles=frozenset({"Staff", *roles}),
    )
    return StaffActor(
        user_id=principal.user_id,
        email=principal.email,
        permissions=frozenset(permissions_of(principal)),
    )


ADMIN = _staff("Staff.Admin")
SUPER = _staff("Staff.SuperAdmin")
SUPPORT = _staff("Staff.Support")


class MemoryAdministrators:
    """The organization's owners and administrators, from the setup world's members."""

    def __init__(self, world: SetupWorld) -> None:
        self._world = world

    async def of(self, tenant_id: UUID) -> list[PersonSummary]:
        ids = [
            item.user_id
            for item in await self._world.members.list(tenant_id)
            if is_administrator(item.role)
        ]
        return list((await self._world.directory.describe(ids)).values())


@dataclass
class Portal:
    status: LifecycleStatus = "pending_approval"
    world: SetupWorld = field(init=False)
    audit: MemoryAudit = field(default_factory=MemoryAudit)
    invitations: MemoryOrganizationInvitations = field(
        default_factory=MemoryOrganizationInvitations
    )

    def __post_init__(self) -> None:
        self.world = SetupWorld(lifecycle_status=self.status)

    @property
    def desk(self) -> StaffDesk:
        return StaffDesk(
            tenants=MemoryRegistry(self.world),
            administrators=MemoryAdministrators(self.world),
            audit=self.audit,
            invitations=self.invitations,
            outbox=self.world.outbox,
            clock=lambda: NOW,
        )

    @property
    def tenant_id(self) -> UUID:
        return self.world.tenant_id

    def current(self) -> Tenant:
        return self.world.tenants.rows[self.tenant_id]

    def emails(self) -> list[tuple[str, str]]:
        return [
            (str(payload["to"]), str(payload["subject"]))
            for _tenant, event_type, payload in self.world.outbox.events
            if event_type == EMAIL_REQUESTED.type
        ]


def test_roles_map_to_permissions() -> None:
    assert SUPPORT.permissions == {
        "tenants.read",
        "alerts.read",
        "billing.read",
        "ai_usage.read",
        "jobs.read",
        "integration_log.read",
    }
    assert "tenants.approve" in ADMIN.permissions
    assert "tenants.archive" not in ADMIN.permissions
    assert "tenants.archive" in SUPER.permissions
    assert _staff().permissions == {
        "tenants.read",
        "alerts.read",
        "billing.read",
        "ai_usage.read",
        "jobs.read",
        "integration_log.read",
    }
    client = Principal(
        user_id=uuid4(),
        email="owner@example.test",
        kind="client",
        tenant_ids=frozenset(),
        roles=frozenset({"Staff.SuperAdmin"}),
    )
    assert permissions_of(client) == frozenset()
    with pytest.raises(PermissionDeniedError):
        require_permission(client, "tenants.read")


async def test_approving_activates_the_tenant_and_records_who_what_when_and_why() -> None:
    portal = Portal()
    updated = await portal.desk.act(
        ADMIN, portal.tenant_id, action="approve", reason=f"  {REASON}  "
    )
    assert updated.lifecycle_status == "active"
    assert updated.approved_at == NOW

    entry = portal.audit.rows[0]
    assert entry.actor_id == ADMIN.user_id
    assert entry.actor_email == "reviewer@connectanswer.test"
    assert entry.action == "tenant.approve"
    assert entry.tenant_id == portal.tenant_id
    assert entry.occurred_at == NOW
    assert entry.reason == REASON
    assert "pending_approval to active" in entry.subject
    assert portal.emails() == [
        ("owner@example.test", "Your organization is approved on Connect Answer")
    ]


async def test_an_action_without_a_real_reason_changes_nothing() -> None:
    portal = Portal()
    for reason in ("", "   ", "ok", "x" * 501):
        with pytest.raises(ValidationError):
            await portal.desk.act(ADMIN, portal.tenant_id, action="approve", reason=reason)
    assert portal.current().lifecycle_status == "pending_approval"
    assert portal.audit.rows == []
    assert clean_reason("  two   words here ") == "two words here"


async def test_a_role_without_the_permission_is_refused_and_nothing_is_recorded() -> None:
    portal = Portal()
    with pytest.raises(PermissionDeniedError):
        await portal.desk.act(SUPPORT, portal.tenant_id, action="approve", reason=REASON)
    with pytest.raises(PermissionDeniedError):
        await portal.desk.act(ADMIN, portal.tenant_id, action="archive", reason=REASON)
    with pytest.raises(PermissionDeniedError):
        await portal.desk.audit(SUPPORT)
    with pytest.raises(PermissionDeniedError):
        await portal.desk.invite(
            SUPPORT,
            email="a@example.test",
            organization_name="A",
            organization_type="clinic",
            reason=REASON,
        )
    nobody = StaffActor(user_id=uuid4(), email="x@example.test", permissions=frozenset())
    with pytest.raises(PermissionDeniedError):
        await portal.desk.tenants(nobody, status=None, query="", limit=10, offset=0)
    assert portal.current().lifecycle_status == "pending_approval"
    assert portal.audit.rows == []
    assert (await portal.desk.tenant(SUPPORT, portal.tenant_id)).name == "Example Clinic"


async def test_returning_for_changes_sends_the_reason_to_the_administrators() -> None:
    portal = Portal()
    portal.world.join("admin@example.test", "admin")
    portal.world.join("member@example.test", "member")
    await portal.desk.act(
        ADMIN, portal.tenant_id, action="return_for_changes", reason="Tax ID does not match"
    )
    assert portal.current().lifecycle_status == "onboarding"
    assert sorted(to for to, _subject in portal.emails()) == [
        "admin@example.test",
        "owner@example.test",
    ]
    body = str(portal.world.outbox.events[-1][2]["body"])
    assert "Tax ID does not match" in body


async def test_suspending_does_not_tell_the_customer_the_internal_reason() -> None:
    portal = Portal(status="active")
    await portal.desk.act(
        ADMIN, portal.tenant_id, action="suspend", reason="Chargeback on invoice 42"
    )
    assert portal.current().lifecycle_status == "suspended"
    assert "Chargeback" not in str(portal.world.outbox.events[-1][2]["body"])
    assert portal.audit.rows[0].reason == "Chargeback on invoice 42"


async def test_reactivating_never_skips_approval() -> None:
    approved = Portal()
    await approved.desk.act(ADMIN, approved.tenant_id, action="approve", reason=REASON)
    await approved.desk.act(ADMIN, approved.tenant_id, action="suspend", reason=REASON)
    await approved.desk.act(ADMIN, approved.tenant_id, action="reactivate", reason=REASON)
    assert approved.current().lifecycle_status == "active"

    in_setup = Portal(status="onboarding")
    await in_setup.desk.act(ADMIN, in_setup.tenant_id, action="suspend", reason=REASON)
    await in_setup.desk.act(ADMIN, in_setup.tenant_id, action="reactivate", reason=REASON)
    assert in_setup.current().lifecycle_status == "onboarding"


@pytest.mark.parametrize(
    ("action", "status"),
    [
        ("approve", "onboarding"),
        ("approve", "active"),
        ("approve", "suspended"),
        ("return_for_changes", "active"),
        ("suspend", "suspended"),
        ("suspend", "archived"),
        ("suspend", "pending_verification"),
        ("reactivate", "active"),
        ("archive", "archived"),
    ],
)
async def test_an_action_that_does_not_apply_is_refused(
    action: str, status: LifecycleStatus
) -> None:
    portal = Portal(status=status)
    with pytest.raises(ConflictError):
        await portal.desk.act(SUPER, portal.tenant_id, action=action, reason=REASON)
    assert portal.current().lifecycle_status == status
    assert portal.audit.rows == []


async def test_unknown_actions_and_tenants_are_refused() -> None:
    portal = Portal()
    with pytest.raises(ValidationError):
        await portal.desk.act(SUPER, portal.tenant_id, action="delete", reason=REASON)
    with pytest.raises(NotFoundError):
        await portal.desk.act(SUPER, uuid4(), action="approve", reason=REASON)
    assert next_status("archive", "active", was_approved=True) == "archived"


async def test_archiving_needs_a_super_admin_and_sends_no_email() -> None:
    portal = Portal(status="active")
    await portal.desk.act(SUPER, portal.tenant_id, action="archive", reason=REASON)
    assert portal.current().lifecycle_status == "archived"
    assert portal.emails() == []
    assert portal.audit.rows[0].action == "tenant.archive"


async def test_the_list_filters_by_status_and_text_and_counts_every_status() -> None:
    portal = Portal()
    page = await portal.desk.tenants(
        SUPPORT, status="pending_approval", query="  example ", limit=50, offset=0
    )
    assert [item.code for item in page.items] == ["CA-7KQ2M9XA"]
    assert page.total == 1
    assert page.counts == {"pending_approval": 1}
    active = await portal.desk.tenants(SUPPORT, status="active", query="", limit=50, offset=0)
    assert (active.items, active.total) == ([], 0)
    assert active.counts == {"pending_approval": 1}
    assert (
        await portal.desk.tenants(SUPPORT, status=None, query="nomatch", limit=50, offset=0)
    ).total == 0
    with pytest.raises(ValidationError):
        await portal.desk.tenants(
            SUPPORT, status=None, query="", limit=50, offset=0, sort="password"
        )


async def test_lists_come_in_pages_with_a_total() -> None:
    portal = Portal()
    for index in range(5):
        await portal.desk.act(
            ADMIN,
            portal.tenant_id,
            action="suspend" if index % 2 == 0 else "reactivate",
            reason=f"paging reason {index}",
        )
    first = await portal.desk.audit(ADMIN, limit=2, offset=0)
    second = await portal.desk.audit(ADMIN, limit=2, offset=2)
    last = await portal.desk.audit(ADMIN, limit=2, offset=4)
    assert [item.reason for item in first] == ["paging reason 4", "paging reason 3"]
    assert [item.reason for item in second] == ["paging reason 2", "paging reason 1"]
    assert [item.reason for item in last] == ["paging reason 0"]
    assert await portal.desk.audit_total(ADMIN) == 5
    assert len(await portal.desk.audit(ADMIN, limit=10_000)) == 5

    for index in range(3):
        await portal.desk.invite(
            ADMIN,
            email=f"owner{index}@example.test",
            organization_name=f"Clinic {index}",
            organization_type="clinic",
            reason=REASON,
        )
    items, total = await portal.desk.invitations(ADMIN, limit=2, offset=2)
    assert (len(items), total) == (1, 3)
    with pytest.raises(PermissionDeniedError):
        await portal.desk.audit_total(SUPPORT)


async def test_history_is_newest_first_and_per_tenant() -> None:
    portal = Portal()
    await portal.desk.act(ADMIN, portal.tenant_id, action="approve", reason="first reason")
    await portal.desk.act(ADMIN, portal.tenant_id, action="suspend", reason="second reason")
    assert [item.reason for item in await portal.desk.audit(ADMIN)] == [
        "second reason",
        "first reason",
    ]
    assert len(await portal.desk.tenant_history(SUPPORT, portal.tenant_id)) == 2
    assert await portal.desk.tenant_history(SUPPORT, uuid4()) == []


async def test_inviting_an_organization_is_recorded_and_queues_no_token() -> None:
    portal = Portal()
    invitation = await portal.desk.invite(
        ADMIN,
        email=" New.Owner@Example.TEST ",
        organization_name="  New Clinic ",
        organization_type="dme_provider",
        reason="Signed the pilot agreement",
    )
    assert (invitation.email, invitation.organization_name) == (
        "new.owner@example.test",
        "New Clinic",
    )
    tenant_id, event_type, payload = portal.world.outbox.events[-1]
    assert (tenant_id, event_type) == (None, ORGANIZATION_INVITATION_REQUESTED.type)
    assert payload == {"invitation_id": str(invitation.id)}
    entry = portal.audit.rows[-1]
    assert (entry.action, entry.tenant_id, entry.reason) == (
        "organization.invite",
        None,
        "Signed the pilot agreement",
    )
    assert "new.owner@example.test" in entry.subject


async def test_organization_invitation_rules() -> None:
    portal = Portal()

    async def invite(email: str, **changes: str) -> OrganizationInvitation:
        values = {
            "organization_name": "New Clinic",
            "organization_type": "clinic",
            "reason": REASON,
            **changes,
        }
        return await portal.desk.invite(ADMIN, email=email, **values)

    # An account in another organization is no obstacle: one account per organization (D30).
    assert (await invite("owner@example.test")).email == "owner@example.test"
    with pytest.raises(ValidationError):
        await invite("not-an-email")
    with pytest.raises(ValidationError):
        await invite("a@example.test", organization_type="spaceship")
    with pytest.raises(ValidationError):
        await invite("a@example.test", reason="")

    first = await invite("a@example.test")
    with pytest.raises(ConflictError, match="already open"):
        await invite("A@example.test")
    queued = len(portal.world.outbox.events)
    await portal.desk.resend_invitation(ADMIN, first.id)
    assert len(portal.world.outbox.events) == queued + 1

    with pytest.raises(ValidationError):
        await portal.desk.revoke_invitation(ADMIN, first.id, reason="")
    await portal.desk.revoke_invitation(ADMIN, first.id, reason="Sent to the wrong person")
    assert portal.invitations.rows[first.id].state(now=NOW) == "revoked"
    assert portal.audit.rows[-1].action == "organization.invitation_revoked"
    with pytest.raises(ConflictError, match="already closed"):
        await portal.desk.resend_invitation(ADMIN, first.id)
    with pytest.raises(NotFoundError):
        await portal.desk.resend_invitation(ADMIN, uuid4())
    assert (await invite("a@example.test")).is_open


def test_an_organization_invitation_expires() -> None:
    invitation = OrganizationInvitation(
        id=uuid4(),
        email="a@example.test",
        organization_name="A",
        organization_type="clinic",
        invited_by=uuid4(),
        created_at=NOW,
        expires_at=NOW + timedelta(days=14),
        accepted_at=None,
        revoked_at=None,
    )
    assert invitation.state(now=NOW + timedelta(days=13)) == "pending"
    assert invitation.state(now=NOW + timedelta(days=14)) == "expired"


def test_the_organization_invitation_email_links_to_registration() -> None:
    subject, body = organization_invitation_email(
        organization="New Clinic", web_base_url="https://app.example.test/", token="TOKEN"
    )
    assert "Connect Answer" in subject
    assert "https://app.example.test/register#invite=TOKEN" in body
    assert "?invite=" not in body
    assert "New Clinic" in body
