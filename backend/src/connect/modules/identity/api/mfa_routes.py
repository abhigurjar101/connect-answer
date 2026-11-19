"""The signed-in person's own second factor (D39): an authenticator app and recovery codes.

Every answer that carries a key or codes is `Cache-Control: no-store`. Turning the
authenticator off and replacing recovery codes need a current code.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from connect.modules.identity.api.dependencies import organization_session
from connect.modules.identity.application.mfa import Mfa, MfaStatus
from connect.modules.identity.infrastructure.mfa_store import SqlMfaStore
from connect.modules.identity.infrastructure.repository import SqlUserRepository
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, UnauthorizedError
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog

router = APIRouter(prefix="/auth/mfa", tags=["auth"])


@dataclass(frozen=True, slots=True)
class Me:
    user_id: UUID
    email: str
    mfa: Mfa


async def get_me(
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[Me]:
    """The person, in their own organization's database. Staff have no second factor
    here: theirs is Entra's."""
    if principal.kind != "client":
        raise PermissionDeniedError("this is for people signed in to an organization")
    if len(principal.tenant_ids) != 1:
        raise UnauthorizedError("sign-in required")
    tenant_id = next(iter(principal.tenant_ids))
    async with organization_session(settings, tenant_id) as session:
        user = await SqlUserRepository(session).get(principal.user_id)
        if user is None:
            raise UnauthorizedError("sign-in required")
        yield Me(
            user_id=user.id,
            email=user.email,
            mfa=Mfa(store=SqlMfaStore(session), audit=SqlAuditLog(session)),
        )


MeDep = Annotated[Me, Depends(get_me)]


class MfaStatusResponse(BaseModel):
    authenticator: bool
    recovery_codes_left: int

    @classmethod
    def of(cls, status: MfaStatus) -> MfaStatusResponse:
        return cls(
            authenticator=status.authenticator, recovery_codes_left=status.recovery_codes_left
        )


class AuthenticatorSetupResponse(BaseModel):
    # Typed into an app by hand, or carried by the QR code (`uri`).
    key: str
    uri: str


class CodeBody(BaseModel):
    code: str = Field(min_length=6, max_length=20)


class RecoveryCodesResponse(BaseModel):
    # Shown once. Each works one time in place of a code from the app.
    recovery_codes: list[str]


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


@router.get("")
async def mfa_status(me: MeDep) -> MfaStatusResponse:
    return MfaStatusResponse.of(await me.mfa.status(me.user_id))


@router.post("/authenticator")
async def start_authenticator(me: MeDep, response: Response) -> AuthenticatorSetupResponse:
    """A new key for an authenticator app. It counts only after its first code."""
    _no_store(response)
    setup = await me.mfa.start(me.user_id, email=me.email)
    return AuthenticatorSetupResponse(key=setup.key, uri=setup.uri)


@router.post("/authenticator/confirm")
async def confirm_authenticator(
    body: CodeBody, me: MeDep, response: Response
) -> RecoveryCodesResponse:
    """Turn the authenticator on with its first code. Returns the recovery codes."""
    _no_store(response)
    return RecoveryCodesResponse(recovery_codes=await me.mfa.confirm(me.user_id, body.code))


@router.post("/recovery-codes")
async def replace_recovery_codes(
    body: CodeBody, me: MeDep, response: Response
) -> RecoveryCodesResponse:
    """New recovery codes; the old ones stop working. Needs a code from the app."""
    _no_store(response)
    return RecoveryCodesResponse(
        recovery_codes=await me.mfa.new_recovery_codes(me.user_id, body.code)
    )


@router.post("/authenticator/off")
async def turn_off_authenticator(body: CodeBody, me: MeDep) -> MfaStatusResponse:
    """Remove the authenticator and the recovery codes. Needs a current code."""
    await me.mfa.turn_off(me.user_id, body.code)
    return MfaStatusResponse.of(await me.mfa.status(me.user_id))
