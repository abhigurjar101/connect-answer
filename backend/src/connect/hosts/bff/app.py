"""The browser's edge: cookie sessions, the platform sign-in, and the proxy to the API
(ADR-003; blueprint 006, 015; decisions D6, D7).

Tokens never reach JavaScript. The browser holds one HttpOnly cookie; the BFF keeps the
tokens Hydra issued, refreshes them, and calls the API with `Authorization: Bearer`. The BFF
grants nothing itself: who may do what is decided by the API on every call.

    GET  /bff/login?return_to=/app        start a sign-in (PKCE) and go to Hydra
    GET  /bff/hydra/login                  Hydra asks who this is → the login page
    POST /bff/hydra/login                  the login page sends email, password, tenant
    POST /bff/hydra/login/mfa              the code step, for people with an authenticator
    POST /bff/hydra/login/passkey/options  ask the browser for a passkey
    POST /bff/hydra/login/passkey          sign in with the passkey alone
    GET  /bff/hydra/consent                first-party: consent granted, tenant put in tokens
    GET  /bff/hydra/logout                 Hydra's logout step
    GET  /bff/callback                     code → tokens → session cookie
    GET  /bff/session                      who is signed in
    POST /bff/logout                       end the session (CSRF header required)
    POST /bff/backchannel-logout           Hydra ended a session
    *    /bff/api/{path}                   the API, as the signed-in person
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

import httpx
import structlog
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.hosts.api.errors import install_error_handlers
from connect.hosts.bff import mfa_ticket, passkey_ticket
from connect.hosts.bff.hydra import HydraClient, expires_soon, pkce_pair
from connect.hosts.bff.store import BffSession, BffStore
from connect.modules.identity.api.dependencies import (
    IdentityRuntime,
    accessible_by_id,
    accessible_organization,
    build_sign_in,
    organization_session,
    organizations_for_email,
    sign_in_policy,
)
from connect.modules.identity.application.commands import SignInCommand
from connect.modules.identity.application.mfa import Mfa, SignInSecondStep
from connect.modules.identity.application.passkeys import PasskeySignIn, new_challenge
from connect.modules.identity.application.services import SignInResult
from connect.modules.identity.infrastructure.mfa_store import SqlMfaStore
from connect.modules.identity.infrastructure.passkey_store import SqlPasskeyStore
from connect.modules.identity.infrastructure.passkey_verifier import passkey_verifier
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.repository import (
    SqlAuthEventLog,
    SqlUserRepository,
)
from connect.modules.tenants.infrastructure.invitation_desk import SqlInvitationDesk
from connect.modules.tenants.infrastructure.registrar import SqlOrganizationRegistrar
from connect.modules.tenants.infrastructure.staff_repository import SqlOrganizationInvitationDesk
from connect.platform.auth.hydra import HydraTokenVerifier
from connect.platform.common.errors import (
    PermissionDeniedError,
    RateLimitedError,
    ServiceUnavailableError,
    UnauthorizedError,
    ValidationError,
)
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings, load_settings
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import Databases, get_databases
from connect.platform.persistence.sign_in_directory import organization_for_passkey
from connect.platform.security.secrets import SecretBox, build_secret_box
from connect.platform.tenancy.registry import TenantRecord

log = structlog.get_logger()

CSRF_HEADER = "x-connect-bff"
_FORWARDED_RESPONSE_HEADERS = (
    "content-type",
    "retry-after",
    "content-disposition",
    "cache-control",
)
_UNSAFE = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def cookie_name(settings: Settings) -> str:
    # `__Host-` needs Secure, which plain-HTTP local development cannot set.
    return "connect-bff" if settings.env == "local" else "__Host-connect-bff"


def safe_return_to(value: str, settings: Settings) -> str:
    """A relative path, or an address on one of our own web origins; anything else goes home."""
    if value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value
    parts = urlsplit(value)
    origin = f"{parts.scheme}://{parts.netloc}"
    if parts.scheme in ("http", "https") and origin in settings.cors_origin_list:
        return value
    return "/"


class LoginBody(BaseModel):
    # Hydra v26 challenges are long encrypted values (about 1.8 KB).
    login_challenge: str = Field(max_length=4096)
    # Optional (D41): without it, the organizations come from the email. With it (an
    # organization code, D33), only that one is asked: the choice after a password that is
    # right in more than one, or a person who typed their code.
    organization: str = Field(default="", max_length=40)
    email: str = Field(max_length=320)
    password: str = Field(max_length=500)


class MfaBody(BaseModel):
    login_challenge: str = Field(max_length=4096)
    mfa_ticket: str = Field(max_length=1000)
    # Six digits from the app, or a recovery code such as "abcde-fghjk".
    code: str = Field(min_length=6, max_length=20)


class PasskeyOptionsBody(BaseModel):
    login_challenge: str = Field(max_length=4096)
    # Not needed (D41): the passkey itself says which organization it belongs to.
    organization: str = Field(default="", max_length=40)


class PasskeyBody(BaseModel):
    login_challenge: str = Field(max_length=4096)
    passkey_ticket: str = Field(max_length=1000)
    # The browser's PublicKeyCredential (an assertion) as JSON.
    credential: dict[str, Any]


def _mfa(session: AsyncSession) -> Mfa:
    return Mfa(store=SqlMfaStore(session), audit=SqlAuditLog(session))


@dataclass(frozen=True, slots=True)
class _Attempt:
    """A password checked in one organization's database."""

    record: TenantRecord
    result: SignInResult
    role: str | None
    needs_code: bool

    @property
    def signed_in(self) -> bool:
        return (
            self.result.outcome == "signed_in"
            and self.result.user is not None
            and self.role is not None
        )


class Bff:
    """What the routes need, built once per process."""

    def __init__(
        self,
        settings: Settings,
        databases: Databases,
        hydra: HydraClient,
        store: BffStore,
        box: SecretBox,
    ) -> None:
        self.settings = settings
        self.databases = databases
        self.hydra = hydra
        self.store = store
        # Signs the ticket between the password and code steps of a sign-in (D39).
        self.box = box
        self.idle = timedelta(minutes=settings.bff_session_idle_minutes)
        self.absolute = timedelta(hours=settings.bff_session_absolute_hours)


def get_bff(request: Request) -> Bff:
    found = getattr(request.app.state, "bff", None)
    if not isinstance(found, Bff):
        raise ServiceUnavailableError("the sign-in service is not configured")
    return found


BffDep = Annotated[Bff, Depends(get_bff)]


def _identity(bff: Bff) -> IdentityRuntime:
    """The same identity pieces the API uses: one password check and one lockout policy."""
    return IdentityRuntime(
        hasher=Argon2PasswordHasher(),
        policy=sign_in_policy(bff.settings),
        registrar=SqlOrganizationRegistrar,
        invitation_desk=SqlInvitationDesk,
        organization_invitation_desk=SqlOrganizationInvitationDesk,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or load_settings()
    configure_logging(resolved)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        app.state.http = httpx.AsyncClient(timeout=30.0)
        try:
            yield
        finally:
            await app.state.http.aclose()

    app = FastAPI(title="Connect Answer BFF", version="0.1.0", openapi_url=None, lifespan=lifespan)
    install_error_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        # Only our own origins may call, so the headers they send are allowed as asked.
        allow_headers=["*"],
    )
    box = build_secret_box(resolved.secret_key)
    if resolved.hydra_public_url and resolved.bff_client_secret and box is not None:
        databases = get_databases(resolved)
        hydra = HydraClient(
            public_url=resolved.hydra_public_url,
            admin_url=resolved.hydra_admin_url,
            client_id=resolved.bff_client_id,
            client_secret=resolved.bff_client_secret,
            redirect_uri=f"{resolved.bff_public_url.rstrip('/')}/bff/callback",
        )
        app.state.bff = Bff(resolved, databases, hydra, BffStore(databases.platform, box), box)
        app.state.backchannel = HydraTokenVerifier(issuer=resolved.hydra_public_url)

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "live"}

    @app.get("/health/ready")
    async def ready(bff: BffDep) -> dict[str, str]:
        async with bff.databases.platform() as session:
            await session.execute(text("SELECT 1"))
        return {"status": "ready"}

    # Signing in. Hydra's admin and token endpoints are called through a blocking client,
    # so those calls run in a worker thread.

    @app.get("/bff/login")
    async def login(bff: BffDep, return_to: str = "/") -> RedirectResponse:
        verifier, challenge = pkce_pair()
        state = await bff.store.begin_login(
            verifier=verifier, return_to=safe_return_to(return_to, bff.settings)
        )
        return RedirectResponse(
            bff.hydra.authorize_url(state=state, challenge=challenge), status_code=303
        )

    @app.get("/bff/hydra/login")
    async def hydra_login(bff: BffDep, login_challenge: str) -> RedirectResponse:
        found = await asyncio.to_thread(bff.hydra.login_request, login_challenge)
        if found.get("skip"):
            # Hydra remembers this person: carry on with the same tenant.
            context = found.get("context") or {}
            tenant = str(context.get("tid", "")) if isinstance(context, dict) else ""
            redirect = await asyncio.to_thread(
                bff.hydra.accept_login,
                login_challenge,
                subject=str(found["subject"]),
                tenant_key=tenant,
                amr=["pwd"],
            )
            return RedirectResponse(redirect, status_code=303)
        query = urlencode({"login_challenge": login_challenge})
        return RedirectResponse(f"{bff.settings.login_page_url}?{query}", status_code=303)

    @app.get("/bff/organization")
    async def organization(code: str, bff: BffDep) -> dict[str, str]:
        """The organization a code names, so the login page shows where the person is
        signing in before they type a password (blueprint 13 §2). One 404 for unknown,
        closed and not-yet-ready organizations."""
        record = await accessible_organization(bff.settings, code)
        return {"code": record.code, "name": record.name}

    async def password_attempt(request: Request, body: LoginBody, record: TenantRecord) -> _Attempt:
        """Check the password in one organization's own database (D30). The attempt is
        recorded (and committed) whatever the outcome; the answer is decided after."""
        client = request.client.host if request.client else ""
        async with organization_session(get_bff(request).settings, record.id) as session:
            result = await build_sign_in(session, _identity(get_bff(request))).execute(
                SignInCommand(
                    email=body.email,
                    password=body.password,
                    client_key=client,
                    user_agent=request.headers.get("user-agent", ""),
                )
            )
            role = None
            needs_code = False
            if result.outcome == "signed_in" and result.user is not None:
                role = await session.scalar(
                    text("SELECT role FROM user_role WHERE user_id = :user"),
                    {"user": result.user.id},
                )
                needs_code = await _mfa(session).required(result.user.id)
        return _Attempt(record=record, result=result, role=role, needs_code=needs_code)

    @app.post("/bff/hydra/login")
    async def hydra_login_submit(request: Request, body: LoginBody, bff: BffDep) -> dict[str, Any]:
        if body.organization.strip():
            records = [await accessible_organization(bff.settings, body.organization)]
        else:
            # No code (D41): every open organization where this email has an account. The
            # password is checked in each; nothing is said about any of them until it is right.
            records = await organizations_for_email(bff.settings, body.email)
        if not records:
            # The same work as a real check, so an unknown email answers no faster.
            await asyncio.to_thread(Argon2PasswordHasher().burn, body.password)
            raise UnauthorizedError("the email or password is not right")
        attempts = [await password_attempt(request, body, record) for record in records]
        signed = [item for item in attempts if item.signed_in]
        if len(signed) > 1:
            # The password is right in more than one organization: the person picks, and the
            # page sends the same password again with that organization's code.
            return {
                "choose_organization": True,
                "organizations": [
                    {"code": item.record.code, "name": item.record.name} for item in signed
                ],
            }
        if not signed:
            outcomes = {item.result.outcome for item in attempts}
            if "throttled" in outcomes:
                raise RateLimitedError("too many attempts; try again later")
            if "unverified" in outcomes:
                raise PermissionDeniedError("confirm your email address first")
            raise UnauthorizedError("the email or password is not right")
        chosen = signed[0]
        record, result, needs_code = chosen.record, chosen.result, chosen.needs_code
        if result.user is None:  # signed_in says otherwise; kept for the type checker
            raise UnauthorizedError("the email or password is not right")
        if needs_code:
            # The password was right; the code step decides (D39). No session yet.
            ticket = mfa_ticket.issue(
                bff.box,
                mfa_ticket.Ticket(
                    tenant_id=record.id, tenant_key=record.key, user_id=result.user.id
                ),
                login_challenge=body.login_challenge,
                now=utcnow(),
            )
            return {"mfa_required": True, "mfa_ticket": ticket}
        redirect = await asyncio.to_thread(
            bff.hydra.accept_login,
            body.login_challenge,
            subject=str(result.user.id),
            tenant_key=record.key,
            amr=["pwd"],
        )
        return {"redirect_to": redirect}

    @app.post("/bff/hydra/login/mfa")
    async def hydra_login_mfa(request: Request, body: MfaBody, bff: BffDep) -> dict[str, Any]:
        """The code step: a code from the authenticator app, or a recovery code."""
        ticket = mfa_ticket.read(
            bff.box, body.mfa_ticket, login_challenge=body.login_challenge, now=utcnow()
        )
        if ticket is None:
            raise UnauthorizedError("this sign-in has expired. Start again")
        client = request.client.host if request.client else ""
        async with organization_session(bff.settings, ticket.tenant_id) as session:
            outcome = await SignInSecondStep(
                mfa=_mfa(session),
                events=SqlAuthEventLog(session),
                policy=sign_in_policy(bff.settings),
            ).execute(ticket.user_id, body.code, client_key=client)
        if outcome == "throttled":
            raise RateLimitedError("too many attempts; try again later")
        if outcome != "passed":
            raise UnauthorizedError("that code is not right")
        redirect = await asyncio.to_thread(
            bff.hydra.accept_login,
            body.login_challenge,
            subject=str(ticket.user_id),
            tenant_key=ticket.tenant_key,
            amr=["pwd", "otp"],
        )
        return {"redirect_to": redirect}

    @app.post("/bff/hydra/login/passkey/options")
    async def hydra_login_passkey_options(body: PasskeyOptionsBody, bff: BffDep) -> dict[str, Any]:
        """What the browser needs to sign in with a passkey (D40). The organization is not
        needed (D41): the passkey the person picks says which it is."""
        record = (
            await accessible_organization(bff.settings, body.organization)
            if body.organization.strip()
            else None
        )
        verifier = passkey_verifier(bff.settings)
        challenge = new_challenge()
        ticket = passkey_ticket.issue(
            bff.box,
            passkey_ticket.Ticket(
                tenant_id=record.id if record else None,
                tenant_key=record.key if record else "",
                challenge=challenge,
            ),
            login_challenge=body.login_challenge,
            now=utcnow(),
        )
        return {"options": verifier.request_options(challenge=challenge), "passkey_ticket": ticket}

    @app.post("/bff/hydra/login/passkey")
    async def hydra_login_passkey(
        request: Request, body: PasskeyBody, bff: BffDep
    ) -> dict[str, Any]:
        """Sign in with a passkey. The device checked the person (fingerprint, face or PIN),
        so neither a password nor a code from an app is asked for."""
        ticket = passkey_ticket.read(
            bff.box, body.passkey_ticket, login_challenge=body.login_challenge, now=utcnow()
        )
        if ticket is None:
            raise UnauthorizedError("this sign-in has expired. Start again")
        client = request.client.host if request.client else ""
        not_set_up = UnauthorizedError("that passkey is not set up for Connect Answer")
        tenant_id, tenant_key = ticket.tenant_id, ticket.tenant_key
        if tenant_id is None:
            # Which organization this passkey belongs to (D41).
            try:
                credential_id = passkey_verifier(bff.settings).credential_id(body.credential)
            except ValidationError as exc:
                raise not_set_up from exc
            found = await organization_for_passkey(bff.databases.control_plane, credential_id)
            record = await accessible_by_id(bff.settings, found) if found else None
            if record is None:
                raise not_set_up
            tenant_id, tenant_key = record.id, record.key
        role = None
        async with organization_session(bff.settings, tenant_id) as session:
            result = await PasskeySignIn(
                store=SqlPasskeyStore(session),
                verifier=passkey_verifier(bff.settings),
                users=SqlUserRepository(session),
                events=SqlAuthEventLog(session),
                policy=sign_in_policy(bff.settings),
            ).execute(body.credential, challenge=ticket.challenge, client_key=client)
            if result.user is not None:
                role = await session.scalar(
                    text("SELECT role FROM user_role WHERE user_id = :user"),
                    {"user": result.user.id},
                )
        if result.outcome == "throttled":
            raise RateLimitedError("too many attempts; try again later")
        if result.outcome != "passed" or result.user is None or role is None:
            raise not_set_up
        redirect = await asyncio.to_thread(
            bff.hydra.accept_login,
            body.login_challenge,
            subject=str(result.user.id),
            tenant_key=tenant_key,
            # Proof of a device key plus the device's own check of the person (RFC 8176).
            amr=["hwk", "user"],
        )
        return {"redirect_to": redirect}

    @app.get("/bff/hydra/consent")
    async def hydra_consent(bff: BffDep, consent_challenge: str) -> RedirectResponse:
        found = await asyncio.to_thread(bff.hydra.consent_request, consent_challenge)
        redirect = await asyncio.to_thread(bff.hydra.accept_consent, consent_challenge, found)
        return RedirectResponse(redirect, status_code=303)

    @app.get("/bff/hydra/logout")
    async def hydra_logout(bff: BffDep, logout_challenge: str) -> RedirectResponse:
        redirect = await asyncio.to_thread(bff.hydra.accept_logout, logout_challenge)
        return RedirectResponse(redirect, status_code=303)

    @app.get("/bff/hydra/error")
    def hydra_error(bff: BffDep, error: str = "") -> RedirectResponse:
        log.warning("bff.hydra_error", error=error[:80])
        query = urlencode({"error": "signin_failed"})
        return RedirectResponse(f"{bff.settings.login_page_url}?{query}", status_code=303)

    @app.get("/bff/callback")
    async def callback(
        bff: BffDep, code: str = "", state: str = "", error: str = ""
    ) -> RedirectResponse:
        pending = await bff.store.take_login(state) if state else None
        if error or not code or pending is None:
            return RedirectResponse(
                f"{bff.settings.login_page_url}?error=signin_failed", status_code=303
            )
        verifier, return_to = pending
        tokens = await asyncio.to_thread(bff.hydra.exchange, code=code, verifier=verifier)
        claims = bff.hydra.claims(tokens.access_token)
        ext = claims.get("ext") if isinstance(claims.get("ext"), dict) else {}
        tenant_key = str(claims.get("tid") or (ext or {}).get("tid") or "")
        id_claims = bff.hydra.claims(tokens.id_token) if tokens.id_token else {}
        cookie = await bff.store.create(
            user_id=UUID(str(claims["sub"])),
            tenant_key=tenant_key,
            hydra_sid=str(id_claims.get("sid", "")),
            tokens=tokens,
            absolute=bff.absolute,
        )
        if return_to.startswith("/") and bff.settings.bff_app_url:
            return_to = bff.settings.bff_app_url.rstrip("/") + return_to
        response = RedirectResponse(return_to, status_code=303)
        response.set_cookie(
            cookie_name(bff.settings),
            cookie,
            httponly=True,
            secure=bff.settings.env != "local",
            samesite="lax",
            path="/",
        )
        return response

    # The session

    async def current(request: Request, bff: Bff) -> BffSession:
        found = await bff.store.get(
            request.cookies.get(cookie_name(bff.settings), ""), idle=bff.idle
        )
        if found is None:
            raise UnauthorizedError("sign-in required")
        if expires_soon(found.tokens.access_expires_at):
            tokens = await asyncio.to_thread(bff.hydra.refresh, found.tokens.refresh_token)
            await bff.store.replace_tokens(found.id, tokens)
            found = BffSession(
                id=found.id,
                user_id=found.user_id,
                tenant_key=found.tenant_key,
                hydra_sid=found.hydra_sid,
                tokens=tokens,
                last_seen_at=found.last_seen_at,
                absolute_expires_at=found.absolute_expires_at,
            )
        return found

    def require_csrf(request: Request) -> None:
        if request.method in _UNSAFE and request.headers.get(CSRF_HEADER) != "1":
            raise PermissionDeniedError("missing the X-Connect-Bff header")

    @app.get("/bff/session")
    async def session_info(request: Request, bff: BffDep) -> dict[str, Any]:
        found = await current(request, bff)
        return {
            "authenticated": True,
            "user_id": str(found.user_id),
            "tenant_key": found.tenant_key,
            "expires_at": found.absolute_expires_at.isoformat(),
        }

    @app.post("/bff/logout")
    async def logout(request: Request, bff: BffDep) -> JSONResponse:
        require_csrf(request)
        found = await bff.store.get(
            request.cookies.get(cookie_name(bff.settings), ""), idle=bff.idle
        )
        logout_url = bff.settings.login_page_url
        if found is not None:
            await asyncio.to_thread(bff.hydra.revoke, found.tokens.refresh_token)
            await bff.store.delete(found.id)
            logout_url = bff.hydra.logout_url(
                id_token=found.tokens.id_token,
                post_logout_redirect_uri=f"{bff.settings.bff_public_url.rstrip('/')}/bff/logged-out",
            )
        response = JSONResponse({"logout_url": logout_url})
        response.delete_cookie(cookie_name(bff.settings), path="/")
        return response

    @app.get("/bff/logged-out")
    def logged_out(bff: BffDep) -> RedirectResponse:
        """Where Hydra sends the browser after signing out; on to the web app."""
        return RedirectResponse(bff.settings.cors_origin_list[0] + "/", status_code=303)

    @app.post("/bff/backchannel-logout")
    async def backchannel_logout(request: Request, bff: BffDep) -> Response:
        """OIDC back-channel logout: a form with one `logout_token` field."""
        fields = parse_qs((await request.body()).decode("utf-8", errors="replace"))
        logout_token = (fields.get("logout_token") or [""])[0]
        verifier: HydraTokenVerifier = request.app.state.backchannel
        try:
            sid, user_id = verifier.verify_logout(logout_token, audience=bff.settings.bff_client_id)
        except UnauthorizedError:
            return Response(status_code=400)
        await bff.store.delete_for(hydra_sid=sid, user_id=None if sid else user_id)
        return Response(status_code=200)

    # The API, as the signed-in person, or as nobody for the signed-out account pages
    # (forgot and reset password, register, verify email, invitations). The BFF grants
    # nothing: without a session the call goes on without a token and the API answers 401
    # wherever sign-in is needed.

    @app.api_route("/bff/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def proxy(path: str, request: Request, bff: BffDep) -> Response:
        require_csrf(request)
        try:
            found: BffSession | None = await current(request, bff)
        except UnauthorizedError:
            found = None
        headers: dict[str, str] = {}
        if found is not None:
            headers["authorization"] = f"Bearer {found.tokens.access_token}"
        # The API checks where a change came from, and counts attempts per caller address.
        origin = request.headers.get("origin", "")
        if origin in bff.settings.cors_origin_list:
            headers["origin"] = origin
        if request.client:
            headers["x-forwarded-for"] = request.client.host
        for name in (
            "content-type",
            "idempotency-key",
            "if-match",
            "accept",
            "x-client-version",
            "x-client-platform",
            "x-request-id",
        ):
            if name in request.headers:
                headers[name] = request.headers[name]
        body = await request.body()
        client: httpx.AsyncClient = request.app.state.http
        try:
            upstream = await client.request(
                request.method,
                f"{bff.settings.bff_api_url.rstrip('/')}/api/v1/{path}",
                params=list(request.query_params.multi_items()),
                content=body,
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError("the service is unavailable for a moment") from exc
        forwarded = {
            k: v for k, v in upstream.headers.items() if k.lower() in _FORWARDED_RESPONSE_HEADERS
        }
        return Response(
            content=upstream.content, status_code=upstream.status_code, headers=forwarded
        )

    return app


def main() -> None:
    import uvicorn

    settings = load_settings()
    port = settings.http_port or int(urlsplit(settings.bff_public_url).port or 8010)
    uvicorn.run(
        "connect.hosts.bff.app:create_app",
        factory=True,
        host="0.0.0.0",
        port=port,
        workers=settings.http_workers,
        timeout_keep_alive=5,
    )
