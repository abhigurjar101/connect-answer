"""Accounts against PostgreSQL, in each organization's own database (D30): storage, sign-in,
and turning a platform token into a principal."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.application.commands import SignInCommand
from connect.modules.identity.application.services import SignIn, SignInPolicy
from connect.modules.identity.domain.user import User
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.repository import (
    SqlAuthEventLog,
    SqlCredentialStore,
    SqlSessionStore,
    SqlUserRepository,
)
from connect.modules.identity.infrastructure.retention import purge_ended_sessions
from connect.modules.identity.infrastructure.token_resolver import SqlTokenPrincipalResolver
from connect.platform.auth.hydra import TokenClaims
from connect.platform.common.errors import ConflictError
from connect.platform.common.ids import new_id
from connect.platform.persistence.databases import Databases
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
PASSWORD = "correct horse battery"
POLICY = SignInPolicy()
HASHER = Argon2PasswordHasher()
MINE = UUID("11111111-1111-4111-8111-111111111111")
THEIRS = UUID("22222222-2222-4222-8222-222222222222")


def _organizations(admin_engine: Engine, tenant_dbs: TenantDatabases) -> dict[UUID, str]:
    with admin_engine.begin() as connection:
        for tenant_id, slug in ((MINE, "mine"), (THEIRS, "theirs")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, false, :now, :now, 'business', 'onboarding')"
                ),
                {"id": tenant_id, "name": slug.title(), "slug": slug, "now": NOW},
            )
    tenant_dbs.provision_all()
    with admin_engine.connect() as connection:
        connection.execute(text("SELECT set_config('app.principal_kind', 'staff', false)"))
        rows = connection.execute(text("SELECT id, key FROM tenants")).all()
    return {row.id: str(row.key) for row in rows}


def _user(email: str = "owner@example.test") -> User:
    return User(
        id=new_id(),
        email=email,
        full_name="Sam Owner",
        phone="",
        status="active",
        email_verified_at=NOW,
        created_at=NOW,
        updated_at=NOW,
    )


async def _add_user(
    session: AsyncSession, tenant_id: UUID, email: str = "owner@example.test", role: str = "owner"
) -> User:
    user = _user(email)
    await SqlUserRepository(session).add(user)
    await SqlCredentialStore(session).set_hash(user.id, HASHER.hash(PASSWORD), now=NOW)
    await session.execute(
        text(
            "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
            " VALUES (:id, :tenant, :user, :role, :now)"
        ),
        {"id": new_id(), "tenant": tenant_id, "user": user.id, "role": role, "now": NOW},
    )
    return user


async def _sign_in(session: AsyncSession, password: str = PASSWORD) -> str:
    result = await SignIn(
        users=SqlUserRepository(session),
        credentials=SqlCredentialStore(session),
        sessions=SqlSessionStore(session),
        events=SqlAuthEventLog(session),
        hasher=HASHER,
        policy=POLICY,
    ).execute(
        SignInCommand(email="owner@example.test", password=password, client_key="203.0.113.5")
    )
    return result.token if result.outcome == "signed_in" else result.outcome


def _claims(user_id: UUID, tenant_key: str) -> TokenClaims:
    return TokenClaims(
        user_id=user_id, tenant_key=tenant_key, session_id="", acr="", amr=("pwd",), auth_time=0
    )


async def test_a_duplicate_email_is_a_conflict_within_one_organization(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _organizations(admin_engine, tenant_dbs)
    async with tenant_dbs.session(MINE) as session:
        await _add_user(session, MINE)
        with pytest.raises(ConflictError):
            await SqlUserRepository(session).add(_user())
    # The same address in another organization is another account (D30).
    async with tenant_dbs.session(THEIRS) as session:
        await _add_user(session, THEIRS)
        await session.commit()


async def test_sign_in_stores_a_session_and_counts_failures(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _organizations(admin_engine, tenant_dbs)
    async with tenant_dbs.session(MINE) as session:
        await _add_user(session, MINE)
        assert await _sign_in(session, password="wrong") == "invalid"
        token = await _sign_in(session)
        assert len(token) >= 40
        stored = (await session.execute(text("SELECT token_hash FROM user_session"))).scalar_one()
        assert stored != token
        for _ in range(4):
            await _sign_in(session, password="wrong")
        assert await _sign_in(session) == "throttled"


async def test_a_token_reaches_only_its_own_organization_and_needs_a_role(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> None:
    keys = _organizations(admin_engine, tenant_dbs)
    async with tenant_dbs.session(MINE) as session:
        mine = await _add_user(session, MINE)
        await session.commit()
    async with tenant_dbs.session(THEIRS) as session:
        theirs = await _add_user(session, THEIRS)
        await session.commit()
    databases = Databases.build(database_urls.settings())
    try:
        resolver = SqlTokenPrincipalResolver(databases)
        principal = await resolver.resolve(_claims(mine.id, keys[MINE]))
        assert principal is not None
        assert (principal.kind, principal.user_id, principal.tenant_ids) == (
            "client",
            mine.id,
            frozenset({MINE}),
        )
        # A person of one organization presenting a token for another gets nothing.
        assert await resolver.resolve(_claims(theirs.id, keys[MINE])) is None
        assert await resolver.resolve(_claims(mine.id, "tnosuchkey")) is None
        # No role, or a disabled account: no access.
        async with tenant_dbs.session(MINE, admin=True) as session:
            await session.execute(text("DELETE FROM user_role WHERE user_id = :u"), {"u": mine.id})
            await session.commit()
        assert await resolver.resolve(_claims(mine.id, keys[MINE])) is None
    finally:
        await databases.close()


async def test_ended_sessions_are_purged(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _organizations(admin_engine, tenant_dbs)
    async with tenant_dbs.session(MINE) as session:
        await _add_user(session, MINE)
        await _sign_in(session)
        assert await purge_ended_sessions(session, ended_before=datetime.now(UTC)) == 0
        future = datetime.now(UTC) + POLICY.session_lifetime + timedelta(days=1)
        assert await purge_ended_sessions(session, ended_before=future) == 1
