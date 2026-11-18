"""What the account use cases need from storage and hashing."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.identity.domain.session import UserSession
from connect.modules.identity.domain.token import TokenPurpose, UserToken
from connect.modules.identity.domain.user import User


class UserRepository(Protocol):
    def add(self, user: User) -> None: ...

    def get(self, user_id: UUID) -> User | None: ...

    def get_by_email(self, email: str) -> User | None: ...

    def mark_verified(self, user_id: UUID, *, now: datetime) -> None: ...

    def rename(self, user_id: UUID, full_name: str, *, now: datetime) -> None: ...


class TokenStore(Protocol):
    def add(self, token: UserToken, *, token_hash: str) -> None: ...

    def get_by_hash(self, token_hash: str) -> UserToken | None: ...

    def mark_used(self, token_id: UUID, *, now: datetime) -> None: ...

    def retire_open(self, user_id: UUID, purpose: TokenPurpose, *, now: datetime) -> None:
        """Make earlier unused tokens of this purpose unusable, so only the newest link works."""
        ...


class CredentialStore(Protocol):
    def get_hash(self, user_id: UUID) -> str | None: ...

    def set_hash(self, user_id: UUID, password_hash: str, *, now: datetime) -> None: ...


class SessionStore(Protocol):
    def add(
        self,
        session: UserSession,
        *,
        token_hash: str,
        user_agent: str,
        client_hash: str,
    ) -> None: ...

    def get_by_token_hash(self, token_hash: str) -> UserSession | None: ...

    def touch(self, session_id: UUID, *, now: datetime) -> None: ...

    def revoke(self, session_id: UUID, *, now: datetime) -> None: ...

    def revoke_all(self, user_id: UUID, *, now: datetime) -> int: ...

    def purge_ended_before(self, cutoff: datetime) -> int: ...


class AuthEventLog(Protocol):
    def record(
        self,
        *,
        event_type: str,
        user_id: UUID | None,
        subject_hash: str,
        client_hash: str,
        occurred_at: datetime,
    ) -> None: ...

    def count_since(
        self,
        *,
        event_type: str,
        since: datetime,
        subject_hash: str | None = None,
        client_hash: str | None = None,
    ) -> int: ...

    def latest(self, *, event_type: str, subject_hash: str) -> datetime | None:
        """When this kind of event last happened for this email, if ever."""
        ...


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str: ...

    def verify(self, password_hash: str, password: str) -> bool: ...

    def needs_rehash(self, password_hash: str) -> bool: ...

    def burn(self, password: str) -> None:
        """Spend the time of one verify, so an unknown email answers no faster."""
        ...
