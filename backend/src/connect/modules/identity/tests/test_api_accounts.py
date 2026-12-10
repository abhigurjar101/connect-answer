"""Integration accounts with no database: a secret shown once and kept only as a hash,
tokens for the given scopes, rotation with an overlap, scope changes and revoking that end
tokens at once. Every value is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.identity.application.api_accounts import ApiAccounts
from connect.modules.identity.domain.api_accounts import (
    ApiAccount,
    ApiToken,
    digest,
    organization_of_client,
    organization_of_token,
)
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import ConflictError, UnauthorizedError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
ADMIN = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 3, 15, tzinfo=UTC)


class MemoryAccounts:
    def __init__(self) -> None:
        self.rows: dict[UUID, ApiAccount] = {}
        self.tokens: dict[str, ApiToken] = {}

    async def accounts(self, tenant_id: UUID) -> list[ApiAccount]:
        return [a for a in self.rows.values() if a.tenant_id == tenant_id]

    async def get(self, tenant_id: UUID, account_id: UUID) -> ApiAccount | None:
        found = self.rows.get(account_id)
        return found if found and found.tenant_id == tenant_id else None

    async def by_client(self, tenant_id: UUID, client_id: str) -> ApiAccount | None:
        return next(
            (
                a
                for a in self.rows.values()
                if a.tenant_id == tenant_id and a.client_id == client_id
            ),
            None,
        )

    async def add(self, account: ApiAccount) -> None:
        self.rows[account.id] = account

    save = add

    async def add_token(self, token: ApiToken) -> None:
        self.tokens[token.token_hash] = token

    async def token(self, tenant_id: UUID, token_hash: str) -> ApiToken | None:
        found = self.tokens.get(token_hash)
        if found is None or found.tenant_id != tenant_id:
            return None
        account = self.rows[found.account_id]
        return None if account.revoked_at else found

    async def end_tokens(self, tenant_id: UUID, account_id: UUID, now: datetime) -> None:
        for key, token in list(self.tokens.items()):
            if token.account_id == account_id and token.expires_at > now:
                self.tokens[key] = replace(token, expires_at=now)


class MemoryAudit:
    def __init__(self) -> None:
        self.records: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.records.append(entry)


def _accounts(clock: list[datetime]) -> tuple[ApiAccounts, MemoryAccounts, MemoryAudit]:
    store, audit = MemoryAccounts(), MemoryAudit()
    return ApiAccounts(store, audit, now=lambda: clock[0]), store, audit


async def test_a_secret_is_shown_once_and_buys_a_scoped_token() -> None:
    clock = [NOW]
    accounts, store, audit = _accounts(clock)
    account, secret = await accounts.add(
        TENANT, ADMIN, name="Product feed", scopes=["products.write", "products.read"]
    )
    assert organization_of_client(account.client_id) == TENANT
    assert store.rows[account.id].secret_hash == digest(secret) and secret not in str(store.rows)
    assert all(secret not in str(r.detail) for r in audit.records)
    value, token = await accounts.issue_token(TENANT, account.client_id, secret, "products.read")
    assert organization_of_token(value) == TENANT and token.scopes == ("products.read",)
    assert (await accounts.authenticate(TENANT, value, "products.read")).account_id == account.id
    with pytest.raises(UnauthorizedError):
        await accounts.authenticate(TENANT, value, "products.write")
    with pytest.raises(UnauthorizedError):
        await accounts.authenticate(OTHER, value, "products.read")
    with pytest.raises(UnauthorizedError):
        await accounts.issue_token(TENANT, account.client_id, "wrong")
    with pytest.raises(UnauthorizedError):
        await accounts.issue_token(TENANT, account.client_id, secret, "orders.read")
    clock[0] = NOW + timedelta(hours=2)
    with pytest.raises(UnauthorizedError):
        await accounts.authenticate(TENANT, value, "products.read")
    with pytest.raises(ValidationError):
        await accounts.add(TENANT, ADMIN, name="Bad", scopes=["everything"])


async def test_rotation_keeps_the_old_secret_only_for_the_overlap() -> None:
    clock = [NOW]
    accounts, _store, _ = _accounts(clock)
    account, old = await accounts.add(TENANT, ADMIN, name="Feed", scopes=["products.read"])
    _, new = await accounts.rotate(TENANT, ADMIN, account.id, overlap_hours=1)
    await accounts.issue_token(TENANT, account.client_id, old)
    await accounts.issue_token(TENANT, account.client_id, new)
    clock[0] = NOW + timedelta(hours=1, minutes=1)
    with pytest.raises(UnauthorizedError):
        await accounts.issue_token(TENANT, account.client_id, old)
    _, newest = await accounts.rotate(TENANT, ADMIN, account.id)
    with pytest.raises(UnauthorizedError):
        await accounts.issue_token(TENANT, account.client_id, new)
    await accounts.issue_token(TENANT, account.client_id, newest)
    with pytest.raises(ValidationError):
        await accounts.rotate(TENANT, ADMIN, account.id, overlap_hours=5)


async def test_scope_changes_and_revoking_end_tokens_at_once() -> None:
    clock = [NOW]
    accounts, _, audit = _accounts(clock)
    account, secret = await accounts.add(
        TENANT, ADMIN, name="Feed", scopes=["products.read", "products.write"]
    )
    value, _ = await accounts.issue_token(TENANT, account.client_id, secret)
    await accounts.change_scopes(TENANT, ADMIN, account.id, ["products.read"])
    with pytest.raises(UnauthorizedError):
        await accounts.authenticate(TENANT, value, "products.read")
    value, _ = await accounts.issue_token(TENANT, account.client_id, secret)
    await accounts.revoke(TENANT, ADMIN, account.id)
    with pytest.raises(UnauthorizedError):
        await accounts.authenticate(TENANT, value, "products.read")
    with pytest.raises(UnauthorizedError):
        await accounts.issue_token(TENANT, account.client_id, secret)
    with pytest.raises(ConflictError):
        await accounts.rotate(TENANT, ADMIN, account.id)
    assert [r.action for r in audit.records] == [
        "api_account.added",
        "api_account.scopes_changed",
        "api_account.revoked",
    ]
