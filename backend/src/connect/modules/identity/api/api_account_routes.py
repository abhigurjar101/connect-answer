"""Integration accounts (final parity).

Administrators manage them under `/tenants/{tenant_id}/api-accounts`
(`organization.api_accounts`). Another system gets a token at `POST /partner/token` with
the client-credentials grant (form or JSON, or HTTP Basic for the id and secret) and calls
the partner routes with `Authorization: Bearer <token>`. Secrets are shown once.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from urllib.parse import parse_qs
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.identity.application.api_accounts import REFUSED, ApiAccounts
from connect.modules.identity.domain.api_accounts import (
    OVERLAPS,
    SCOPES,
    ApiAccount,
    ApiToken,
    organization_of_client,
    organization_of_token,
)
from connect.modules.identity.infrastructure.api_account_store import SqlApiAccountStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import UnauthorizedError, ValidationError
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import ORGANIZATION_API_ACCOUNTS, Level
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/api-accounts", tags=["integration accounts"])
token_router = APIRouter(prefix="/partner", tags=["partner api"])

SEE = needs(ORGANIZATION_API_ACCOUNTS, Level.READ, staff=True)
CHANGE = needs(ORGANIZATION_API_ACCOUNTS, Level.WRITE, staff=True)


@dataclass(frozen=True, slots=True)
class AccountsClient:
    tenant_id: UUID
    user_id: UUID
    accounts: ApiAccounts


def _accounts(session: AsyncSession) -> ApiAccounts:
    return ApiAccounts(SqlApiAccountStore(session), SqlAuditLog(session))


async def get_accounts(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[AccountsClient]:
    if principal.kind != "staff":
        require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield AccountsClient(tenant_id, principal.user_id, _accounts(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[AccountsClient, Depends(get_accounts)]


class ApiAccountModel(BaseModel):
    id: UUID
    name: str
    client_id: str
    scopes: list[str]
    created_at: datetime
    rotated_at: datetime | None
    old_secret_until: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None

    @classmethod
    def of(cls, account: ApiAccount) -> ApiAccountModel:
        return cls(
            id=account.id,
            name=account.name,
            client_id=account.client_id,
            scopes=list(account.scopes),
            created_at=account.created_at,
            rotated_at=account.rotated_at,
            old_secret_until=account.previous_until,
            last_used_at=account.last_used_at,
            revoked_at=account.revoked_at,
        )


class ApiAccountScopeModel(BaseModel):
    scope: str
    label: str


class ApiAccountsModel(BaseModel):
    accounts: list[ApiAccountModel]
    scopes: list[ApiAccountScopeModel]
    overlaps: list[int]


class ApiAccountSecretModel(BaseModel):
    account: ApiAccountModel
    client_secret: str
    """Shown once. Only its hash is kept."""


class ApiAccountBody(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    scopes: list[str] = Field(min_length=1, max_length=10)


class ApiAccountScopesBody(BaseModel):
    scopes: list[str] = Field(min_length=1, max_length=10)


class ApiAccountRotateBody(BaseModel):
    overlap_hours: int = 0
    """How long the old secret keeps working: 0, 1 or 24."""


@router.get("", **SEE)
async def list_api_accounts(client: Client) -> ApiAccountsModel:
    return ApiAccountsModel(
        accounts=[ApiAccountModel.of(a) for a in await client.accounts.accounts(client.tenant_id)],
        scopes=[ApiAccountScopeModel(scope=k, label=v) for k, v in SCOPES.items()],
        overlaps=list(OVERLAPS),
    )


@router.post("", status_code=201, **CHANGE)
async def add_api_account(body: ApiAccountBody, client: Client) -> ApiAccountSecretModel:
    account, secret = await client.accounts.add(
        client.tenant_id, client.user_id, name=body.name, scopes=body.scopes
    )
    return ApiAccountSecretModel(account=ApiAccountModel.of(account), client_secret=secret)


@router.post("/{account_id}/rotate", **CHANGE)
async def rotate_api_account(
    account_id: UUID, body: ApiAccountRotateBody, client: Client
) -> ApiAccountSecretModel:
    account, secret = await client.accounts.rotate(
        client.tenant_id, client.user_id, account_id, overlap_hours=body.overlap_hours
    )
    return ApiAccountSecretModel(account=ApiAccountModel.of(account), client_secret=secret)


@router.put("/{account_id}/scopes", **CHANGE)
async def change_api_account_scopes(
    account_id: UUID, body: ApiAccountScopesBody, client: Client
) -> ApiAccountModel:
    return ApiAccountModel.of(
        await client.accounts.change_scopes(
            client.tenant_id, client.user_id, account_id, body.scopes
        )
    )


@router.post("/{account_id}/revoke", **CHANGE)
async def revoke_api_account(account_id: UUID, client: Client) -> ApiAccountModel:
    return ApiAccountModel.of(
        await client.accounts.revoke(client.tenant_id, client.user_id, account_id)
    )


# ---- the token and the partner caller -------------------------------------------------


class PartnerTokenModel(BaseModel):
    access_token: str
    token_type: str
    expires_in: int
    scope: str


def _basic(request: Request) -> tuple[str, str] | None:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("basic "):
        return None
    try:
        decoded = base64.b64decode(header[6:].strip(), validate=True).decode()
    except binascii.Error, UnicodeDecodeError:
        return None
    client_id, _, secret = decoded.partition(":")
    return client_id, secret


async def _grant(request: Request) -> dict[str, str]:
    raw = (await request.body())[:8192]
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind == "application/json":
        try:
            loaded = json.loads(raw or b"{}")
        except json.JSONDecodeError as error:
            raise ValidationError("the body is not JSON") from error
        if not isinstance(loaded, dict):
            raise ValidationError("the body is not a JSON object")
        return {str(k): v for k, v in loaded.items() if isinstance(v, str)}
    parsed = parse_qs(raw.decode(errors="replace"), keep_blank_values=True)
    return {k: v[0] for k, v in parsed.items() if v}


@token_router.post("/token")
async def issue_partner_token(
    request: Request, settings: Annotated[Settings, Depends(get_request_settings)]
) -> PartnerTokenModel:
    """OAuth 2.0 client credentials: `grant_type=client_credentials`, the client id and
    secret (in the body or HTTP Basic), and optionally a narrower `scope`."""
    grant = await _grant(request)
    if grant.get("grant_type") != "client_credentials":
        raise ValidationError("grant_type must be client_credentials")
    basic = _basic(request)
    client_id, secret = basic or (grant.get("client_id", ""), grant.get("client_secret", ""))
    tenant_id = organization_of_client(client_id)
    if tenant_id is None or not secret:
        raise UnauthorizedError(REFUSED)
    async with get_databases(settings).tenant(tenant_id) as session:
        value, token = await _accounts(session).issue_token(
            tenant_id, client_id, secret, grant.get("scope", "")
        )
        await session.commit()
    return PartnerTokenModel(
        access_token=value,
        token_type="Bearer",
        expires_in=int((token.expires_at - token.issued_at).total_seconds()),
        scope=" ".join(token.scopes),
    )


@dataclass(frozen=True, slots=True)
class PartnerCaller:
    tenant_id: UUID
    token: ApiToken
    session: AsyncSession


def partner_caller(scope: str) -> Callable[..., AsyncIterator[PartnerCaller]]:
    """A route dependency: a valid bearer token with `scope`, and a session on its
    organization's own database (committed when the route ends well)."""
    if scope not in SCOPES:
        raise ValueError(f"unknown partner scope {scope}")

    async def caller(
        request: Request, settings: Annotated[Settings, Depends(get_request_settings)]
    ) -> AsyncIterator[PartnerCaller]:
        header = request.headers.get("authorization", "")
        value = header[7:].strip() if header.lower().startswith("bearer ") else ""
        tenant_id = organization_of_token(value)
        if tenant_id is None:
            raise UnauthorizedError("send a bearer token from /partner/token")
        async with get_databases(settings).tenant(tenant_id) as session:
            try:
                token = await _accounts(session).authenticate(tenant_id, value, scope)
                yield PartnerCaller(tenant_id, token, session)
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    return caller
