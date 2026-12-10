"""SAML single sign-on and one-time codes by text or email, at the BFF (final parity).

    POST /bff/hydra/login/saml        start: the organization's identity provider address
    POST /bff/saml/{code}/acs         the identity provider posts the signed answer here
    GET  /bff/saml/{code}/metadata    our metadata, for the identity provider's setup
    POST /bff/hydra/login/mfa/send    send a sign-in code by text or email (after the password)

A SAML sign-in is remembered in the platform database by a hash of the RelayState it sent,
with the Hydra login challenge sealed and the request id the answer must name; it works once
and for ten minutes. The answer is checked in the organization's own database, and the
person must already have an account there with a role. Failures go back to the login page
with a general message; the reason is logged as a short word, never the assertion.
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import parse_qs, urlencode
from uuid import UUID

import structlog
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.hosts.bff import mfa_ticket
from connect.modules.identity.api.dependencies import (
    accessible_organization,
    organization_policy,
    organization_session,
    sign_in_policy,
)
from connect.modules.identity.application.mfa import Mfa, SignInSecondStep
from connect.modules.identity.application.ports import PasswordHasher
from connect.modules.identity.application.sign_in_codes import (
    CodeSender,
    SignInCodes,
    record_code_sent,
)
from connect.modules.identity.application.single_sign_on import SamlSignIn
from connect.modules.identity.domain.saml import REQUEST_LIFETIME
from connect.modules.identity.infrastructure.administration import organization_sign_in_settings
from connect.modules.identity.infrastructure.mfa_store import SqlMfaStore
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.repository import (
    SqlAuthEventLog,
    SqlUserRepository,
)
from connect.modules.identity.infrastructure.saml import (
    SignedSamlReader,
    authn_request_url,
    new_request_id,
    sp_addresses,
    sp_metadata,
)
from connect.modules.identity.infrastructure.sign_in_stores import (
    SqlAssertionLedger,
    SqlCodeMethodStore,
    SqlOneTimeCodeStore,
    SqlSamlSettingsStore,
    SqlSignInOptionsStore,
)
from connect.platform.common.errors import (
    NotFoundError,
    RateLimitedError,
    ServiceUnavailableError,
    UnauthorizedError,
)
from connect.platform.common.time import utcnow
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.tenancy.registry import TenantRecord

if TYPE_CHECKING:
    from connect.hosts.bff.app import Bff

log = structlog.get_logger()
router = APIRouter()

_HASHER = Argon2PasswordHasher()


def _bff(request: Request) -> Bff:
    found = getattr(request.app.state, "bff", None)
    if found is None:
        raise ServiceUnavailableError("the sign-in service is not configured")
    return cast("Bff", found)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sign_in_codes(
    session: AsyncSession, sender: CodeSender | None, hasher: PasswordHasher | None = None
) -> SignInCodes:
    return SignInCodes(
        methods=SqlCodeMethodStore(session),
        codes=SqlOneTimeCodeStore(session),
        sender=sender,
        hasher=hasher or _HASHER,
        options=SqlSignInOptionsStore(session),
        audit=SqlAuditLog(session),
    )


def code_sender_of(request: Request) -> CodeSender | None:
    return cast("CodeSender | None", getattr(request.app.state, "sign_in_code_sender", None))


async def saml_blocks(session: AsyncSession, role: str | None) -> bool:
    """The organization requires single sign-on and this person is not the owner, who
    keeps their password and passkeys so a broken identity provider cannot lock everyone
    out."""
    settings = await SqlSamlSettingsStore(session).get()
    return settings.ready and settings.require_saml and role != "owner"


async def single_sign_on_ready(session: AsyncSession) -> bool:
    return (await SqlSamlSettingsStore(session).get()).ready


# ---- one-time codes ------------------------------------------------------------------------


class CodeSendBody(BaseModel):
    login_challenge: str = Field(max_length=4096)
    mfa_ticket: str = Field(max_length=1000)


@router.post("/bff/hydra/login/mfa/send")
async def send_sign_in_code(request: Request, body: CodeSendBody) -> dict[str, Any]:
    """After the right password: send a code to the person's phone or email."""
    bff = _bff(request)
    ticket = mfa_ticket.read(
        bff.box, body.mfa_ticket, login_challenge=body.login_challenge, now=utcnow()
    )
    if ticket is None:
        raise UnauthorizedError("this sign-in has expired. Start again")
    client = request.client.host if request.client else ""
    async with organization_session(bff.settings, ticket.tenant_id) as session:
        policy = organization_policy(
            sign_in_policy(bff.settings), await organization_sign_in_settings(session)
        )
        events = SqlAuthEventLog(session)
        step = SignInSecondStep(
            mfa=Mfa(store=SqlMfaStore(session), audit=SqlAuditLog(session)),
            events=events,
            policy=policy,
        )
        if await step.locked(ticket.user_id, now=utcnow()):
            raise RateLimitedError("too many attempts; try again later")
        user = await SqlUserRepository(session).get(ticket.user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("this sign-in has expired. Start again")
        sent_to = await sign_in_codes(session, code_sender_of(request)).send_sign_in(
            user.id, email=user.email
        )
        await record_code_sent(events, user.id, client)
    return {"sent_to": sent_to}


# ---- SAML ----------------------------------------------------------------------------------


class SamlStartBody(BaseModel):
    login_challenge: str = Field(max_length=4096)
    organization: str = Field(max_length=40)


@router.post("/bff/hydra/login/saml")
async def start_saml(request: Request, body: SamlStartBody) -> dict[str, str]:
    """Where to send the browser: the organization's identity provider, with our request."""
    bff = _bff(request)
    record = await accessible_organization(bff.settings, body.organization)
    async with organization_session(bff.settings, record.id) as session:
        config = await SqlSamlSettingsStore(session).get()
    if not config.ready:
        raise NotFoundError("single sign-on is not set up for this organization")
    entity, acs, _metadata = sp_addresses(bff.settings.bff_public_url, record.code)
    relay = secrets.token_urlsafe(32)
    request_id = new_request_id()
    now = utcnow()
    async with bff.databases.platform() as session:
        await session.execute(
            text(
                "INSERT INTO bff_saml_request (relay_hash, tenant_id, request_id,"
                " login_challenge_sealed, created_at)"
                " VALUES (:relay, :tenant, :request, :challenge, :now)"
            ),
            {
                "relay": _hash(relay),
                "tenant": record.id,
                "request": request_id,
                "challenge": bff.box.encrypt(body.login_challenge),
                "now": now,
            },
        )
        await session.execute(
            text("DELETE FROM bff_saml_request WHERE created_at < :old"),
            {"old": now - REQUEST_LIFETIME},
        )
        await session.commit()
    return {
        "redirect_to": authn_request_url(
            idp_sso_url=config.idp_sso_url,
            sp_entity_id=entity,
            acs_url=acs,
            request_id=request_id,
            relay_state=relay,
            now=now,
        )
    }


def _back_to_login(request: Request, error: str) -> RedirectResponse:
    bff = _bff(request)
    return RedirectResponse(
        f"{bff.settings.login_page_url}?{urlencode({'error': error})}", status_code=303
    )


async def _take_request(bff: Bff, relay: str) -> tuple[UUID, str, str] | None:
    async with bff.databases.platform() as session:
        row = (
            await session.execute(
                text(
                    "DELETE FROM bff_saml_request WHERE relay_hash = :relay"
                    " RETURNING tenant_id, request_id, login_challenge_sealed, created_at"
                ),
                {"relay": _hash(relay)},
            )
        ).one_or_none()
        await session.commit()
    if row is None or row.created_at < utcnow() - REQUEST_LIFETIME:
        return None
    return row.tenant_id, str(row.request_id), bff.box.decrypt(row.login_challenge_sealed)


@router.post("/bff/saml/{code}/acs")
async def saml_acs(code: str, request: Request) -> RedirectResponse:
    """The identity provider's answer (HTTP-POST binding)."""
    bff = _bff(request)
    fields = parse_qs((await request.body()).decode("utf-8", errors="replace"))
    response = (fields.get("SAMLResponse") or [""])[0]
    relay = (fields.get("RelayState") or [""])[0]
    if not response or not relay:
        return _back_to_login(request, "sso_failed")
    taken = await _take_request(bff, relay)
    if taken is None:
        log.warning("bff.saml_rejected", reason="unknown_request")
        return _back_to_login(request, "sso_failed")
    tenant_id, request_id, login_challenge = taken
    try:
        record: TenantRecord = await accessible_organization(bff.settings, code)
    except Exception:
        return _back_to_login(request, "sso_failed")
    if record.id != tenant_id:
        log.warning("bff.saml_rejected", reason="organization")
        return _back_to_login(request, "sso_failed")
    entity, acs, _metadata = sp_addresses(bff.settings.bff_public_url, record.code)
    client = request.client.host if request.client else ""
    role = None
    async with organization_session(bff.settings, tenant_id) as session:
        result = await SamlSignIn(
            settings=SqlSamlSettingsStore(session),
            reader=SignedSamlReader(),
            ledger=SqlAssertionLedger(session),
            users=SqlUserRepository(session),
            events=SqlAuthEventLog(session),
            audit=SqlAuditLog(session),
        ).execute(
            response, sp_entity_id=entity, acs_url=acs, request_id=request_id, client_key=client
        )
        if result.user is not None:
            role = await session.scalar(
                text("SELECT role FROM user_role WHERE user_id = :user"),
                {"user": result.user.id},
            )
    if result.outcome == "no_account" or (result.outcome == "passed" and role is None):
        return _back_to_login(request, "sso_no_account")
    if result.outcome != "passed" or result.user is None:
        log.warning("bff.saml_rejected", reason=result.reason[:40])
        return _back_to_login(request, "sso_failed")
    redirect = await asyncio.to_thread(
        bff.hydra.accept_login,
        login_challenge,
        subject=str(result.user.id),
        tenant_key=record.key,
        # Signed in by the organization's own identity provider (federated).
        amr=["fed"],
    )
    return RedirectResponse(redirect, status_code=303)


@router.get("/bff/saml/{code}/metadata")
async def saml_metadata(code: str, request: Request) -> Response:
    bff = _bff(request)
    record = await accessible_organization(bff.settings, code)
    entity, acs, _metadata = sp_addresses(bff.settings.bff_public_url, record.code)
    return Response(
        sp_metadata(sp_entity_id=entity, acs_url=acs), media_type="application/samlmetadata+xml"
    )
