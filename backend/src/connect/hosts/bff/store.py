"""BFF sessions and pending sign-ins, kept in the platform database (decision D7).

Tokens are encrypted with the environment's key before they are stored; rows are found by a
SHA-256 of the cookie or `state` value, so the database never holds a usable cookie.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.security.secrets import SecretBox

PENDING_LIFETIME = timedelta(minutes=10)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Tokens:
    access_token: str
    refresh_token: str
    id_token: str
    access_expires_at: datetime


@dataclass(frozen=True, slots=True)
class BffSession:
    id: UUID
    user_id: UUID
    tenant_key: str
    hydra_sid: str
    tokens: Tokens
    last_seen_at: datetime
    absolute_expires_at: datetime


class BffStore:
    def __init__(self, platform: async_sessionmaker[AsyncSession], box: SecretBox) -> None:
        self._platform = platform
        self._box = box

    # Pending sign-ins

    async def begin_login(self, *, verifier: str, return_to: str) -> str:
        """Remember the PKCE verifier and where to go after; returns the `state`."""
        state = secrets.token_urlsafe(32)
        async with self._platform() as session:
            await session.execute(
                text(
                    "INSERT INTO bff_pending_login (state_hash, verifier_sealed, return_to,"
                    " created_at)"
                    " VALUES (:state, :verifier, :return_to, :now)"
                ),
                {
                    "state": _hash(state),
                    "verifier": self._box.encrypt(verifier),
                    "return_to": return_to,
                    "now": utcnow(),
                },
            )
            # Old, abandoned sign-ins go at the same time.
            await session.execute(
                text("DELETE FROM bff_pending_login WHERE created_at < :old"),
                {"old": utcnow() - PENDING_LIFETIME},
            )
            await session.commit()
        return state

    async def take_login(self, state: str) -> tuple[str, str] | None:
        """The verifier and return address for this `state`, once; None if unknown or old."""
        async with self._platform() as session:
            row = (
                await session.execute(
                    text(
                        "DELETE FROM bff_pending_login WHERE state_hash = :state"
                        " RETURNING verifier_sealed, return_to, created_at"
                    ),
                    {"state": _hash(state)},
                )
            ).one_or_none()
            await session.commit()
        if row is None or row.created_at < utcnow() - PENDING_LIFETIME:
            return None
        return self._box.decrypt(row.verifier_sealed), str(row.return_to)

    # Sessions

    async def create(
        self,
        *,
        user_id: UUID,
        tenant_key: str,
        hydra_sid: str,
        tokens: Tokens,
        absolute: timedelta,
    ) -> str:
        """Store a new session; returns the cookie value."""
        cookie = secrets.token_urlsafe(32)
        now = utcnow()
        async with self._platform() as session:
            await session.execute(
                text(
                    "INSERT INTO bff_session (id, cookie_hash, user_id, tenant_key, hydra_sid,"
                    " access_token_sealed, refresh_token_sealed, id_token_sealed,"
                    " access_expires_at,"
                    " created_at, last_seen_at, absolute_expires_at) VALUES (:id, :cookie, :user,"
                    " :tenant, :sid, :access, :refresh, :id_token, :expires, :now, :now, :absolute)"
                ),
                {
                    "id": new_id(),
                    "cookie": _hash(cookie),
                    "user": user_id,
                    "tenant": tenant_key,
                    "sid": hydra_sid,
                    "access": self._box.encrypt(tokens.access_token),
                    "refresh": self._box.encrypt(tokens.refresh_token),
                    "id_token": self._box.encrypt(tokens.id_token) if tokens.id_token else "",
                    "expires": tokens.access_expires_at,
                    "now": now,
                    "absolute": now + absolute,
                },
            )
            await session.commit()
        return cookie

    async def get(self, cookie: str, *, idle: timedelta) -> BffSession | None:
        """The live session for this cookie, touched; None when unknown, idle too long or
        past its absolute limit (and then it is deleted)."""
        if not cookie:
            return None
        now = utcnow()
        async with self._platform() as session:
            row = (
                await session.execute(
                    text("SELECT * FROM bff_session WHERE cookie_hash = :cookie"),
                    {"cookie": _hash(cookie)},
                )
            ).one_or_none()
            if row is None:
                return None
            if row.absolute_expires_at <= now or row.last_seen_at + idle <= now:
                await session.execute(
                    text("DELETE FROM bff_session WHERE id = :id"), {"id": row.id}
                )
                await session.commit()
                return None
            await session.execute(
                text("UPDATE bff_session SET last_seen_at = :now WHERE id = :id"),
                {"id": row.id, "now": now},
            )
            await session.commit()
        return BffSession(
            id=row.id,
            user_id=row.user_id,
            tenant_key=row.tenant_key,
            hydra_sid=row.hydra_sid,
            tokens=Tokens(
                access_token=self._box.decrypt(row.access_token_sealed),
                refresh_token=self._box.decrypt(row.refresh_token_sealed),
                id_token=self._box.decrypt(row.id_token_sealed) if row.id_token_sealed else "",
                access_expires_at=row.access_expires_at,
            ),
            last_seen_at=now,
            absolute_expires_at=row.absolute_expires_at,
        )

    async def replace_tokens(self, session_id: UUID, tokens: Tokens) -> None:
        """Keep the rotated refresh token and the new access token."""
        async with self._platform() as session:
            await session.execute(
                text(
                    "UPDATE bff_session SET access_token_sealed = :access,"
                    " refresh_token_sealed = :refresh,"
                    " access_expires_at = :expires WHERE id = :id"
                ),
                {
                    "id": session_id,
                    "access": self._box.encrypt(tokens.access_token),
                    "refresh": self._box.encrypt(tokens.refresh_token),
                    "expires": tokens.access_expires_at,
                },
            )
            await session.commit()

    async def delete(self, session_id: UUID) -> None:
        async with self._platform() as session:
            await session.execute(
                text("DELETE FROM bff_session WHERE id = :id"), {"id": session_id}
            )
            await session.commit()

    async def delete_for(self, *, hydra_sid: str = "", user_id: UUID | None = None) -> int:
        """Back-channel logout: every session of this Hydra session, or of this person."""
        async with self._platform() as session:
            if hydra_sid:
                result = await session.execute(
                    text("DELETE FROM bff_session WHERE hydra_sid = :sid"), {"sid": hydra_sid}
                )
            elif user_id is not None:
                result = await session.execute(
                    text("DELETE FROM bff_session WHERE user_id = :user"), {"user": user_id}
                )
            else:
                return 0
            await session.commit()
        count = getattr(result, "rowcount", 0)
        return count if isinstance(count, int) else 0


async def end_sessions_for(platform: async_sessionmaker[AsyncSession], user_id: UUID) -> int:
    """Sign a person out of every browser: their BFF sessions, and with them the only copy
    of their tokens. Used when the password changes."""
    async with platform() as session:
        result = await session.execute(
            text("DELETE FROM bff_session WHERE user_id = :user"), {"user": user_id}
        )
        await session.commit()
    count = getattr(result, "rowcount", 0)
    return count if isinstance(count, int) else 0
