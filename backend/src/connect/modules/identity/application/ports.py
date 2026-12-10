"""What the account use cases need from storage and hashing."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from connect.modules.identity.domain.passkey import NewCredential, Passkey
from connect.modules.identity.domain.registration import PendingRegistration
from connect.modules.identity.domain.session import UserSession
from connect.modules.identity.domain.token import TokenPurpose, UserToken
from connect.modules.identity.domain.user import User


class UserRepository(Protocol):
    async def add(self, user: User) -> None: ...

    async def get(self, user_id: UUID) -> User | None: ...

    async def get_by_email(self, email: str) -> User | None: ...

    async def mark_verified(self, user_id: UUID, *, now: datetime) -> None: ...

    async def rename(self, user_id: UUID, full_name: str, *, now: datetime) -> None: ...


class TokenStore(Protocol):
    async def add(self, token: UserToken, *, token_hash: str) -> None: ...

    async def get_by_hash(self, token_hash: str) -> UserToken | None: ...

    async def mark_used(self, token_id: UUID, *, now: datetime) -> None: ...

    async def retire_open(self, user_id: UUID, purpose: TokenPurpose, *, now: datetime) -> None:
        """Make earlier unused tokens of this purpose unusable, so only the newest link works."""
        ...


class CredentialStore(Protocol):
    async def get_hash(self, user_id: UUID) -> str | None: ...

    async def set_hash(
        self, user_id: UUID, password_hash: str, *, now: datetime, changed: bool = True
    ) -> None:
        """`changed` is False when the same password is only stored again (a rehash), so
        its age for password expiry does not start again."""
        ...

    async def changed_at(self, user_id: UUID) -> datetime | None:
        """When the person last chose this password; None when unknown."""
        ...


class SessionStore(Protocol):
    async def add(
        self,
        session: UserSession,
        *,
        token_hash: str,
        user_agent: str,
        client_hash: str,
    ) -> None: ...

    async def get_by_token_hash(self, token_hash: str) -> UserSession | None: ...

    async def touch(self, session_id: UUID, *, now: datetime) -> None: ...

    async def revoke(self, session_id: UUID, *, now: datetime) -> None: ...

    async def revoke_all(self, user_id: UUID, *, now: datetime) -> int: ...

    async def purge_ended_before(self, cutoff: datetime) -> int: ...


class AuthEventLog(Protocol):
    async def record(
        self,
        *,
        event_type: str,
        user_id: UUID | None,
        subject_hash: str,
        client_hash: str,
        occurred_at: datetime,
    ) -> None: ...

    async def count_since(
        self,
        *,
        event_type: str,
        since: datetime,
        subject_hash: str | None = None,
        client_hash: str | None = None,
    ) -> int: ...

    async def latest(self, *, event_type: str, subject_hash: str) -> datetime | None:
        """When this kind of event last happened for this email, if ever."""
        ...


@dataclass(frozen=True, slots=True)
class TotpFactor:
    id: UUID
    user_id: UUID
    secret: bytes
    confirmed: bool
    last_step: int | None


class MfaStore(Protocol):
    """A person's second factors, in the organization's own database (t_0006)."""

    async def totp(self, user_id: UUID, *, confirmed: bool) -> TotpFactor | None:
        """The confirmed authenticator, or the newest one waiting for its first code."""
        ...

    async def add_totp(
        self, factor_id: UUID, user_id: UUID, secret: bytes, *, now: datetime
    ) -> None:
        """A new authenticator waiting for its first code. Earlier waiting ones are dropped."""
        ...

    async def confirm_totp(self, factor_id: UUID, *, step: int, now: datetime) -> None: ...

    async def use_step(self, factor_id: UUID, *, step: int, now: datetime) -> bool:
        """Record a code's step. False when that step, or a later one, was already used."""
        ...

    async def remove(self, user_id: UUID) -> None:
        """Remove every factor and recovery code the person has."""
        ...

    async def replace_recovery_codes(
        self, user_id: UUID, code_hashes: list[str], *, now: datetime
    ) -> None: ...

    async def use_recovery_code(self, user_id: UUID, code_hash: str, *, now: datetime) -> bool:
        """Mark one unused code used. False when there is no such unused code."""
        ...

    async def recovery_codes_left(self, user_id: UUID) -> int: ...


class PasskeyStore(Protocol):
    """A person's passkeys, in the organization's own database (t_0007)."""

    async def for_user(self, user_id: UUID) -> list[Passkey]: ...

    async def by_credential(self, credential_id: bytes) -> Passkey | None: ...

    async def add(self, passkey: Passkey) -> bool:
        """False when that device key is already registered."""
        ...

    async def used(self, passkey_id: UUID, *, sign_count: int, now: datetime) -> None: ...

    async def remove(self, user_id: UUID, passkey_id: UUID) -> bool: ...

    async def keep_challenge(
        self, user_id: UUID, challenge: bytes, *, expires_at: datetime
    ) -> None:
        """The challenge for one new passkey. Earlier ones for this person are dropped."""
        ...

    async def take_challenge(self, user_id: UUID, *, now: datetime) -> bytes | None:
        """The waiting challenge, removed so it works once; None when there is none left."""
        ...


class PasskeyVerifier(Protocol):
    """WebAuthn checks for one relying party (our sign-in domain and web origins). Raises
    `ValidationError` for anything that does not check out."""

    def creation_options(
        self,
        *,
        user_handle: bytes,
        user_name: str,
        display_name: str,
        challenge: bytes,
        exclude: list[bytes],
    ) -> dict[str, Any]: ...

    def verify_creation(self, credential: dict[str, Any], *, challenge: bytes) -> NewCredential: ...

    def request_options(self, *, challenge: bytes) -> dict[str, Any]: ...

    def credential_id(self, credential: dict[str, Any]) -> bytes:
        """The device key an assertion names, before it is checked."""
        ...

    def verify_assertion(
        self,
        credential: dict[str, Any],
        *,
        challenge: bytes,
        public_key: bytes,
        sign_count: int,
        user_handle: bytes,
    ) -> int:
        """Check the signature; returns the device's new counter."""
        ...


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str: ...

    def verify(self, password_hash: str, password: str) -> bool: ...

    def needs_rehash(self, password_hash: str) -> bool: ...

    def burn(self, password: str) -> None:
        """Spend the time of one verify, so an unknown email answers no faster."""
        ...


class PendingRegistrations(Protocol):
    """Control plane: sign-ups waiting for their organization's database (D34)."""

    async def add(self, pending: PendingRegistration) -> None: ...

    async def get(self, pending_id: UUID) -> PendingRegistration | None: ...

    async def for_tenant(self, tenant_id: UUID) -> PendingRegistration | None: ...

    async def unverified_for_email(self, email: str) -> list[PendingRegistration]: ...

    async def by_token_hash(self, token_hash: str) -> PendingRegistration | None: ...

    async def set_token(self, pending_id: UUID, token_hash: str, *, expires_at: datetime) -> None:
        """Replace the verification token: only the newest link works."""
        ...

    async def mark_verified(self, pending_id: UUID, *, now: datetime) -> None: ...

    async def delete(self, pending_id: UUID) -> None: ...

    async def expired_unverified(
        self, *, created_before: datetime
    ) -> list[PendingRegistration]: ...
