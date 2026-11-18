"""Composition root for account HTTP routes."""

from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.application.invitations import Invitations
from connect.modules.identity.application.ports import PasswordHasher, UserRepository
from connect.modules.identity.application.registration import (
    AccountPolicy,
    Register,
    RequestAccountEmail,
    ResetPassword,
    VerifyEmail,
)
from connect.modules.identity.application.services import (
    ResolveSession,
    SignIn,
    SignInPolicy,
    SignOut,
)
from connect.modules.identity.infrastructure.authenticator import DirectoryFactory
from connect.modules.identity.infrastructure.repository import (
    SqlAuthEventLog,
    SqlCredentialStore,
    SqlSessionStore,
    SqlTokenStore,
    SqlUserRepository,
)
from connect.platform.auth.dependencies import get_request_settings, require_trusted_origin
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.tenancy.context import SessionKind, apply_session_context, role_enforces_rls
from connect.platform.tenancy.directory import (
    InvitationDesk,
    MembershipDirectory,
    OrganizationInvitationDesk,
    OrganizationRegistrar,
)

RegistrarFactory = Callable[[AsyncSession], OrganizationRegistrar]
InvitationDeskFactory = Callable[[AsyncSession], InvitationDesk]
OrganizationInvitationDeskFactory = Callable[[AsyncSession], OrganizationInvitationDesk]


@dataclass(frozen=True, slots=True)
class IdentityRuntime:
    """Built once per process by the host. The hasher keeps its decoy hash between requests."""

    hasher: PasswordHasher
    policy: SignInPolicy
    directory: DirectoryFactory
    registrar: RegistrarFactory
    invitation_desk: InvitationDeskFactory
    organization_invitation_desk: OrganizationInvitationDeskFactory
    account_policy: AccountPolicy = field(default_factory=AccountPolicy)


@dataclass(frozen=True, slots=True)
class IdentityHandlers:
    sign_in: SignIn
    resolve: ResolveSession
    sign_out: SignOut
    directory: MembershipDirectory
    commit: Callable[[], Awaitable[None]]
    users: UserRepository


@dataclass(frozen=True, slots=True)
class AccountHandlers:
    """The flows anyone can start without signing in."""

    register: Register
    request_email: RequestAccountEmail
    verify_email: VerifyEmail
    reset_password: ResetPassword
    invitations: Invitations
    organization_invitations: OrganizationInvitationDesk


def sign_in_policy(settings: Settings) -> SignInPolicy:
    return SignInPolicy(
        max_failures_per_account=settings.login_max_failures,
        max_failures_per_client=settings.login_max_failures * 4,
        window=timedelta(minutes=settings.login_window_minutes),
        session_lifetime=timedelta(hours=settings.session_lifetime_hours),
        idle_timeout=timedelta(minutes=settings.session_idle_minutes),
    )


def build_handlers(session: AsyncSession, runtime: IdentityRuntime) -> IdentityHandlers:
    users = SqlUserRepository(session)
    sessions = SqlSessionStore(session)
    events = SqlAuthEventLog(session)
    return IdentityHandlers(
        sign_in=SignIn(
            users=users,
            credentials=SqlCredentialStore(session),
            sessions=sessions,
            events=events,
            hasher=runtime.hasher,
            policy=runtime.policy,
        ),
        resolve=ResolveSession(users=users, sessions=sessions, policy=runtime.policy),
        sign_out=SignOut(sessions=sessions, events=events),
        directory=runtime.directory(session),
        commit=session.commit,
        users=users,
    )


def build_account_handlers(session: AsyncSession, runtime: IdentityRuntime) -> AccountHandlers:
    users = SqlUserRepository(session)
    credentials = SqlCredentialStore(session)
    tokens = SqlTokenStore(session)
    events = SqlAuthEventLog(session)
    outbox = SqlOutbox(session)
    organizations = runtime.registrar(session)
    organization_invitations = runtime.organization_invitation_desk(session)
    return AccountHandlers(
        register=Register(
            users=users,
            credentials=credentials,
            events=events,
            hasher=runtime.hasher,
            organizations=organizations,
            outbox=outbox,
            policy=runtime.account_policy,
            invitations=organization_invitations,
        ),
        request_email=RequestAccountEmail(
            users=users, events=events, outbox=outbox, policy=runtime.account_policy
        ),
        verify_email=VerifyEmail(
            users=users, tokens=tokens, events=events, organizations=organizations
        ),
        reset_password=ResetPassword(
            users=users,
            credentials=credentials,
            tokens=tokens,
            sessions=SqlSessionStore(session),
            events=events,
            hasher=runtime.hasher,
            outbox=outbox,
        ),
        invitations=Invitations(
            users=users,
            credentials=credentials,
            sessions=SqlSessionStore(session),
            events=events,
            hasher=runtime.hasher,
            desk=runtime.invitation_desk(session),
            organizations=organizations,
        ),
        organization_invitations=organization_invitations,
    )


def get_runtime(request: Request) -> IdentityRuntime:
    runtime = getattr(request.app.state, "identity", None)
    if not isinstance(runtime, IdentityRuntime):
        raise ServiceUnavailableError("sign-in is not configured")
    return runtime


@asynccontextmanager
async def _session(settings: Settings, kind: SessionKind) -> AsyncGenerator[AsyncSession]:
    """Commit when the request succeeds, roll back when it raises."""
    session = get_sessionmaker(settings)()
    try:
        if not await role_enforces_rls(session):
            raise ServiceUnavailableError("database role bypasses row-level security")
        await apply_session_context(
            session, principal_kind=kind, tenant_id=None, tenant_ids=frozenset()
        )
        yield session
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


async def get_handlers(
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[IdentityHandlers]:
    async with _session(settings, "client") as session:
        yield build_handlers(session, runtime)


async def get_account_handlers(
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[AccountHandlers]:
    """Runs as the `registration` kind: see `platform/tenancy/context.py`."""
    async with _session(settings, "registration") as session:
        yield build_account_handlers(session, runtime)


def trusted_origin(
    request: Request,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> None:
    require_trusted_origin(request, settings)


def client_key(request: Request) -> str:
    """The caller's address as the server sees it. Forwarded headers are left to the server."""
    return request.client.host if request.client else "unknown"
