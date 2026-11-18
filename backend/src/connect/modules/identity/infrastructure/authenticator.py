"""Resolve a session cookie to a client principal, in its own short transaction."""

from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from connect.modules.identity.application.services import ResolveSession, SignInPolicy
from connect.modules.identity.infrastructure.repository import SqlSessionStore, SqlUserRepository
from connect.platform.auth.principal import Principal
from connect.platform.tenancy.directory import ACCESSIBLE_STATUSES, MembershipDirectory

DirectoryFactory = Callable[[AsyncSession], MembershipDirectory]


class SqlSessionAuthenticator:
    """The tenant list is read on every request, so a removed membership or a suspended
    tenant ends access at once."""

    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        policy: SignInPolicy,
        directory: DirectoryFactory,
    ) -> None:
        self._sessions = sessions
        self._policy = policy
        self._directory = directory

    async def authenticate(self, token: str) -> Principal | None:
        async with self._sessions.begin() as session:
            resolved = await ResolveSession(
                users=SqlUserRepository(session),
                sessions=SqlSessionStore(session),
                policy=self._policy,
            ).execute(token)
            if resolved is None:
                return None
            tenants = await self._directory(session).tenants_for(resolved.user.id)
            return Principal(
                user_id=resolved.user.id,
                email=resolved.user.email,
                kind="client",
                tenant_ids=frozenset(
                    item.tenant_id
                    for item in tenants
                    if item.lifecycle_status in ACCESSIBLE_STATUSES
                ),
            )
