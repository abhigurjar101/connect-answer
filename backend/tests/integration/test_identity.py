"""Accounts against PostgreSQL: storage, sign-in, and the membership directory."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from connect.modules.identity.application.commands import SignInCommand
from connect.modules.identity.application.services import SignIn, SignInPolicy, SignOut
from connect.modules.identity.domain.user import User
from connect.modules.identity.infrastructure.authenticator import SqlSessionAuthenticator
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.repository import (
    SqlAuthEventLog,
    SqlCredentialStore,
    SqlSessionStore,
    SqlUserRepository,
)
from connect.modules.identity.infrastructure.retention import purge_ended_sessions
from connect.modules.tenants.infrastructure.directory import SqlMembershipDirectory
from connect.platform.common.errors import ConflictError
from connect.platform.common.ids import new_id

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
PASSWORD = "correct horse battery"
POLICY = SignInPolicy()
HASHER = Argon2PasswordHasher()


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


def _add_user(session: Session, email: str = "owner@example.test") -> User:
    user = _user(email)
    SqlUserRepository(session).add(user)
    SqlCredentialStore(session).set_hash(user.id, HASHER.hash(PASSWORD), now=NOW)
    return user


def _sign_in(session: Session, password: str = PASSWORD) -> str:
    result = SignIn(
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


def _tenant_with_member(admin_engine: Engine, user: User, slug: str) -> None:
    tenant_id = new_id()
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at, updated_at)"
                " VALUES (:id, :name, :slug, false, :now, :now)"
            ),
            {"id": tenant_id, "name": slug.title(), "slug": slug, "now": NOW},
        )
        connection.execute(
            text(
                "INSERT INTO tenant_memberships (id, tenant_id, user_id, role, created_at)"
                " VALUES (:id, :tenant_id, :user_id, 'owner', :now)"
            ),
            {"id": new_id(), "tenant_id": tenant_id, "user_id": user.id, "now": NOW},
        )


def test_a_duplicate_email_is_a_conflict(app_session: Session) -> None:
    _add_user(app_session)
    with pytest.raises(ConflictError):
        SqlUserRepository(app_session).add(_user())


def test_sign_in_stores_a_session_and_counts_failures(app_session: Session) -> None:
    _add_user(app_session)
    assert _sign_in(app_session, password="wrong") == "invalid"
    token = _sign_in(app_session)
    assert len(token) >= 40
    stored = app_session.execute(text("SELECT token_hash FROM user_sessions")).scalar_one()
    assert stored != token
    for _ in range(4):
        _sign_in(app_session, password="wrong")
    assert _sign_in(app_session) == "throttled"


def test_the_authenticator_builds_a_principal_with_only_the_persons_tenants(
    app_session: Session,
    app_engine: Engine,
    admin_engine: Engine,
) -> None:
    mine = _add_user(app_session)
    theirs = _add_user(app_session, "other@example.test")
    token = _sign_in(app_session)
    app_session.commit()
    _tenant_with_member(admin_engine, mine, "mine")
    _tenant_with_member(admin_engine, theirs, "theirs")

    authenticator = SqlSessionAuthenticator(
        sessionmaker(bind=app_engine), policy=POLICY, directory=SqlMembershipDirectory
    )
    principal = authenticator.authenticate(token)
    assert principal is not None
    assert principal.kind == "client"
    assert principal.user_id == mine.id
    assert len(principal.tenant_ids) == 1
    assert [item.slug for item in SqlMembershipDirectory(app_session).tenants_for(mine.id)] == [
        "mine"
    ]

    SignOut(sessions=SqlSessionStore(app_session), events=SqlAuthEventLog(app_session)).execute(
        token
    )
    app_session.commit()
    assert authenticator.authenticate(token) is None
    assert authenticator.authenticate("not-a-token") is None


def test_ended_sessions_are_purged(app_session: Session) -> None:
    _add_user(app_session)
    _sign_in(app_session)
    assert purge_ended_sessions(app_session, ended_before=datetime.now(UTC)) == 0
    future = datetime.now(UTC) + POLICY.session_lifetime + timedelta(days=1)
    assert purge_ended_sessions(app_session, ended_before=future) == 1
