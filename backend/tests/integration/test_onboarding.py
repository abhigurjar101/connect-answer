"""Onboarding against PostgreSQL: the business profile and branches in the organization's
own database, people and invitations in the control plane through row-level security, and
the go-live request."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.infrastructure.people import SqlPeopleDirectory
from connect.modules.tenants.application.people import People
from connect.modules.tenants.application.setup import (
    Actor,
    BranchInput,
    OrganizationSetup,
    ProfileInput,
)
from connect.modules.tenants.domain.organization import Address
from connect.modules.tenants.infrastructure.handlers import build_tenant_handlers
from connect.modules.tenants.infrastructure.invitation_desk import SqlInvitationDesk
from connect.modules.tenants.infrastructure.models import (
    BranchRow,
    ProfileRow,
    TenantRow,
)
from connect.modules.tenants.infrastructure.setup_repository import (
    SqlBranchStore,
    SqlInvitationStore,
    SqlMemberStore,
    SqlProfileStore,
    SqlSkipStore,
    SqlTenantLifecycle,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.messaging.relay import relay_once
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import Databases
from connect.platform.tenancy.context import apply_session_context
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 16, tzinfo=UTC)
TENANT_A = UUID("11111111-1111-4111-8111-111111111111")
TENANT_B = UUID("44444444-4444-4444-8444-444444444444")
OWNER_A = UUID("33333333-3333-4333-8333-333333333333")
OWNER_B = UUID("55555555-5555-4555-8555-555555555555")
ADDRESS = Address(line1="100 Main St", city="Fairfax", state="VA", postal_code="22030")
BASE = "https://app.example.test"


class Mailbox:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, *, to: str, subject: str, body: str) -> str:
        self.sent.append((to, subject, body))
        return subject

    def last_token(self) -> str:
        return self.sent[-1][2].split("#token=")[1].split()[0].split("&")[0]


@pytest.fixture
def two_tenants(admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None) -> None:
    with admin_engine.begin() as connection:
        for tenant_id, slug in ((TENANT_A, "tenant-a"), (TENANT_B, "tenant-b")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, true, :now, :now, 'clinic', 'onboarding')"
                ),
                {"id": tenant_id, "name": slug.title(), "slug": slug, "now": NOW},
            )
    tenant_dbs.provision_all()


@pytest.fixture
async def owners(tenant_dbs: TenantDatabases, two_tenants: None) -> None:
    """Each organization's owner, in its own database (D30)."""
    for tenant_id, owner, email in (
        (TENANT_A, OWNER_A, "owner.a@example.test"),
        (TENANT_B, OWNER_B, "owner.b@example.test"),
    ):
        async with tenant_dbs.session(tenant_id, admin=True) as session:
            await session.execute(
                text(
                    "INSERT INTO app_user (id, email, full_name, email_verified_at, created_at,"
                    " updated_at) VALUES (:id, :email, 'Owner', :now, :now, :now)"
                ),
                {"id": owner, "email": email, "now": NOW},
            )
            await session.execute(
                text(
                    "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
                    " VALUES (:id, :tenant, :user, 'owner', :now)"
                ),
                {"id": new_id(), "tenant": tenant_id, "user": owner, "now": NOW},
            )
            await session.commit()


@pytest.fixture
async def databases(database_urls: DatabaseUrls) -> AsyncIterator[Databases]:
    found = Databases.build(database_urls.settings())
    try:
        yield found
    finally:
        await found.close()


async def _as_owner_a(session: AsyncSession) -> Actor:
    await apply_session_context(
        session, principal_kind="client", tenant_id=TENANT_A, tenant_ids=frozenset({TENANT_A})
    )
    return Actor(user_id=OWNER_A, is_staff=False, role="owner")


def _setup(session: AsyncSession, tenant_session: AsyncSession) -> OrganizationSetup:
    """`session` is the control plane; `tenant_session` is the organization's own database."""
    return OrganizationSetup(
        tenants=SqlTenantLifecycle(session),
        profiles=SqlProfileStore(tenant_session),
        branches=SqlBranchStore(tenant_session),
        skips=SqlSkipStore(tenant_session),
        members=SqlMemberStore(tenant_session),
        invitations=SqlInvitationStore(tenant_session),
        outbox=SqlOutbox(session),
    )


def _people(session: AsyncSession) -> People:
    """In the organization's own database (D30)."""
    return People(
        members=SqlMemberStore(session),
        invitations=SqlInvitationStore(session),
        directory=SqlPeopleDirectory(session),
        outbox=SqlOutbox(session),
        audit=SqlAuditLog(session),
    )


async def _invite(
    tenant_dbs: TenantDatabases, databases: Databases, email: str, role: str = "member"
) -> str:
    """Invite as tenant A's owner, let the worker send it, and return the emailed token."""
    actor = Actor(user_id=OWNER_A, is_staff=False, role="owner")
    async with tenant_dbs.session(TENANT_A) as session:
        await _people(session).invite(actor, TENANT_A, email=email, role=role)
        await session.commit()
        return await _send(session, databases, email)


async def _send(session: AsyncSession, databases: Databases, email: str) -> str:
    mailbox = Mailbox()
    await relay_once(
        session,
        now=utcnow(),
        handlers=build_tenant_handlers(mailbox, web_base_url=BASE, registry=databases.registry),
    )
    await session.commit()
    assert mailbox.sent[-1][0] == email
    assert "&org=CA-" in mailbox.sent[-1][2]
    return mailbox.last_token()


async def _complete_setup(session: AsyncSession, tenant_session: AsyncSession) -> Actor:
    actor = await _as_owner_a(session)
    setup = _setup(session, tenant_session)
    await setup.save_profile(
        actor,
        TENANT_A,
        ProfileInput(
            legal_name="Tenant A LLC",
            tax_id="12-3456789",
            npi="",
            address=ADDRESS,
            go_live_date=None,
        ),
    )
    await setup.add_branch(
        actor, TENANT_A, BranchInput(name="Main Office", address=ADDRESS, phone="", npi="")
    )
    return actor


async def test_setup_is_stored_and_the_checklist_reflects_it(
    app_session: AsyncSession, tenant_dbs: TenantDatabases, two_tenants: None
) -> None:
    async with tenant_dbs.session(TENANT_A) as tenant_session:
        await _complete_setup(app_session, tenant_session)
        await tenant_session.commit()
        await app_session.commit()

    async with tenant_dbs.session(TENANT_A) as tenant_session:
        actor = await _as_owner_a(app_session)
        tenant, checklist = await _setup(app_session, tenant_session).checklist(actor, TENANT_A)
    assert tenant.lifecycle_status == "onboarding"
    statuses = {item.key: item.status for item in checklist.sections}
    assert statuses["organization_profile"] == "completed"
    assert statuses["branches"] == "completed"
    assert checklist.can_request_go_live is True


async def test_a_tenant_cannot_read_or_change_another_tenants_setup(
    tenant_dbs: TenantDatabases, owners: None
) -> None:
    async with tenant_dbs.session(TENANT_B, admin=True) as session_b:
        await session_b.execute(
            text(
                "INSERT INTO tenant_profiles (tenant_id, legal_name, updated_at)"
                " VALUES (:id, 'Tenant B LLC', :now)"
            ),
            {"id": TENANT_B, "now": NOW},
        )
        await session_b.execute(
            text(
                "INSERT INTO tenant_branches (id, tenant_id, name, created_at, updated_at)"
                " VALUES (:id, :tenant_id, 'B Office', :now, :now)"
            ),
            {"id": new_id(), "tenant_id": TENANT_B, "now": NOW},
        )
        await session_b.commit()

    # B's setup is in B's database. A's database has none of it, even asked by B's id, and
    # changing everything there changes nothing of B's.
    async with tenant_dbs.session(TENANT_A) as session_a:
        assert (await session_a.scalars(select(ProfileRow.tenant_id))).all() == []
        assert (await session_a.scalars(select(BranchRow.tenant_id))).all() == []
        assert await SqlProfileStore(session_a).get(TENANT_B) is None
        changed = await session_a.execute(update(ProfileRow).values(legal_name="Taken over"))
        assert changed.rowcount == 0  # pyright: ignore[reportAttributeAccessIssue]
        await session_a.commit()
    async with tenant_dbs.session(TENANT_B) as session_b:
        profile = await SqlProfileStore(session_b).get(TENANT_B)
        assert profile is not None and profile.legal_name == "Tenant B LLC"
        assert (await session_b.scalars(select(BranchRow.name))).all() == ["B Office"]

    # People are in each organization's own database too (D30): A's holds none of B's.
    async with tenant_dbs.session(TENANT_A) as session_a:
        assert await SqlMemberStore(session_a).list(TENANT_B) == []
        assert [item.user_id for item in await SqlMemberStore(session_a).list(TENANT_A)] == [
            OWNER_A
        ]


async def test_an_invited_person_joins_only_the_inviting_tenant_with_the_invited_role(
    tenant_dbs: TenantDatabases, databases: Databases, owners: None
) -> None:
    token = await _invite(tenant_dbs, databases, "new.person@example.test", role="member")
    async with tenant_dbs.session(TENANT_A) as session:
        stored = (
            await session.execute(text("SELECT token_hash FROM tenant_invitation"))
        ).scalar_one()
        assert stored != token

        desk = SqlInvitationDesk(session, "Tenant-A")
        preview = await desk.preview(token)
        assert preview is not None
        assert (preview.tenant_id, preview.organization_name, preview.email, preview.role) == (
            TENANT_A,
            "Tenant-A",
            "new.person@example.test",
            "member",
        )
        assert await desk.preview("not-the-token") is None

        # Accepting makes the person's account first (identity's `Invitations`), then this.
        user_id = new_id()
        await session.execute(
            text(
                "INSERT INTO app_user (id, email, full_name, email_verified_at, created_at,"
                " updated_at) VALUES (:id, 'new.person@example.test', 'New', :now, :now, :now)"
            ),
            {"id": user_id, "now": NOW},
        )
        assert await desk.accept(token, user_id, now=utcnow()) is True
        await session.commit()
        rows = (
            await session.execute(
                text("SELECT tenant_id, role FROM user_role WHERE user_id = :id"), {"id": user_id}
            )
        ).all()
        assert [tuple(row) for row in rows] == [(TENANT_A, "member")]
        assert await desk.accept(token, new_id(), now=utcnow()) is False
        assert await desk.preview(token) is None
    # The token means nothing in another organization's database.
    async with tenant_dbs.session(TENANT_B) as session:
        assert await SqlInvitationDesk(session, "Tenant-B").preview(token) is None


async def test_a_revoked_or_resent_invitation_stops_working(
    tenant_dbs: TenantDatabases, databases: Databases, owners: None
) -> None:
    first = await _invite(tenant_dbs, databases, "new.person@example.test")
    actor = Actor(user_id=OWNER_A, is_staff=False, role="owner")
    async with tenant_dbs.session(TENANT_A) as session:
        invitation = (await SqlInvitationStore(session).list(TENANT_A))[0]
        await _people(session).resend(actor, TENANT_A, invitation.id)
        await session.commit()
        second = await _send(session, databases, "new.person@example.test")
        desk = SqlInvitationDesk(session, "Tenant-A")
        assert await desk.preview(first) is None
        assert await desk.preview(second) is not None

        await _people(session).revoke(actor, TENANT_A, invitation.id)
        await session.commit()
        assert await desk.preview(second) is None
        assert await desk.accept(second, new_id(), now=utcnow()) is False


async def test_a_tenant_can_ask_to_go_live_but_cannot_activate_itself(
    app_session: AsyncSession, admin_engine: Engine, tenant_dbs: TenantDatabases, two_tenants: None
) -> None:
    async with tenant_dbs.session(TENANT_A) as tenant_session:
        await _complete_setup(app_session, tenant_session)
        await tenant_session.commit()
        await app_session.commit()

    await _as_owner_a(app_session)
    for status in ("active", "suspended"):
        with pytest.raises(DBAPIError):
            async with app_session.begin_nested():
                await app_session.execute(
                    update(TenantRow)
                    .where(TenantRow.id == TENANT_A)
                    .values(lifecycle_status=status)
                )
    others = await app_session.execute(
        update(TenantRow)
        .where(TenantRow.id == TENANT_B)
        .values(lifecycle_status="pending_approval")
    )
    assert others.rowcount == 0  # pyright: ignore[reportAttributeAccessIssue]

    async with tenant_dbs.session(TENANT_A) as tenant_session:
        actor = await _as_owner_a(app_session)
        await _setup(app_session, tenant_session).request_go_live(actor, TENANT_A)
        await app_session.commit()
    with admin_engine.connect() as connection:
        statuses = dict(
            connection.execute(text("SELECT slug, lifecycle_status FROM tenants")).all()  # pyright: ignore[reportArgumentType]
        )
    assert statuses == {"tenant-a": "pending_approval", "tenant-b": "onboarding"}
