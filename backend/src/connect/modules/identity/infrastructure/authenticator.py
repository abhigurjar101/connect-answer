"""Resolve a session cookie to a client principal, in its own short transaction."""

from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from connect.modules.identity.application.services import ResolveSession, SignInPolicy
from connect.modules.identity.infrastructure.repository import SqlSessionStore, SqlUserRepository
from connect.platform.auth.principal import Principal
from connect.platform.tenancy.directory import ACCESSIBLE_STATUSES, MembershipDirectory

DirectoryFactory = Callable[[Session], MembershipDirectory]


class SqlSessionAuthenticator:
    """The tenant list is read on every request, so a removed membership or a suspended
    tenant ends access at once."""

    def __init__(
        self,
        sessions: sessionmaker[Session],
        *,
        policy: SignInPolicy,
        directory: DirectoryFactory,
    ) -> None:
        self._sessions = sessions
        self._policy = policy
        self._directory = directory

    def authenticate(self, token: str) -> Principal | None:
        with self._sessions.begin() as session:
            resolved = ResolveSession(
                users=SqlUserRepository(session),
                sessions=SqlSessionStore(session),
                policy=self._policy,
            ).execute(token)
            if resolved is None:
                return None
            tenants = self._directory(session).tenants_for(resolved.user.id)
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
