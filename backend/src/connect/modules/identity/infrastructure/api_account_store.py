"""Integration accounts and their tokens in the organization's database. Only hashes of
secrets and tokens are kept."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.domain.api_accounts import ApiAccount, ApiToken

_COLUMNS = (
    "id, tenant_id, name, client_id, scopes, created_by, created_at, secret_hash, "
    "previous_hash, previous_until, rotated_at, last_used_at, revoked_at"
)


def _account(row: Any) -> ApiAccount:
    return ApiAccount(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        client_id=row.client_id,
        scopes=tuple(row.scopes),
        created_by=row.created_by,
        created_at=row.created_at,
        secret_hash=row.secret_hash,
        previous_hash=row.previous_hash,
        previous_until=row.previous_until,
        rotated_at=row.rotated_at,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
    )


def _values(account: ApiAccount) -> dict[str, Any]:
    return {
        "id": account.id,
        "t": account.tenant_id,
        "name": account.name,
        "client": account.client_id,
        "scopes": list(account.scopes),
        "by": account.created_by,
        "at": account.created_at,
        "hash": account.secret_hash,
        "prev": account.previous_hash,
        "until": account.previous_until,
        "rotated": account.rotated_at,
        "used": account.last_used_at,
        "revoked": account.revoked_at,
    }


class SqlApiAccountStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def accounts(self, tenant_id: UUID) -> list[ApiAccount]:
        found = await self._session.execute(
            text(
                f"SELECT {_COLUMNS} FROM identity_api_accounts WHERE tenant_id = :t "
                "ORDER BY revoked_at IS NOT NULL, name"
            ),
            {"t": tenant_id},
        )
        return [_account(row) for row in found]

    async def get(self, tenant_id: UUID, account_id: UUID) -> ApiAccount | None:
        row = (
            await self._session.execute(
                text(
                    f"SELECT {_COLUMNS} FROM identity_api_accounts "
                    "WHERE tenant_id = :t AND id = :id"
                ),
                {"t": tenant_id, "id": account_id},
            )
        ).first()
        return _account(row) if row else None

    async def by_client(self, tenant_id: UUID, client_id: str) -> ApiAccount | None:
        row = (
            await self._session.execute(
                text(
                    f"SELECT {_COLUMNS} FROM identity_api_accounts "
                    "WHERE tenant_id = :t AND client_id = :c"
                ),
                {"t": tenant_id, "c": client_id},
            )
        ).first()
        return _account(row) if row else None

    async def add(self, account: ApiAccount) -> None:
        await self._session.execute(
            text(
                f"INSERT INTO identity_api_accounts ({_COLUMNS}) VALUES (:id, :t, :name, "
                ":client, :scopes, :by, :at, :hash, :prev, :until, :rotated, :used, :revoked)"
            ),
            _values(account),
        )

    async def save(self, account: ApiAccount) -> None:
        await self._session.execute(
            text(
                "UPDATE identity_api_accounts SET name = :name, scopes = :scopes, "
                "secret_hash = :hash, previous_hash = :prev, previous_until = :until, "
                "rotated_at = :rotated, last_used_at = :used, revoked_at = :revoked "
                "WHERE tenant_id = :t AND id = :id"
            ),
            _values(account),
        )

    async def add_token(self, token: ApiToken) -> None:
        await self._session.execute(
            text(
                "INSERT INTO identity_api_tokens (token_hash, tenant_id, account_id, scopes, "
                "issued_at, expires_at) VALUES (:h, :t, :a, :s, :at, :exp)"
            ),
            {
                "h": token.token_hash,
                "t": token.tenant_id,
                "a": token.account_id,
                "s": list(token.scopes),
                "at": token.issued_at,
                "exp": token.expires_at,
            },
        )

    async def token(self, tenant_id: UUID, token_hash: str) -> ApiToken | None:
        row = (
            await self._session.execute(
                text(
                    "SELECT k.token_hash, k.account_id, k.tenant_id, k.scopes, k.issued_at, "
                    "k.expires_at FROM identity_api_tokens k JOIN identity_api_accounts a "
                    "ON a.tenant_id = k.tenant_id AND a.id = k.account_id "
                    "WHERE k.tenant_id = :t AND k.token_hash = :h AND a.revoked_at IS NULL"
                ),
                {"t": tenant_id, "h": token_hash},
            )
        ).first()
        if row is None:
            return None
        return ApiToken(
            token_hash=row.token_hash,
            account_id=row.account_id,
            tenant_id=row.tenant_id,
            scopes=tuple(row.scopes),
            issued_at=row.issued_at,
            expires_at=row.expires_at,
        )

    async def end_tokens(self, tenant_id: UUID, account_id: UUID, now: datetime) -> None:
        await self._session.execute(
            text(
                "UPDATE identity_api_tokens SET expires_at = :now "
                "WHERE tenant_id = :t AND account_id = :a AND expires_at > :now"
            ),
            {"t": tenant_id, "a": account_id, "now": now},
        )
