"""Integration accounts for an organization's administrators, and their tokens.

Making an account or rotating its secret shows the secret once. Every change is written to
the organization's audit log with who did it; secrets and tokens never are.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from connect.modules.identity.domain.api_accounts import (
    MAX_ACCOUNTS,
    OVERLAPS,
    TOKEN_LIFE,
    ApiAccount,
    ApiToken,
    check_name,
    check_scopes,
    digest,
    new_client_id,
    new_secret,
    new_token,
    organization_of_client,
    organization_of_token,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    UnauthorizedError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

REFUSED = "the client id or secret is not right"


class ApiAccountStore(Protocol):
    async def accounts(self, tenant_id: UUID) -> list[ApiAccount]: ...

    async def get(self, tenant_id: UUID, account_id: UUID) -> ApiAccount | None: ...

    async def by_client(self, tenant_id: UUID, client_id: str) -> ApiAccount | None: ...

    async def add(self, account: ApiAccount) -> None: ...

    async def save(self, account: ApiAccount) -> None: ...

    async def add_token(self, token: ApiToken) -> None: ...

    async def token(self, tenant_id: UUID, token_hash: str) -> ApiToken | None: ...

    async def end_tokens(self, tenant_id: UUID, account_id: UUID, now: datetime) -> None: ...


class ApiAccounts:
    def __init__(
        self,
        store: ApiAccountStore,
        audit: AuditLog,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._audit = audit
        self._now = now

    async def accounts(self, tenant_id: UUID) -> list[ApiAccount]:
        return await self._store.accounts(tenant_id)

    async def _get(self, tenant_id: UUID, account_id: UUID) -> ApiAccount:
        found = await self._store.get(tenant_id, account_id)
        if found is None:
            raise NotFoundError("integration account not found")
        return found

    async def add(
        self, tenant_id: UUID, by: UUID, *, name: str, scopes: list[str]
    ) -> tuple[ApiAccount, str]:
        live = [a for a in await self._store.accounts(tenant_id) if a.active]
        if len(live) >= MAX_ACCOUNTS:
            raise ValidationError(f"an organization keeps at most {MAX_ACCOUNTS} accounts")
        secret = new_secret()
        account = ApiAccount(
            id=new_id(),
            tenant_id=tenant_id,
            name=check_name(name),
            client_id=new_client_id(tenant_id),
            scopes=check_scopes(scopes),
            created_by=by,
            created_at=self._now(),
            secret_hash=digest(secret),
        )
        await self._store.add(account)
        await self._record(by, "api_account.added", account)
        return account, secret

    async def rotate(
        self, tenant_id: UUID, by: UUID, account_id: UUID, *, overlap_hours: int = 0
    ) -> tuple[ApiAccount, str]:
        if overlap_hours not in OVERLAPS:
            raise ValidationError("keep the old secret for none, one hour or one day")
        found = await self._get(tenant_id, account_id)
        if not found.active:
            raise ConflictError("this account was revoked")
        now = self._now()
        secret = new_secret()
        changed = replace(
            found,
            secret_hash=digest(secret),
            previous_hash=found.secret_hash if overlap_hours else None,
            previous_until=now + timedelta(hours=overlap_hours) if overlap_hours else None,
            rotated_at=now,
        )
        await self._store.save(changed)
        await self._record(by, "api_account.rotated", changed, overlap_hours=overlap_hours)
        return changed, secret

    async def change_scopes(
        self, tenant_id: UUID, by: UUID, account_id: UUID, scopes: list[str]
    ) -> ApiAccount:
        found = await self._get(tenant_id, account_id)
        if not found.active:
            raise ConflictError("this account was revoked")
        changed = replace(found, scopes=check_scopes(scopes))
        await self._store.save(changed)
        # Tokens carry the scopes they were issued with; end them so the change is at once.
        await self._store.end_tokens(tenant_id, account_id, self._now())
        await self._record(by, "api_account.scopes_changed", changed)
        return changed

    async def revoke(self, tenant_id: UUID, by: UUID, account_id: UUID) -> ApiAccount:
        found = await self._get(tenant_id, account_id)
        if not found.active:
            return found
        now = self._now()
        changed = replace(found, revoked_at=now, previous_hash=None, previous_until=None)
        await self._store.save(changed)
        await self._store.end_tokens(tenant_id, account_id, now)
        await self._record(by, "api_account.revoked", changed)
        return changed

    async def issue_token(
        self, tenant_id: UUID, client_id: str, secret: str, scope: str = ""
    ) -> tuple[str, ApiToken]:
        """The client-credentials grant. A narrower `scope` may be asked for."""
        if organization_of_client(client_id) != tenant_id:
            raise UnauthorizedError(REFUSED)
        now = self._now()
        found = await self._store.by_client(tenant_id, client_id)
        if found is None or not found.active or not found.secret_matches(secret, now):
            raise UnauthorizedError(REFUSED)
        asked = tuple(scope.split()) if scope.strip() else found.scopes
        if not set(asked) <= set(found.scopes):
            raise UnauthorizedError("that scope was not given to this account")
        value = new_token(tenant_id)
        token = ApiToken(
            token_hash=digest(value),
            account_id=found.id,
            tenant_id=tenant_id,
            scopes=tuple(sorted(set(asked))),
            issued_at=now,
            expires_at=now + TOKEN_LIFE,
        )
        await self._store.add_token(token)
        await self._store.save(replace(found, last_used_at=now))
        return value, token

    async def authenticate(self, tenant_id: UUID, value: str, scope: str) -> ApiToken:
        if organization_of_token(value) != tenant_id:
            raise UnauthorizedError("the token is not valid")
        found = await self._store.token(tenant_id, digest(value))
        if found is None or self._now() >= found.expires_at:
            raise UnauthorizedError("the token is not valid or has expired")
        if scope not in found.scopes:
            raise UnauthorizedError(f"the token does not have the {scope} scope")
        return found

    async def _record(
        self, by: UUID, action: str, account: ApiAccount, **detail: str | int
    ) -> None:
        await self._audit.record(
            AuditRecord(
                actor_kind="user",
                actor_id=by,
                action=action,
                target_type="api_account",
                target_id=str(account.id),
                detail={"name": account.name, "scopes": " ".join(account.scopes), **detail},
            )
        )
