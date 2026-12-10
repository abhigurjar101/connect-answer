"""Composition root for account HTTP routes.

Two kinds of work, on two kinds of database:

- sign-up, verification and invitations from staff happen before an organization has a
  database, so they run on the control plane as the `registration` kind (D34);
- password reset, invitations to join, and `/auth/me` belong to one organization and run on its
  own database (D30). The organization comes from its code (D33) or, for `/auth/me`, from the
  signed-in principal. Signing in itself happens in the BFF (D32).
"""

from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.application.invitations import Invitations
from connect.modules.identity.application.ports import PasswordHasher, UserRepository
from connect.modules.identity.application.registration import (
    AccountPolicy,
    ForgotPassword,
    Register,
    ResendVerification,
    ResetPassword,
    VerifyEmail,
)
from connect.modules.identity.application.services import SignIn, SignInPolicy
from connect.modules.identity.domain.sign_in_settings import SignInSettings, lockout_for
from connect.modules.identity.infrastructure.models import RegistrationEventRow
from connect.modules.identity.infrastructure.pending import SqlPendingRegistrations
from connect.modules.identity.infrastructure.repository import (
    SqlAuthEventLog,
    SqlCredentialStore,
    SqlSessionStore,
    SqlTokenStore,
    SqlUserRepository,
)
from connect.platform.auth.dependencies import get_request_settings, require_trusted_origin
from connect.platform.common.errors import (
    ServiceUnavailableError,
    TenantStateError,
    tenant_not_found,
)
from connect.platform.config.settings import Settings
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.databases import get_databases
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.persistence.sign_in_directory import (
    organizations_for_email as directory_organizations,
)
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls
from connect.platform.tenancy.directory import (
    ACCESSIBLE_STATUSES,
    InvitationDesk,
    OrganizationInvitationDesk,
    OrganizationRegistrar,
)
from connect.platform.tenancy.registry import TenantRecord

RegistrarFactory = Callable[[AsyncSession], OrganizationRegistrar]
# The session is the organization's own; the string is its name, for the preview.
InvitationDeskFactory = Callable[[AsyncSession, str], InvitationDesk]
OrganizationInvitationDeskFactory = Callable[[AsyncSession], OrganizationInvitationDesk]


@dataclass(frozen=True, slots=True)
class IdentityRuntime:
    """Built once per process by the host. The hasher keeps its decoy hash between requests."""

    hasher: PasswordHasher
    policy: SignInPolicy
    registrar: RegistrarFactory
    invitation_desk: InvitationDeskFactory
    organization_invitation_desk: OrganizationInvitationDeskFactory
    account_policy: AccountPolicy = field(default_factory=AccountPolicy)


@dataclass(frozen=True, slots=True)
class AccountHandlers:
    """Control plane: the flows anyone can start before an organization has a database."""

    register: Register
    resend_verification: ResendVerification
    verify_email: VerifyEmail
    organization_invitations: OrganizationInvitationDesk


@dataclass(frozen=True, slots=True)
class OrganizationHandlers:
    """One organization's database: reset, invitations to join, and who someone is."""

    organization: TenantRecord
    forgot_password: ForgotPassword
    reset_password: ResetPassword
    invitations: Invitations
    users: UserRepository
    commit: Callable[[], Awaitable[None]]


def sign_in_policy(settings: Settings) -> SignInPolicy:
    return SignInPolicy(
        max_failures_per_account=settings.login_max_failures,
        max_failures_per_client=settings.login_max_failures * 4,
        window=timedelta(minutes=settings.login_window_minutes),
        session_lifetime=timedelta(hours=settings.session_lifetime_hours),
        idle_timeout=timedelta(minutes=settings.session_idle_minutes),
    )


def build_sign_in(
    session: AsyncSession, runtime: IdentityRuntime, *, policy: SignInPolicy | None = None
) -> SignIn:
    """Signing in to one organization, on its own database (the BFF's login step). `policy`
    is the organization's own, when its sign-in settings change the lockout."""
    return SignIn(
        users=SqlUserRepository(session),
        credentials=SqlCredentialStore(session),
        sessions=SqlSessionStore(session),
        events=SqlAuthEventLog(session),
        hasher=runtime.hasher,
        policy=policy or runtime.policy,
    )


def organization_policy(base: SignInPolicy, settings: SignInSettings | None) -> SignInPolicy:
    """The platform's policy with the organization's lockout count."""
    return replace(
        base,
        max_failures_per_account=lockout_for(settings, base.max_failures_per_account),
        password_max_days=settings.password_max_days if settings is not None else None,
    )


def build_account_handlers(session: AsyncSession, runtime: IdentityRuntime) -> AccountHandlers:
    pending = SqlPendingRegistrations(session)
    events = SqlAuthEventLog(session, row=RegistrationEventRow)
    outbox = SqlOutbox(session)
    organizations = runtime.registrar(session)
    organization_invitations = runtime.organization_invitation_desk(session)
    return AccountHandlers(
        register=Register(
            pending=pending,
            events=events,
            hasher=runtime.hasher,
            organizations=organizations,
            outbox=outbox,
            policy=runtime.account_policy,
            invitations=organization_invitations,
        ),
        resend_verification=ResendVerification(
            pending=pending, events=events, outbox=outbox, policy=runtime.account_policy
        ),
        verify_email=VerifyEmail(pending=pending, events=events, organizations=organizations),
        organization_invitations=organization_invitations,
    )


def build_organization_handlers(
    session: AsyncSession, runtime: IdentityRuntime, organization: TenantRecord
) -> OrganizationHandlers:
    users = SqlUserRepository(session)
    credentials = SqlCredentialStore(session)
    events = SqlAuthEventLog(session)
    outbox = SqlOutbox(session)
    sessions = SqlSessionStore(session)
    return OrganizationHandlers(
        organization=organization,
        forgot_password=ForgotPassword(
            users=users,
            events=events,
            outbox=outbox,
            policy=runtime.account_policy,
            tenant_id=organization.id,
            organization_code=organization.code,
        ),
        reset_password=ResetPassword(
            users=users,
            credentials=credentials,
            tokens=SqlTokenStore(session),
            sessions=sessions,
            events=events,
            hasher=runtime.hasher,
            outbox=outbox,
            tenant_id=organization.id,
        ),
        invitations=Invitations(
            users=users,
            credentials=credentials,
            sessions=sessions,
            events=events,
            hasher=runtime.hasher,
            desk=runtime.invitation_desk(session, organization.name),
        ),
        users=users,
        commit=session.commit,
    )


def get_runtime(request: Request) -> IdentityRuntime:
    runtime = getattr(request.app.state, "identity", None)
    if not isinstance(runtime, IdentityRuntime):
        raise ServiceUnavailableError("sign-in is not configured")
    return runtime


@asynccontextmanager
async def _control_plane(settings: Settings) -> AsyncGenerator[AsyncSession]:
    """The registration kind on the control plane. Commit on success, roll back on error."""
    session = get_sessionmaker(settings)()
    try:
        if not await role_enforces_rls(session):
            raise ServiceUnavailableError("database role bypasses row-level security")
        await apply_session_context(
            session, principal_kind="registration", tenant_id=None, tenant_ids=frozenset()
        )
        yield session
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


async def get_account_handlers(
    runtime: Annotated[IdentityRuntime, Depends(get_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[AccountHandlers]:
    """Runs as the `registration` kind: see `platform/tenancy/context.py`."""
    async with _control_plane(settings) as session:
        yield build_account_handlers(session, runtime)


async def accessible_organization(settings: Settings, code: str) -> TenantRecord:
    """The organization with this code, if people can sign in to it now. One answer for
    unknown, closed and not-yet-ready organizations, so codes cannot be probed."""
    record = await get_databases(settings).registry.by_code(code)
    if not _accessible(record):
        raise tenant_not_found()
    return record


def _accessible(record: TenantRecord) -> bool:
    return record.status == "active" and record.lifecycle_status in ACCESSIBLE_STATUSES


async def accessible_by_id(settings: Settings, tenant_id: UUID) -> TenantRecord | None:
    try:
        record = await get_databases(settings).registry.by_id(tenant_id)
    except TenantStateError:
        return None
    return record if _accessible(record) else None


async def organizations_for_email(settings: Settings, email: str) -> list[TenantRecord]:
    """The open organizations where this email has an account, from the sign-in directory
    (D41). Says nothing about whether a password is right; the organization decides."""
    databases = get_databases(settings)
    found: list[TenantRecord] = []
    for tenant_id in await directory_organizations(databases.control_plane, email):
        record = await accessible_by_id(settings, tenant_id)
        if record is not None:
            found.append(record)
    return sorted(found, key=lambda item: item.name.lower())


@asynccontextmanager
async def organization_session(settings: Settings, tenant_id: UUID) -> AsyncGenerator[AsyncSession]:
    """One organization's database. Commit on success, roll back on error."""
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


@asynccontextmanager
async def organization_handlers(
    runtime: IdentityRuntime, settings: Settings, code: str
) -> AsyncGenerator[OrganizationHandlers]:
    organization = await accessible_organization(settings, code)
    async with organization_session(settings, organization.id) as session:
        yield build_organization_handlers(session, runtime, organization)


def trusted_origin(
    request: Request,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> None:
    require_trusted_origin(request, settings)


def client_key(request: Request) -> str:
    """The caller's address as the server sees it. Forwarded headers are left to the server."""
    return request.client.host if request.client else "unknown"
