"""Sign-up against PostgreSQL: one transaction through row-level security in the control
plane, the worker's email handlers, verification (which gives the organization its own
database), password reset, and cleanup."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, pool, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.hosts.migrate.main import fleet_for
from connect.hosts.worker.main import provision_waiting
from connect.modules.identity.application.commands import RegisterCommand
from connect.modules.identity.application.registration import (
    AccountPolicy,
    Register,
    RequestAccountEmail,
    ResetPassword,
    VerifyEmail,
)
from connect.modules.identity.domain.registration import TERMS_VERSION
from connect.modules.identity.infrastructure.handlers import build_account_handlers
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.repository import (
    SqlAuthEventLog,
    SqlCredentialStore,
    SqlSessionStore,
    SqlTokenStore,
    SqlUserRepository,
)
from connect.modules.identity.infrastructure.retention import delete_users, unverified_users
from connect.modules.tenants.infrastructure.directory import SqlMembershipDirectory
from connect.modules.tenants.infrastructure.fleet import (
    ROLES,
    database_name,
    new_tenant_key,
    role_name,
)
from connect.modules.tenants.infrastructure.models import MembershipRow, TenantRow
from connect.modules.tenants.infrastructure.registrar import SqlOrganizationRegistrar
from connect.modules.tenants.infrastructure.retention import remove_unverified_organizations
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.messaging.relay import relay_once
from connect.platform.persistence.databases import Databases
from connect.platform.tenancy.context import apply_session_context
from testsupport import DatabaseUrls, with_database

pytestmark = pytest.mark.integration

EMAIL = "sam@exampleclinic.test"
PASSWORD = "Correct-Horse-42"
HASHER = Argon2PasswordHasher()
POLICY = AccountPolicy()
BASE = "https://app.example.test"


class Mailbox:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, *, to: str, subject: str, body: str) -> str:
        self.sent.append((to, subject, body))
        return subject

    def last_token(self) -> str:
        return self.sent[-1][2].split("#token=")[1].split()[0]


async def _registration(session: AsyncSession) -> None:
    await apply_session_context(
        session, principal_kind="registration", tenant_id=None, tenant_ids=frozenset()
    )


async def _register(
    session: AsyncSession, email: str = EMAIL, name: str = "Example Clinic"
) -> None:
    await _registration(session)
    await Register(
        users=SqlUserRepository(session),
        credentials=SqlCredentialStore(session),
        events=SqlAuthEventLog(session),
        hasher=HASHER,
        organizations=SqlOrganizationRegistrar(session),
        outbox=SqlOutbox(session),
        policy=POLICY,
    ).execute(
        RegisterCommand(
            organization_name=name,
            organization_type="clinic",
            full_name="Sam Rivera",
            email=email,
            phone="(703) 555-0142",
            password=PASSWORD,
            accept_terms=True,
            terms_version=TERMS_VERSION,
            client_key="203.0.113.5",
        )
    )
    await session.commit()


async def _deliver(session: AsyncSession, mailbox: Mailbox) -> list[str]:
    await apply_session_context(
        session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    delivered = await relay_once(
        session, now=utcnow(), handlers=build_account_handlers(mailbox, web_base_url=BASE)
    )
    await session.commit()
    return [item["event_type"] for item in delivered]


async def _verify(session: AsyncSession, token: str) -> bool:
    await _registration(session)
    done = await VerifyEmail(
        users=SqlUserRepository(session),
        tokens=SqlTokenStore(session),
        events=SqlAuthEventLog(session),
        organizations=SqlOrganizationRegistrar(session),
    ).execute(token)
    await session.commit()
    return done


def _tenant(admin_engine: Engine) -> dict[str, object]:
    with admin_engine.connect() as connection:
        row = (
            connection.execute(
                text(
                    "SELECT code, organization_type, lifecycle_status, healthcare_enabled, slug "
                    "FROM tenants"
                )
            )
            .mappings()
            .one()
        )
    return dict(row)


async def test_sign_up_creates_the_account_tenant_and_owner_then_verification_opens_onboarding(
    app_session: AsyncSession,
    admin_engine: Engine,
) -> None:
    await _register(app_session)
    tenant = _tenant(admin_engine)
    assert str(tenant["code"]).startswith("CA-")
    assert tenant["organization_type"] == "clinic"
    assert tenant["lifecycle_status"] == "pending_verification"
    assert tenant["healthcare_enabled"] is True
    assert str(tenant["slug"]).startswith("example-clinic-")

    mailbox = Mailbox()
    assert await _deliver(app_session, mailbox) == ["identity.verification_requested"]
    to, subject, body = mailbox.sent[0]
    assert to == EMAIL
    assert "Verify" in subject
    assert f"{BASE}/verify-email#token=" in body

    assert await _verify(app_session, mailbox.last_token()) is True
    assert _tenant(admin_engine)["lifecycle_status"] == "onboarding"
    user = await SqlUserRepository(app_session).get_by_email(EMAIL)
    assert user is not None and user.is_verified
    access = await SqlMembershipDirectory(app_session).tenants_for(user.id)
    assert [(item.role, item.lifecycle_status) for item in access] == [("owner", "onboarding")]
    assert await _verify(app_session, mailbox.last_token()) is False


async def test_the_stored_token_is_a_hash_and_a_failed_send_stores_nothing(
    app_session: AsyncSession,
) -> None:
    await _register(app_session)

    class Down:
        def send(self, *, to: str, subject: str, body: str) -> str:
            raise ConnectionError("mail is down")

    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    delivered = await relay_once(
        app_session, now=utcnow(), handlers=build_account_handlers(Down(), web_base_url=BASE)
    )
    await app_session.commit()
    assert delivered == []
    assert (await app_session.execute(text("SELECT count(*) FROM user_tokens"))).scalar_one() == 0

    mailbox = Mailbox()
    later = utcnow() + timedelta(hours=2)
    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    await relay_once(
        app_session, now=later, handlers=build_account_handlers(mailbox, web_base_url=BASE)
    )
    await app_session.commit()
    stored = (await app_session.execute(text("SELECT token_hash FROM user_tokens"))).scalar_one()
    assert stored != mailbox.last_token()
    assert len(stored) == 64


async def test_a_second_sign_up_with_the_same_email_creates_nothing(
    app_session: AsyncSession,
    admin_engine: Engine,
) -> None:
    await _register(app_session)
    await _register(app_session, name="Second Clinic")
    with admin_engine.connect() as connection:
        counts = connection.execute(
            text("SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM tenants)")
        ).one()
    assert tuple(counts) == (1, 1)


async def test_forgot_and_reset_password(app_session: AsyncSession) -> None:
    await _register(app_session)
    mailbox = Mailbox()
    await _deliver(app_session, mailbox)
    await _verify(app_session, mailbox.last_token())

    await _registration(app_session)
    await RequestAccountEmail(
        users=SqlUserRepository(app_session),
        events=SqlAuthEventLog(app_session),
        outbox=SqlOutbox(app_session),
        policy=POLICY,
    ).forgot_password(email=EMAIL, client_key="203.0.113.5")
    await app_session.commit()
    assert await _deliver(app_session, mailbox) == ["identity.password_reset_requested"]
    assert f"{BASE}/reset-password#token=" in mailbox.sent[-1][2]

    await _registration(app_session)
    done = await ResetPassword(
        users=SqlUserRepository(app_session),
        credentials=SqlCredentialStore(app_session),
        tokens=SqlTokenStore(app_session),
        sessions=SqlSessionStore(app_session),
        events=SqlAuthEventLog(app_session),
        hasher=HASHER,
        outbox=SqlOutbox(app_session),
    ).execute(mailbox.last_token(), "Brand-New-Pass-7")
    await app_session.commit()
    assert done is True
    user = await SqlUserRepository(app_session).get_by_email(EMAIL)
    assert user is not None
    stored = await SqlCredentialStore(app_session).get_hash(user.id)
    assert stored is not None and HASHER.verify(stored, "Brand-New-Pass-7")
    assert await _deliver(app_session, mailbox) == ["identity.password_changed"]
    assert "password" in mailbox.sent[-1][1].lower()


async def test_the_registration_kind_can_do_only_what_sign_up_needs(
    app_session: AsyncSession,
) -> None:
    now = datetime(2026, 11, 16, tzinfo=UTC)
    tenant_id, user_id = new_id(), new_id()

    def tenant(status: str) -> TenantRow:
        return TenantRow(
            id=tenant_id,
            name="Sneaky",
            slug=f"sneaky-{status}",
            healthcare_enabled=False,
            created_at=now,
            updated_at=now,
            code=f"CA-{status[:8].upper()}",
            organization_type="business",
            lifecycle_status=status,
            key=new_tenant_key("sneaky"),
            status="provisioning",
        )

    async def as_registration() -> None:
        await apply_session_context(
            app_session,
            principal_kind="registration",
            tenant_id=tenant_id,
            tenant_ids=frozenset(),
            user_id=user_id,
        )

    # It cannot create a tenant that is already active.
    await as_registration()
    app_session.add(tenant("active"))
    with pytest.raises(DBAPIError):
        await app_session.flush()
    await app_session.rollback()

    # It cannot make itself anything but the owner, or add someone else.
    await as_registration()
    app_session.add(tenant("pending_verification"))
    await app_session.flush()
    for role, member in (("admin", user_id), ("owner", new_id())):
        with pytest.raises(DBAPIError):
            async with app_session.begin_nested():
                app_session.add(
                    MembershipRow(
                        id=new_id(), tenant_id=tenant_id, user_id=member, role=role, created_at=now
                    )
                )
                await app_session.flush()
    await app_session.rollback()

    # It sees no tenants and no memberships that are not its own.
    await as_registration()
    assert (await app_session.scalars(select(TenantRow.id))).all() == []
    assert (await app_session.scalars(select(MembershipRow.id))).all() == []

    # It cannot queue an event for a tenant, only a platform event.
    with pytest.raises(DBAPIError):
        SqlOutbox(app_session).append(
            tenant_id=new_id(), event_type="test.sneaky", payload={}, occurred_at=now
        )
        await app_session.flush()
    await app_session.rollback()


async def test_unverified_sign_ups_are_removed_with_their_pending_tenant(
    app_session: AsyncSession,
    admin_engine: Engine,
) -> None:
    await _register(app_session)
    await _register(app_session, email="kept@example.test", name="Kept Clinic")
    mailbox = Mailbox()
    await _deliver(app_session, mailbox)
    await _verify(app_session, mailbox.last_token())

    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    stale = await unverified_users(app_session, created_before=utcnow() + timedelta(minutes=1))
    assert len(stale) == 1
    assert await remove_unverified_organizations(app_session, stale) == 1
    assert await delete_users(app_session, stale) == 1
    await app_session.commit()

    with admin_engine.connect() as connection:
        emails = connection.execute(text("SELECT email FROM users")).scalars().all()
        tenants = connection.execute(text("SELECT name FROM tenants")).scalars().all()
        orphans = connection.execute(
            text(
                "SELECT count(*) FROM user_credentials c LEFT JOIN users u ON u.id = c.user_id"
                " WHERE u.id IS NULL"
            )
        ).scalar_one()
    assert emails == ["kept@example.test"]
    assert tenants == ["Kept Clinic"]
    assert orphans == 0


def _drop_provisioned(server: str, key: str) -> None:
    engine = create_engine(
        with_database(server, "postgres"), poolclass=pool.NullPool, isolation_level="AUTOCOMMIT"
    )
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql(f"DROP DATABASE IF EXISTS {database_name(key)} WITH (FORCE)")
            for role in ROLES:
                connection.exec_driver_sql(f"DROP ROLE IF EXISTS {role_name(key, role)}")
    finally:
        engine.dispose()


async def test_verifying_the_owner_queues_one_database_and_the_worker_creates_it(
    app_session: AsyncSession,
    admin_engine: Engine,
    database_urls: DatabaseUrls,
) -> None:
    await _register(app_session)
    mailbox = Mailbox()
    await _deliver(app_session, mailbox)

    def operations() -> list[tuple[str, str]]:
        with admin_engine.connect() as connection:
            rows = connection.execute(text("SELECT kind, state FROM tenant_operation")).all()
        return [(row.kind, row.state) for row in rows]

    # An unverified sign-up costs no database (decision D22).
    assert operations() == []
    assert await _verify(app_session, mailbox.last_token()) is True
    assert operations() == [("provision", "queued")]
    # Verifying again queues nothing more.
    assert await _verify(app_session, mailbox.last_token()) is False
    assert operations() == [("provision", "queued")]

    with admin_engine.connect() as connection:
        tenant_id, key, status = connection.execute(
            text("SELECT id, key, status FROM tenants")
        ).one()
    assert status == "provisioning"

    settings = database_urls.settings()
    databases = Databases.build(settings)
    try:
        assert len(await asyncio.to_thread(provision_waiting, fleet_for(settings), settings)) == 1
        assert operations() == [("provision", "succeeded")]
        assert await asyncio.to_thread(provision_waiting, fleet_for(settings), settings) == []
        with admin_engine.connect() as connection:
            row = connection.execute(
                text("SELECT status, database_name, migration_state FROM tenants")
            ).one()
        assert tuple(row) == ("active", database_name(key), "current")

        # The organization's own database is there, at head, through its own app role.
        async with databases.tenant(tenant_id) as session:
            assert await session.scalar(text("SELECT count(*) FROM tenant_profiles")) == 0
            assert await session.scalar(text("SELECT current_user")) == role_name(key, "app")
    finally:
        await databases.close()
        _drop_provisioned(database_urls.server, key)
