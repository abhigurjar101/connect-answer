"""SQL storage for accounts, sessions, and sign-in events."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.domain.session import UserSession
from connect.modules.identity.domain.token import TokenPurpose, UserToken
from connect.modules.identity.domain.user import User, UserStatus
from connect.modules.identity.infrastructure.models import (
    AuthEventRow,
    CredentialRow,
    RegistrationEventRow,
    SessionRow,
    TokenRow,
    UserRow,
)
from connect.platform.cache import SESSION, note_change
from connect.platform.common.errors import ConflictError
from connect.platform.common.ids import new_id
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.persistence.sign_in_directory import note_email
from connect.platform.security.field_crypto import place


def _status(value: str) -> UserStatus:
    return "disabled" if value == "disabled" else "active"


def _phone_place(user_id: UUID) -> bytes:
    return place("app_user", "phone", user_id)


def to_user(row: UserRow, *, phone: str) -> User:
    return User(
        id=row.id,
        email=row.email,
        full_name=row.full_name,
        phone=phone,
        status=_status(row.status),
        email_verified_at=row.email_verified_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        terms_version=row.terms_version,
        terms_accepted_at=row.terms_accepted_at,
    )


def to_token(row: TokenRow) -> UserToken:
    purpose: TokenPurpose = "reset_password" if row.purpose == "reset_password" else "verify_email"
    return UserToken(
        id=row.id,
        user_id=row.user_id,
        purpose=purpose,
        created_at=row.created_at,
        expires_at=row.expires_at,
        used_at=row.used_at,
    )


def to_session(row: SessionRow) -> UserSession:
    return UserSession(
        id=row.id,
        user_id=row.user_id,
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
    )


def _rowcount(result: object) -> int:
    count = getattr(result, "rowcount", 0)
    return count if isinstance(count, int) else 0


class SqlUserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _user(self, row: UserRow) -> User:
        # Sealed when saved since D38; older rows still hold the plaintext until sealed.
        phone = row.phone
        if row.phone_sealed is not None:
            cipher = await field_cipher(self._session)
            phone = cipher.open(row.phone_sealed, _phone_place(row.id))
        return to_user(row, phone=phone)

    async def _sealed_phone(self, user_id: UUID, phone: str) -> bytes | None:
        if not phone:
            return None
        cipher = await field_cipher(self._session)
        return cipher.seal(phone, _phone_place(user_id))

    async def add(self, user: User) -> None:
        self._session.add(
            UserRow(
                id=user.id,
                email=user.email,
                full_name=user.full_name,
                phone="",
                phone_sealed=await self._sealed_phone(user.id, user.phone),
                status=user.status,
                email_verified_at=user.email_verified_at,
                created_at=user.created_at,
                updated_at=user.updated_at,
                terms_version=user.terms_version,
                terms_accepted_at=user.terms_accepted_at,
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError("an account with this email already exists") from exc
        # So sign-in can find this organization from the email alone (D41).
        note_email(self._session, user.email)

    async def get(self, user_id: UUID) -> User | None:
        row = await self._session.get(UserRow, user_id)
        return None if row is None else await self._user(row)

    async def get_by_email(self, email: str) -> User | None:
        row = await self._session.scalar(select(UserRow).where(UserRow.email == email))
        return None if row is None else await self._user(row)

    async def seal_phone(self, user_id: UUID) -> bool:
        """Seal a number still stored in plaintext. False when there is nothing to seal."""
        row = await self._session.get(UserRow, user_id)
        if row is None or not row.phone:
            return False
        row.phone_sealed = await self._sealed_phone(row.id, row.phone)
        row.phone = ""
        await self._session.flush()
        return True

    async def mark_verified(self, user_id: UUID, *, now: datetime) -> None:
        await self._session.execute(
            update(UserRow)
            .where(UserRow.id == user_id, UserRow.email_verified_at.is_(None))
            .values(email_verified_at=now, updated_at=now)
        )

    async def rename(self, user_id: UUID, full_name: str, *, now: datetime) -> None:
        await self._session.execute(
            update(UserRow).where(UserRow.id == user_id).values(full_name=full_name, updated_at=now)
        )
        note_change(self._session, SESSION, str(user_id))

    async def unverified_created_before(self, cutoff: datetime) -> list[UUID]:
        return list(
            await self._session.scalars(
                select(UserRow.id).where(
                    UserRow.email_verified_at.is_(None), UserRow.created_at < cutoff
                )
            )
        )

    async def delete_many(self, user_ids: list[UUID]) -> int:
        """Credentials, sessions, and tokens go with the user through the foreign keys."""
        if not user_ids:
            return 0
        return _rowcount(
            await self._session.execute(delete(UserRow).where(UserRow.id.in_(user_ids)))
        )


class SqlTokenStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, token: UserToken, *, token_hash: str) -> None:
        self._session.add(
            TokenRow(
                id=token.id,
                user_id=token.user_id,
                purpose=token.purpose,
                token_hash=token_hash,
                created_at=token.created_at,
                expires_at=token.expires_at,
                used_at=token.used_at,
            )
        )
        await self._session.flush()

    async def get_by_hash(self, token_hash: str) -> UserToken | None:
        row = await self._session.scalar(select(TokenRow).where(TokenRow.token_hash == token_hash))
        return None if row is None else to_token(row)

    async def mark_used(self, token_id: UUID, *, now: datetime) -> None:
        await self._session.execute(
            update(TokenRow)
            .where(TokenRow.id == token_id, TokenRow.used_at.is_(None))
            .values(used_at=now)
        )

    async def retire_open(self, user_id: UUID, purpose: TokenPurpose, *, now: datetime) -> None:
        await self._session.execute(
            update(TokenRow)
            .where(
                TokenRow.user_id == user_id,
                TokenRow.purpose == purpose,
                TokenRow.used_at.is_(None),
            )
            .values(used_at=now)
        )

    async def purge_expired_before(self, cutoff: datetime) -> int:
        return _rowcount(
            await self._session.execute(delete(TokenRow).where(TokenRow.expires_at < cutoff))
        )


class SqlCredentialStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_hash(self, user_id: UUID) -> str | None:
        return await self._session.scalar(
            select(CredentialRow.password_hash).where(CredentialRow.user_id == user_id)
        )

    async def set_hash(
        self, user_id: UUID, password_hash: str, *, now: datetime, changed: bool = True
    ) -> None:
        row = await self._session.get(CredentialRow, user_id)
        if row is None:
            self._session.add(
                CredentialRow(
                    user_id=user_id,
                    password_hash=password_hash,
                    updated_at=now,
                    password_changed_at=now,
                )
            )
        else:
            row.password_hash = password_hash
            row.updated_at = now
            if changed:
                row.password_changed_at = now
        await self._session.flush()

    async def changed_at(self, user_id: UUID) -> datetime | None:
        row = await self._session.get(CredentialRow, user_id)
        if row is None:
            return None
        return row.password_changed_at or row.updated_at


class SqlSessionStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self,
        session: UserSession,
        *,
        token_hash: str,
        user_agent: str,
        client_hash: str,
    ) -> None:
        self._session.add(
            SessionRow(
                id=session.id,
                user_id=session.user_id,
                token_hash=token_hash,
                created_at=session.created_at,
                last_seen_at=session.last_seen_at,
                expires_at=session.expires_at,
                revoked_at=session.revoked_at,
                user_agent=user_agent,
                client_hash=client_hash,
            )
        )
        await self._session.flush()

    async def get_by_token_hash(self, token_hash: str) -> UserSession | None:
        row = await self._session.scalar(
            select(SessionRow).where(SessionRow.token_hash == token_hash)
        )
        return None if row is None else to_session(row)

    async def touch(self, session_id: UUID, *, now: datetime) -> None:
        await self._session.execute(
            update(SessionRow).where(SessionRow.id == session_id).values(last_seen_at=now)
        )

    async def revoke(self, session_id: UUID, *, now: datetime) -> None:
        await self._session.execute(
            update(SessionRow)
            .where(SessionRow.id == session_id, SessionRow.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    async def revoke_all(self, user_id: UUID, *, now: datetime) -> int:
        return _rowcount(
            await self._session.execute(
                update(SessionRow)
                .where(SessionRow.user_id == user_id, SessionRow.revoked_at.is_(None))
                .values(revoked_at=now)
            )
        )

    async def purge_ended_before(self, cutoff: datetime) -> int:
        return _rowcount(
            await self._session.execute(
                delete(SessionRow).where(
                    or_(SessionRow.expires_at < cutoff, SessionRow.revoked_at < cutoff)
                )
            )
        )


class SqlAuthEventLog:
    """An organization's sign-in events (`auth_event`), or, with
    `row=RegistrationEventRow`, the control plane's sign-up events."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        row: type[AuthEventRow] | type[RegistrationEventRow] = AuthEventRow,
    ) -> None:
        self._session = session
        self._row = row

    async def record(
        self,
        *,
        event_type: str,
        user_id: UUID | None,
        subject_hash: str,
        client_hash: str,
        occurred_at: datetime,
    ) -> None:
        self._session.add(
            self._row(
                id=new_id(),
                occurred_at=occurred_at,
                event_type=event_type,
                user_id=user_id,
                subject_hash=subject_hash,
                client_hash=client_hash,
            )
        )
        await self._session.flush()

    async def count_since(
        self,
        *,
        event_type: str,
        since: datetime,
        subject_hash: str | None = None,
        client_hash: str | None = None,
    ) -> int:
        statement = (
            select(func.count())
            .select_from(self._row)
            .where(self._row.event_type == event_type, self._row.occurred_at >= since)
        )
        if subject_hash is not None:
            statement = statement.where(self._row.subject_hash == subject_hash)
        if client_hash is not None:
            statement = statement.where(self._row.client_hash == client_hash)
        return int(await self._session.scalar(statement) or 0)

    async def latest(self, *, event_type: str, subject_hash: str) -> datetime | None:
        return await self._session.scalar(
            select(func.max(self._row.occurred_at)).where(
                self._row.event_type == event_type,
                self._row.subject_hash == subject_hash,
            )
        )
