"""Sign-up against PostgreSQL: a pending registration in the control plane (D34), the worker's
email handlers, verification (which gives the organization its own database), the owner's
account in that database (D30), password reset there, and cleanup."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, pool, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.hosts.continuous_worker.relay import provision_waiting, seed_waiting_owners
from connect.hosts.migrate.main import fleet_for
from connect.modules.identity.application.commands import RegisterCommand, SignInCommand
from connect.modules.identity.application.registration import (
    AccountPolicy,
    ForgotPassword,
    Register,
    ResetPassword,
    VerifyEmail,
)
from connect.modules.identity.application.services import SignIn, SignInPolicy
from connect.modules.identity.domain.registration import TERMS_VERSION
from connect.modules.identity.infrastructure.handlers import build_account_handlers
from connect.modules.identity.infrastructure.models import RegistrationEventRow
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.pending import SqlPendingRegistrations
from connect.modules.identity.infrastructure.repository import (
    SqlAuthEventLog,
    SqlCredentialStore,
    SqlSessionStore,
    SqlTokenStore,
    SqlUserRepository,
)
from connect.modules.identity.infrastructure.retention import unverified_signups
from connect.modules.tenants.infrastructure.fleet import (
    ROLES,
    database_name,
    new_tenant_key,
    role_name,
)
from connect.modules.tenants.infrastructure.models import TenantRow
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
        return self.sent[-1][2].split("#token=")[1].split()[0].split("&")[0]


async def _registration(session: AsyncSession) -> None:
    await apply_session_context(
        session, principal_kind="registration", tenant_id=None, tenant_ids=frozenset()
    )


async def _register(
    session: AsyncSession, email: str = EMAIL, name: str = "Example Clinic"
) -> None:
    await _registration(session)
    await Register(
        pending=SqlPendingRegistrations(session),
        events=SqlAuthEventLog(session, row=RegistrationEventRow),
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
        pending=SqlPendingRegistrations(session),
        events=SqlAuthEventLog(session, row=RegistrationEventRow),
        organizations=SqlOrganizationRegistrar(session),
    ).execute(token)
    await session.commit()
    return done


def _tenants(admin_engine: Engine) -> list[dict[str, object]]:
    with admin_engine.connect() as connection:
        connection.execute(text("SELECT set_config('app.principal_kind', 'staff', false)"))
        rows = connection.execute(
            text(
                "SELECT name, code, organization_type, lifecycle_status, healthcare_enabled, slug"
                " FROM tenants ORDER BY name"
            )
        ).mappings()
        return [dict(row) for row in rows]


def _pending(admin_engine: Engine) -> list[dict[str, object]]:
    with admin_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT email, verified_at, verify_token_hash FROM pending_registration"
                " ORDER BY created_at"
            )
        ).mappings()
        return [dict(row) for row in rows]


async def test_sign_up_opens_the_organization_and_verification_starts_onboarding(
    app_session: AsyncSession,
    admin_engine: Engine,
) -> None:
    await _register(app_session)
    [tenant] = _tenants(admin_engine)
    assert str(tenant["code"]).startswith("CA-")
    assert tenant["organization_type"] == "clinic"
    assert tenant["lifecycle_status"] == "pending_verification"
    assert tenant["healthcare_enabled"] is True
    assert str(tenant["slug"]).startswith("example-clinic-")
    [pending] = _pending(admin_engine)
    assert pending["email"] == EMAIL and pending["verified_at"] is None

    mailbox = Mailbox()
    assert await _deliver(app_session, mailbox) == ["identity.verification_requested"]
    to, subject, body = mailbox.sent[0]
    assert to == EMAIL
    assert "Verify" in subject
    assert f"{BASE}/verify-email#token=" in body

    assert await _verify(app_session, mailbox.last_token()) is True
    assert _tenants(admin_engine)[0]["lifecycle_status"] == "onboarding"
    assert _pending(admin_engine)[0]["verified_at"] is not None
    assert await _verify(app_session, mailbox.last_token()) is False


async def test_the_stored_token_is_a_hash_and_a_failed_send_stores_nothing(
    app_session: AsyncSession, admin_engine: Engine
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
    assert _pending(admin_engine)[0]["verify_token_hash"] is None

    mailbox = Mailbox()
    later = utcnow() + timedelta(hours=2)
    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    await relay_once(
        app_session, now=later, handlers=build_account_handlers(mailbox, web_base_url=BASE)
    )
    await app_session.commit()
    stored = str(_pending(admin_engine)[0]["verify_token_hash"])
    assert stored != mailbox.last_token()
    assert len(stored) == 64


async def test_the_same_address_may_sign_up_a_second_organization(
    app_session: AsyncSession,
    admin_engine: Engine,
) -> None:
    await _register(app_session)
    await _register(app_session, name="Second Clinic")
    assert [str(item["name"]) for item in _tenants(admin_engine)] == [
        "Example Clinic",
        "Second Clinic",
    ]
    assert [item["email"] for item in _pending(admin_engine)] == [EMAIL, EMAIL]


async def test_the_registration_kind_can_do_only_what_sign_up_needs(
    app_session: AsyncSession,
) -> None:
    now = datetime(2026, 11, 16, tzinfo=UTC)
    tenant_id = new_id()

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
            app_session, principal_kind="registration", tenant_id=tenant_id, tenant_ids=frozenset()
        )

    # It cannot create a tenant that is already active.
    await as_registration()
    app_session.add(tenant("active"))
    with pytest.raises(DBAPIError):
        await app_session.flush()
    await app_session.rollback()

    # It sees no tenants that are not its own.
    await as_registration()
    assert (await app_session.scalars(select(TenantRow.id))).all() == []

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
    # Verify the second sign-up only: its email went out last.
    await _verify(app_session, mailbox.last_token())

    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    stale = await unverified_signups(app_session, created_before=utcnow() + timedelta(minutes=1))
    assert len(stale) == 1
    assert await remove_unverified_organizations(app_session, stale) == 1
    await app_session.commit()

    assert [str(item["name"]) for item in _tenants(admin_engine)] == ["Kept Clinic"]
    assert [item["email"] for item in _pending(admin_engine)] == ["kept@example.test"]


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


async def test_a_verified_owner_gets_a_database_signs_in_and_resets_the_password_there(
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
    assert await _verify(app_session, mailbox.last_token()) is False
    assert operations() == [("provision", "queued")]

    with admin_engine.connect() as connection:
        connection.execute(text("SELECT set_config('app.principal_kind', 'staff', false)"))
        tenant_id, key, code, status = connection.execute(
            text("SELECT id, key, code, status FROM tenants")
        ).one()
    assert status == "provisioning"

    settings = database_urls.settings()
    databases = Databases.build(settings)
    try:
        assert len(await asyncio.to_thread(provision_waiting, fleet_for(settings), settings)) == 1
        assert operations() == [("provision", "succeeded")]
        assert await asyncio.to_thread(provision_waiting, fleet_for(settings), settings) == []
        databases.registry.invalidate(tenant_id=tenant_id)

        # The worker turns the verified sign-up into the owner's account (D34).
        assert await seed_waiting_owners(databases) == 1
        assert await seed_waiting_owners(databases) == 0
        assert _pending(admin_engine) == []

        async with databases.tenant(tenant_id) as session:
            assert await session.scalar(text("SELECT current_user")) == role_name(key, "app")
            assert await session.scalar(text("SELECT role FROM user_role")) == "owner"
            signed_in = await SignIn(
                users=SqlUserRepository(session),
                credentials=SqlCredentialStore(session),
                sessions=SqlSessionStore(session),
                events=SqlAuthEventLog(session),
                hasher=HASHER,
                policy=SignInPolicy(),
            ).execute(SignInCommand(email=EMAIL, password=PASSWORD, client_key="203.0.113.5"))
            assert signed_in.outcome == "signed_in"

            # Forgot password, in this organization (D30, D33).
            await ForgotPassword(
                users=SqlUserRepository(session),
                events=SqlAuthEventLog(session),
                outbox=SqlOutbox(session),
                policy=POLICY,
                tenant_id=tenant_id,
                organization_code=str(code),
            ).execute(email=EMAIL, client_key="203.0.113.5")
            await session.commit()
            delivered = await relay_once(
                session, now=utcnow(), handlers=build_account_handlers(mailbox, web_base_url=BASE)
            )
            await session.commit()
            assert [item["event_type"] for item in delivered] == [
                "identity.password_reset_requested"
            ]
            assert f"{BASE}/reset-password#token=" in mailbox.sent[-1][2]
            assert f"&org={code}" in mailbox.sent[-1][2]

            done = await ResetPassword(
                users=SqlUserRepository(session),
                credentials=SqlCredentialStore(session),
                tokens=SqlTokenStore(session),
                sessions=SqlSessionStore(session),
                events=SqlAuthEventLog(session),
                hasher=HASHER,
                outbox=SqlOutbox(session),
                tenant_id=tenant_id,
            ).execute(mailbox.last_token(), "Brand-New-Pass-7")
            await session.commit()
            assert done is True
            user = await SqlUserRepository(session).get_by_email(EMAIL)
            assert user is not None
            stored = await SqlCredentialStore(session).get_hash(user.id)
            assert stored is not None and HASHER.verify(stored, "Brand-New-Pass-7")
    finally:
        await databases.close()
        _drop_provisioned(database_urls.server, key)
