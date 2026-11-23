"""Passkeys in the organization's own database (t_0007). Only public keys are stored."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.domain.passkey import Passkey
from connect.platform.common.ids import new_id
from connect.platform.persistence.sign_in_directory import note_passkey

_COLUMNS = (
    "id, user_id, credential_id, public_key, sign_count, transports, backed_up, name,"
    " created_at, last_used_at"
)


def _passkey(row: Any) -> Passkey:
    return Passkey(
        id=row.id,
        user_id=row.user_id,
        credential_id=bytes(row.credential_id),
        public_key=bytes(row.public_key),
        sign_count=int(row.sign_count),
        transports=tuple(row.transports or ()),
        backed_up=bool(row.backed_up),
        name=row.name,
        created_at=row.created_at,
        last_used_at=row.last_used_at,
    )


class SqlPasskeyStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def for_user(self, user_id: UUID) -> list[Passkey]:
        rows = await self._session.execute(
            text(f"SELECT {_COLUMNS} FROM user_passkey WHERE user_id = :user ORDER BY created_at"),
            {"user": user_id},
        )
        return [_passkey(row) for row in rows]

    async def by_credential(self, credential_id: bytes) -> Passkey | None:
        row = (
            await self._session.execute(
                text(f"SELECT {_COLUMNS} FROM user_passkey WHERE credential_id = :credential"),
                {"credential": credential_id},
            )
        ).first()
        return _passkey(row) if row is not None else None

    async def add(self, passkey: Passkey) -> bool:
        try:
            async with self._session.begin_nested():
                await self._session.execute(
                    text(
                        f"INSERT INTO user_passkey ({_COLUMNS}) VALUES (:id, :user, :credential,"
                        " :key, :count, :transports, :backed_up, :name, :created, NULL)"
                    ),
                    {
                        "id": passkey.id,
                        "user": passkey.user_id,
                        "credential": passkey.credential_id,
                        "key": passkey.public_key,
                        "count": passkey.sign_count,
                        "transports": list(passkey.transports),
                        "backed_up": passkey.backed_up,
                        "name": passkey.name,
                        "created": passkey.created_at,
                    },
                )
        except IntegrityError:
            return False
        # So signing in with this passkey finds the organization (D41).
        note_passkey(self._session, passkey.credential_id, added=True)
        return True

    async def used(self, passkey_id: UUID, *, sign_count: int, now: datetime) -> None:
        await self._session.execute(
            text(
                "UPDATE user_passkey SET sign_count = greatest(sign_count, :count),"
                " last_used_at = :now WHERE id = :id"
            ),
            {"id": passkey_id, "count": sign_count, "now": now},
        )

    async def remove(self, user_id: UUID, passkey_id: UUID) -> bool:
        removed = await self._session.scalar(
            text(
                "DELETE FROM user_passkey WHERE id = :id AND user_id = :user"
                " RETURNING credential_id"
            ),
            {"id": passkey_id, "user": user_id},
        )
        if removed is None:
            return False
        note_passkey(self._session, bytes(removed), added=False)
        return True

    async def keep_challenge(
        self, user_id: UUID, challenge: bytes, *, expires_at: datetime
    ) -> None:
        await self._session.execute(
            text("DELETE FROM user_passkey_challenge WHERE user_id = :user"), {"user": user_id}
        )
        await self._session.execute(
            text(
                "INSERT INTO user_passkey_challenge (id, user_id, challenge, expires_at)"
                " VALUES (:id, :user, :challenge, :expires)"
            ),
            {"id": new_id(), "user": user_id, "challenge": challenge, "expires": expires_at},
        )

    async def take_challenge(self, user_id: UUID, *, now: datetime) -> bytes | None:
        # One statement, so the same challenge cannot be used twice.
        found = await self._session.scalar(
            text(
                "DELETE FROM user_passkey_challenge WHERE user_id = :user"
                " RETURNING CASE WHEN expires_at > :now THEN challenge END"
            ),
            {"user": user_id, "now": now},
        )
        return bytes(found) if found is not None else None
