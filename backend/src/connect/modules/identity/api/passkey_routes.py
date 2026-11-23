"""The signed-in person's own passkeys (D40).

    GET    /auth/passkeys                 the person's passkeys
    POST   /auth/passkeys/options         what the browser needs to make a new one
    POST   /auth/passkeys                 the browser's new passkey, kept
    DELETE /auth/passkeys/{passkey_id}    remove one

Signing in with a passkey goes through the BFF (`/bff/hydra/login/passkey`).
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from connect.modules.identity.api.dependencies import organization_session
from connect.modules.identity.application.mfa import Mfa
from connect.modules.identity.application.passkeys import Passkeys
from connect.modules.identity.domain.passkey import NAME_MAX, Passkey
from connect.modules.identity.infrastructure.mfa_store import SqlMfaStore
from connect.modules.identity.infrastructure.passkey_store import SqlPasskeyStore
from connect.modules.identity.infrastructure.passkey_verifier import passkey_verifier
from connect.modules.identity.infrastructure.repository import SqlUserRepository
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, UnauthorizedError
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog

router = APIRouter(prefix="/auth/passkeys", tags=["auth"])


@dataclass(frozen=True, slots=True)
class Me:
    user_id: UUID
    email: str
    full_name: str
    passkeys: Passkeys


async def get_me(
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[Me]:
    if principal.kind != "client":
        raise PermissionDeniedError("this is for people signed in to an organization")
    if len(principal.tenant_ids) != 1:
        raise UnauthorizedError("sign-in required")
    tenant_id = next(iter(principal.tenant_ids))
    async with organization_session(settings, tenant_id) as session:
        user = await SqlUserRepository(session).get(principal.user_id)
        if user is None:
            raise UnauthorizedError("sign-in required")
        audit = SqlAuditLog(session)
        yield Me(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            passkeys=Passkeys(
                store=SqlPasskeyStore(session),
                verifier=passkey_verifier(settings),
                mfa=Mfa(store=SqlMfaStore(session), audit=audit),
                audit=audit,
            ),
        )


MeDep = Annotated[Me, Depends(get_me)]


class PasskeyResponse(BaseModel):
    id: UUID
    name: str
    # Synced through a password manager or phone account, so it survives a lost device.
    synced: bool
    created_at: datetime
    last_used_at: datetime | None

    @classmethod
    def of(cls, passkey: Passkey) -> PasskeyResponse:
        return cls(
            id=passkey.id,
            name=passkey.name,
            synced=passkey.backed_up,
            created_at=passkey.created_at,
            last_used_at=passkey.last_used_at,
        )


class PasskeyListResponse(BaseModel):
    passkeys: list[PasskeyResponse]


class CreationOptionsResponse(BaseModel):
    # PublicKeyCredentialCreationOptions as JSON (binary values in base64url).
    options: dict[str, Any]


class AddPasskeyBody(BaseModel):
    name: str = Field(default="", max_length=NAME_MAX)
    # The browser's PublicKeyCredential as JSON.
    credential: dict[str, Any]
    # A current code from the authenticator app, when that is on.
    code: str = Field(default="", max_length=20)


@router.get("")
async def list_passkeys(me: MeDep) -> PasskeyListResponse:
    found = await me.passkeys.list(me.user_id)
    return PasskeyListResponse(passkeys=[PasskeyResponse.of(item) for item in found])


@router.post("/options")
async def passkey_options(me: MeDep, response: Response) -> CreationOptionsResponse:
    response.headers["Cache-Control"] = "no-store"
    options = await me.passkeys.start(me.user_id, email=me.email, full_name=me.full_name)
    return CreationOptionsResponse(options=options)


@router.post("", status_code=201)
async def add_passkey(body: AddPasskeyBody, me: MeDep) -> PasskeyResponse:
    added = await me.passkeys.finish(me.user_id, body.credential, name=body.name, code=body.code)
    return PasskeyResponse.of(added)


@router.delete("/{passkey_id}", status_code=204)
async def remove_passkey(passkey_id: UUID, me: MeDep) -> Response:
    await me.passkeys.remove(me.user_id, passkey_id)
    return Response(status_code=204)
