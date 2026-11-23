"""Staff portal against PostgreSQL: status changes with their audit entries, the
append-only log, invitations from staff, and what a suspended tenant's people lose."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.application.commands import RegisterCommand
from connect.modules.identity.application.registration import AccountPolicy, Register
from connect.modules.identity.domain.registration import TERMS_VERSION
from connect.modules.identity.infrastructure.models import RegistrationEventRow
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.pending import SqlPendingRegistrations
from connect.modules.identity.infrastructure.people import SqlPeopleDirectory
from connect.modules.identity.infrastructure.repository import (
    SqlAuthEventLog,
)
from connect.modules.identity.infrastructure.token_resolver import SqlTokenPrincipalResolver
from connect.modules.tenants.application.modules import ModuleDesk
from connect.modules.tenants.application.roles import RoleDirectory
from connect.modules.tenants.application.staff import StaffActor, StaffDesk
from connect.modules.tenants.infrastructure.handlers import build_tenant_handlers
from connect.modules.tenants.infrastructure.module_repository import SqlModuleStore
from connect.modules.tenants.infrastructure.registrar import SqlOrganizationRegistrar
from connect.modules.tenants.infrastructure.staff_repository import (
    AuditRow,
    OrganizationInvitationRow,
    SqlAuditLog,
    SqlMembershipRegister,
    SqlOrganizationInvitationDesk,
    SqlOrganizationInvitationStore,
    SqlTenantRegistry,
)
from connect.platform.auth.hydra import TokenClaims
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.messaging.relay import relay_once
from connect.platform.persistence.databases import Databases
from connect.platform.tenancy.context import apply_session_context
from connect.platform.tenancy.directory import PersonSummary
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 16, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
EMAIL = "owner@exampleclinic.test"
PASSWORD = "Correct-Horse-42"
HASHER = Argon2PasswordHasher()
REASON = "Reviewed the profile and the agreement"
ADMIN = StaffActor(
    user_id=UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
    email="reviewer@connectanswer.test",
    permissions=frozenset(
        {
            "tenants.read",
            "tenants.approve",
            "tenants.suspend",
            "tenants.invite",
            "audit.read",
            "modules.manage",
        }
    ),
)


class Mailbox:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, *, to: str, subject: str, body: str) -> str:
        self.sent.append((to, subject, body))
        return subject


class _NoAdministrators:
    """These checks are about status and the audit log; notices to administrators are
    covered where the desk is tested with people."""

    async def of(self, tenant_id: UUID) -> list[PersonSummary]:
        del tenant_id
        return []


async def _staff(session: AsyncSession) -> StaffDesk:
    await apply_session_context(
        session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    return StaffDesk(
        tenants=SqlTenantRegistry(session),
        administrators=_NoAdministrators(),
        audit=SqlAuditLog(session),
        invitations=SqlOrganizationInvitationStore(session),
        outbox=SqlOutbox(session),
    )


async def _register(session: AsyncSession, *, token: str = "", email: str = EMAIL) -> bool:
    await apply_session_context(
        session, principal_kind="registration", tenant_id=None, tenant_ids=frozenset()
    )
    verified = await Register(
        pending=SqlPendingRegistrations(session),
        events=SqlAuthEventLog(session, row=RegistrationEventRow),
        hasher=HASHER,
        organizations=SqlOrganizationRegistrar(session),
        outbox=SqlOutbox(session),
        policy=AccountPolicy(),
        invitations=SqlOrganizationInvitationDesk(session),
    ).execute(
        RegisterCommand(
            organization_name="Example Clinic",
            organization_type="clinic",
            full_name="Sam Rivera",
            email=email,
            phone="7035550142",
            password=PASSWORD,
            accept_terms=True,
            terms_version=TERMS_VERSION,
            client_key="203.0.113.5",
            invitation_token=token,
        )
    )
    await session.commit()
    return verified


def _pending_tenant(admin_engine: Engine) -> None:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Example Clinic', 'example', true, :now, :now, 'clinic',"
                " 'pending_approval')"
            ),
            {"id": TENANT, "now": NOW},
        )


async def test_approving_writes_the_status_and_the_audit_entry_together(
    app_session: AsyncSession, admin_engine: Engine
) -> None:
    _pending_tenant(admin_engine)
    updated = await (await _staff(app_session)).act(ADMIN, TENANT, action="approve", reason=REASON)
    await app_session.commit()
    assert updated.lifecycle_status == "active"
    assert updated.approved_at is not None

    with admin_engine.connect() as connection:
        row = connection.execute(
            text("SELECT actor_email, action, tenant_id, reason, subject FROM staff_audit_log")
        ).one()
    assert row.actor_email == "reviewer@connectanswer.test"
    assert row.action == "tenant.approve"
    assert row.tenant_id == TENANT
    assert row.reason == REASON
    assert "pending_approval to active" in row.subject

    desk = await _staff(app_session)
    page = await desk.tenants(ADMIN, status="active", query="CLINIC", limit=10, offset=0)
    assert [item.id.value for item in page.items] == [TENANT]
    assert (page.total, page.counts) == (1, {"active": 1})
    assert (await desk.tenants(ADMIN, status=None, query="100%", limit=10, offset=0)).total == 0
    by_name = await desk.tenants(
        ADMIN, status=None, query="", limit=1, offset=0, sort="name", descending=False
    )
    assert (len(by_name.items), by_name.total) == (1, 1)
    assert (await desk.tenants(ADMIN, status=None, query="", limit=1, offset=1)).items == []
    assert await desk.audit_total(ADMIN) == 1
    assert await desk.audit(ADMIN, limit=10, offset=1) == []


async def test_a_refused_action_leaves_no_audit_entry(
    app_session: AsyncSession, admin_engine: Engine
) -> None:
    _pending_tenant(admin_engine)
    with pytest.raises(Exception, match="only a suspended"):
        await (await _staff(app_session)).act(ADMIN, TENANT, action="reactivate", reason=REASON)
    await app_session.rollback()
    with admin_engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM staff_audit_log")).scalar_one() == 0


async def test_the_audit_log_cannot_be_changed_or_read_by_a_client(
    app_session: AsyncSession, admin_engine: Engine
) -> None:
    _pending_tenant(admin_engine)
    await (await _staff(app_session)).act(ADMIN, TENANT, action="approve", reason=REASON)
    await app_session.commit()

    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    for statement in (update(AuditRow).values(reason="rewritten"), delete(AuditRow)):
        with pytest.raises(DBAPIError):
            async with app_session.begin_nested():
                await app_session.execute(statement)

    await apply_session_context(
        app_session, principal_kind="client", tenant_id=TENANT, tenant_ids=frozenset({TENANT})
    )
    assert (await app_session.scalars(select(AuditRow.id))).all() == []
    with pytest.raises(DBAPIError):
        async with app_session.begin_nested():
            app_session.add(
                AuditRow(
                    id=new_id(),
                    occurred_at=NOW,
                    actor_id=new_id(),
                    actor_email="forged@example.test",
                    action="tenant.approve",
                    tenant_id=TENANT,
                    subject="",
                    reason="forged",
                    details={},
                )
            )
            await app_session.flush()


def _organization_with_owner(admin_engine: Engine, tenant_dbs: TenantDatabases) -> str:
    """An active organization with a database, holding its owner (D30). Returns its key."""
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Example Clinic', 'example', true, :now, :now, 'clinic',"
                " 'active')"
            ),
            {"id": TENANT, "now": NOW},
        )
    return tenant_dbs.provision(TENANT)


async def _add_owner(tenant_dbs: TenantDatabases) -> UUID:
    user_id = new_id()
    async with tenant_dbs.session(TENANT) as session:
        await session.execute(
            text(
                "INSERT INTO app_user (id, email, full_name, email_verified_at, created_at,"
                " updated_at) VALUES (:id, :email, 'Sam Rivera', :now, :now, :now)"
            ),
            {"id": user_id, "email": EMAIL, "now": NOW},
        )
        await session.execute(
            text(
                "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
                " VALUES (:id, :tenant, :user, 'owner', :now)"
            ),
            {"id": new_id(), "tenant": TENANT, "user": user_id, "now": NOW},
        )
        await session.commit()
    return user_id


async def test_a_suspended_tenant_drops_out_of_its_peoples_access(
    app_session: AsyncSession,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    database_urls: DatabaseUrls,
) -> None:
    key = _organization_with_owner(admin_engine, tenant_dbs)
    user_id = await _add_owner(tenant_dbs)
    claims = TokenClaims(
        user_id=user_id, tenant_key=key, session_id="", acr="", amr=("pwd",), auth_time=0
    )
    databases = Databases.build(database_urls.settings())
    try:
        resolver = SqlTokenPrincipalResolver(databases)
        before = await resolver.resolve(claims)
        assert before is not None and before.tenant_ids == frozenset({TENANT})

        await (await _staff(app_session)).act(ADMIN, TENANT, action="suspend", reason=REASON)
        await app_session.commit()
        databases.registry.invalidate(tenant_id=TENANT)
        assert await resolver.resolve(claims) is None

        await (await _staff(app_session)).act(ADMIN, TENANT, action="reactivate", reason=REASON)
        await app_session.commit()
        databases.registry.invalidate(tenant_id=TENANT)
        restored = await resolver.resolve(claims)
        assert restored is not None and restored.tenant_ids == frozenset({TENANT})
    finally:
        await databases.close()


async def test_an_invitation_from_staff_registers_a_verified_account_in_onboarding(
    app_session: AsyncSession, admin_engine: Engine, database_urls: DatabaseUrls
) -> None:
    desk = await _staff(app_session)
    await desk.invite(
        ADMIN,
        email=EMAIL,
        organization_name="Example Clinic",
        organization_type="clinic",
        reason=REASON,
    )
    await app_session.commit()
    mailbox = Mailbox()
    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    await relay_once(
        app_session,
        now=utcnow(),
        handlers=build_tenant_handlers(
            mailbox,
            web_base_url="https://app.example.test",
            registry=Databases.build(database_urls.settings()).registry,
        ),
    )
    await app_session.commit()
    to, _subject, body = mailbox.sent[0]
    assert to == EMAIL
    token = body.split("#invite=")[1].split()[0]
    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    stored = (
        await app_session.execute(text("SELECT token_hash FROM organization_invitations"))
    ).scalar_one()
    assert stored != token

    public = SqlOrganizationInvitationDesk(app_session)
    preview = await public.preview(token)
    assert preview is not None
    assert (preview.email, preview.organization_name) == (EMAIL, "Example Clinic")
    # Holding the token shows that one invitation. A wrong token shows none at all.
    assert len((await app_session.scalars(select(OrganizationInvitationRow.id))).all()) == 1
    assert await public.preview("not-the-token") is None
    assert (await app_session.scalars(select(OrganizationInvitationRow.id))).all() == []
    await app_session.rollback()

    assert await _register(app_session, token=token) is True
    with admin_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT p.verified_at IS NOT NULL AS verified, t.lifecycle_status,"
                " (SELECT accepted_at IS NOT NULL FROM organization_invitations) AS closed"
                " FROM pending_registration p JOIN tenants t ON t.id = p.tenant_id"
            )
        ).one()
        operations = connection.execute(text("SELECT kind, state FROM tenant_operation")).all()
    assert tuple(row) == (True, "onboarding", True)
    # Invited means verified, so the organization's database is queued at once (D22).
    assert [tuple(item) for item in operations] == [("provision", "queued")]
    assert await public.preview(token) is None


async def test_a_client_cannot_see_or_create_invitations_from_staff(
    app_session: AsyncSession,
) -> None:
    desk = await _staff(app_session)
    await desk.invite(
        ADMIN,
        email=EMAIL,
        organization_name="Example Clinic",
        organization_type="clinic",
        reason=REASON,
    )
    await app_session.commit()
    await apply_session_context(
        app_session, principal_kind="client", tenant_id=TENANT, tenant_ids=frozenset({TENANT})
    )
    assert (await app_session.scalars(select(OrganizationInvitationRow.id))).all() == []
    with pytest.raises(DBAPIError):
        app_session.add(
            OrganizationInvitationRow(
                id=new_id(),
                email="planted@example.test",
                organization_name="Planted",
                organization_type="clinic",
                invited_by=new_id(),
                created_at=NOW,
            )
        )
        await app_session.flush()


async def test_module_access_is_set_by_staff_and_only_read_by_the_tenant(
    app_session: AsyncSession, admin_engine: Engine
) -> None:
    _pending_tenant(admin_engine)
    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    desk = ModuleDesk(
        tenants=SqlTenantRegistry(app_session),
        modules=SqlModuleStore(app_session),
        audit=SqlAuditLog(app_session),
    )
    await desk.set(ADMIN, TENANT, module="calls", enabled=True, reason=REASON)
    await desk.set(ADMIN, TENANT, module="brain", enabled=True, reason=REASON)
    result = await desk.set(ADMIN, TENANT, module="brain", enabled=False, reason=REASON)
    await app_session.commit()
    assert result.enabled == {"calls"}

    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    page = await desk.page(ADMIN, status=None, query="example", limit=25, offset=0)
    assert [(item.tenant.id.value, item.enabled) for item in page.items] == [
        (TENANT, frozenset({"calls"}))
    ]
    actions = (
        await app_session.scalars(select(AuditRow.action).order_by(AuditRow.occurred_at))
    ).all()
    assert sorted(actions) == ["module.disable", "module.enable", "module.enable"]
    await app_session.rollback()

    # The tenant's own people can see what they have and cannot change it.
    await apply_session_context(
        app_session, principal_kind="client", tenant_id=TENANT, tenant_ids=frozenset({TENANT})
    )
    store = SqlModuleStore(app_session)
    assert await store.enabled(TENANT) == {"calls"}
    await store.disable(TENANT, "calls")
    assert await store.enabled(TENANT) == {"calls"}
    with pytest.raises(DBAPIError):
        await store.enable(TENANT, "outreach", by=ADMIN.user_id, now=NOW)
    await app_session.rollback()

    # Someone in another tenant sees nothing.
    other = UUID("22222222-2222-4222-8222-222222222222")
    await apply_session_context(
        app_session, principal_kind="client", tenant_id=other, tenant_ids=frozenset({other})
    )
    assert await SqlModuleStore(app_session).enabled(TENANT) == frozenset()


async def test_staff_list_who_holds_which_role_one_organization_at_a_time(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _organization_with_owner(admin_engine, tenant_dbs)
    await _add_owner(tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        directory = RoleDirectory(
            memberships=SqlMembershipRegister(
                session, tenant_name="Example Clinic", tenant_code="CA-EXAMPLE"
            ),
            people=SqlPeopleDirectory(session),
        )
        page = await directory.members(ADMIN, role=None, limit=25, offset=0)
        assert page.total == 1
        row = page.items[0]
        assert (row.email, row.full_name, row.record.role) == (EMAIL, "Sam Rivera", "owner")
        assert row.record.tenant_name == "Example Clinic"
        assert (await directory.members(ADMIN, role="member", limit=25, offset=0)).total == 0
