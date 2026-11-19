"""Second factors in the organization's own database (t_0006). The authenticator secret is
sealed with the organization's field key (D38) to its row."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.application.ports import TotpFactor
from connect.platform.common.ids import new_id
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place


def _secret_place(factor_id: UUID) -> bytes:
    return place("user_mfa_factor", "secret", factor_id)


def _rowcount(result: object) -> int:
    count = getattr(result, "rowcount", 0)
    return count if isinstance(count, int) else 0


class SqlMfaStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def totp(self, user_id: UUID, *, confirmed: bool) -> TotpFactor | None:
        row = (
            await self._session.execute(
                text(
                    "SELECT id, secret_sealed, last_step FROM user_mfa_factor"
                    " WHERE user_id = :user AND kind = 'totp' AND (confirmed_at IS NOT NULL) = :on"
                    " ORDER BY created_at DESC LIMIT 1"
                ),
                {"user": user_id, "on": confirmed},
            )
        ).first()
        if row is None:
            return None
        cipher = await field_cipher(self._session)
        secret = cipher.open(bytes(row.secret_sealed), _secret_place(row.id))
        return TotpFactor(
            id=row.id,
            user_id=user_id,
            secret=bytes.fromhex(secret),
            confirmed=confirmed,
            last_step=row.last_step,
        )

    async def add_totp(
        self, factor_id: UUID, user_id: UUID, secret: bytes, *, now: datetime
    ) -> None:
        await self._session.execute(
            text(
                "DELETE FROM user_mfa_factor"
                " WHERE user_id = :user AND kind = 'totp' AND confirmed_at IS NULL"
            ),
            {"user": user_id},
        )
        cipher = await field_cipher(self._session)
        await self._session.execute(
            text(
                "INSERT INTO user_mfa_factor (id, user_id, kind, secret_sealed, created_at)"
                " VALUES (:id, :user, 'totp', :sealed, :now)"
            ),
            {
                "id": factor_id,
                "user": user_id,
                "sealed": cipher.seal(secret.hex(), _secret_place(factor_id)),
                "now": now,
            },
        )

    async def confirm_totp(self, factor_id: UUID, *, step: int, now: datetime) -> None:
        await self._session.execute(
            text(
                "UPDATE user_mfa_factor SET confirmed_at = :now, last_used_at = :now,"
                " last_step = :step WHERE id = :id AND confirmed_at IS NULL"
            ),
            {"id": factor_id, "now": now, "step": step},
        )

    async def use_step(self, factor_id: UUID, *, step: int, now: datetime) -> bool:
        # One statement, so two requests with the same code cannot both succeed.
        result = await self._session.execute(
            text(
                "UPDATE user_mfa_factor SET last_step = :step, last_used_at = :now"
                " WHERE id = :id AND (last_step IS NULL OR last_step < :step)"
            ),
            {"id": factor_id, "step": step, "now": now},
        )
        return _rowcount(result) == 1

    async def remove(self, user_id: UUID) -> None:
        for table in ("user_mfa_factor", "user_recovery_code"):
            await self._session.execute(
                text(f"DELETE FROM {table} WHERE user_id = :user"), {"user": user_id}
            )

    async def replace_recovery_codes(
        self, user_id: UUID, code_hashes: list[str], *, now: datetime
    ) -> None:
        await self._session.execute(
            text("DELETE FROM user_recovery_code WHERE user_id = :user"), {"user": user_id}
        )
        for code_hash in code_hashes:
            await self._session.execute(
                text(
                    "INSERT INTO user_recovery_code (id, user_id, code_hash, created_at)"
                    " VALUES (:id, :user, :hash, :now)"
                ),
                {"id": new_id(), "user": user_id, "hash": code_hash, "now": now},
            )

    async def use_recovery_code(self, user_id: UUID, code_hash: str, *, now: datetime) -> bool:
        result = await self._session.execute(
            text(
                "UPDATE user_recovery_code SET used_at = :now"
                " WHERE user_id = :user AND code_hash = :hash AND used_at IS NULL"
            ),
            {"user": user_id, "hash": code_hash, "now": now},
        )
        return _rowcount(result) == 1

    async def recovery_codes_left(self, user_id: UUID) -> int:
        found = await self._session.scalar(
            text(
                "SELECT count(*) FROM user_recovery_code WHERE user_id = :user AND used_at IS NULL"
            ),
            {"user": user_id},
        )
        return int(found or 0)
