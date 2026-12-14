"""The browser's edge: cookie sessions, the platform sign-in, and the proxy to the API
(ADR-003; blueprint 006, 015; decisions D6, D7).

Tokens never reach JavaScript. The browser holds one HttpOnly cookie; the BFF keeps the
tokens Hydra issued, refreshes them, and calls the API with `Authorization: Bearer`. The BFF
grants nothing itself: who may do what is decided by the API on every call.

    GET  /bff/login?return_to=/app        start a sign-in (PKCE) and go to Hydra
    GET  /bff/hydra/login                  Hydra asks who this is → the login page
    POST /bff/hydra/login                  the login page sends email, password, tenant
    POST /bff/hydra/login/mfa              the code step, for people with an authenticator
    POST /bff/hydra/login/mfa/setup        two-step required and no authenticator: add one now
    POST /bff/hydra/login/mfa/setup/confirm  its first code turns it on and signs in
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

from connect.composition.identity.sign_in_codes import build_code_sender
from connect.hosts.api.errors import install_error_handlers
from connect.hosts.bff import mfa_ticket, passkey_ticket
from connect.hosts.bff.hydra import HydraClient, expires_soon, pkce_pair
from connect.hosts.bff.sign_in_extras import (
    code_sender_of,
    saml_blocks,
    sign_in_codes,
    single_sign_on_ready,
)
from connect.hosts.bff.sign_in_extras import router as sign_in_extras_router
from connect.hosts.bff.store import BffSession, BffStore
from connect.modules.identity.api.dependencies import (
    IdentityRuntime,
    accessible_by_id,
    accessible_organization,
    build_sign_in,
    organization_policy,
    organization_session,
    organizations_for_email,
    sign_in_policy,
)
from connect.modules.identity.application.commands import SignInCommand
from connect.modules.identity.application.mfa import FirstCode, Mfa, SignInSecondStep
from connect.modules.identity.application.passkeys import PasskeySignIn, new_challenge
from connect.modules.identity.application.services import SignInResult
from connect.modules.identity.domain.sign_in_settings import session_hours_for
from connect.modules.identity.infrastructure.administration import organization_sign_in_settings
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
from connect.platform.http_guard import HttpGuard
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

# The patient portal (`/public/portal/...`) has a session of its own, not a staff one. The
# API hands its token back in a header; the BFF keeps it in an HttpOnly cookie of its own and
# sends it on as a header, so the page never sees it.
PORTAL_PATH = "public/portal/"
PORTAL_SESSION_HEADER = "x-portal-session"
PORTAL_SET_SESSION_HEADER = "x-portal-session-set"


def portal_cookie_name(settings: Settings) -> str:
    return "connect-portal" if settings.env == "local" else "__Host-connect-portal"


# The doctor and facility portal (`/public/pro/...`) the same way, with its own cookie.
PRO_PATH = "public/pro/"
PRO_SESSION_HEADER = "x-pro-session"
PRO_SET_SESSION_HEADER = "x-pro-session-set"


def pro_cookie_name(settings: Settings) -> str:
    return "connect-pro" if settings.env == "local" else "__Host-connect-pro"


def _held_session(path: str, settings: Settings) -> tuple[str, str, str] | None:
    """For a portal path: its cookie, the header the API reads, the header it answers."""
    if path.startswith(PORTAL_PATH):
        return portal_cookie_name(settings), PORTAL_SESSION_HEADER, PORTAL_SET_SESSION_HEADER
    if path.startswith(PRO_PATH):
        return pro_cookie_name(settings), PRO_SESSION_HEADER, PRO_SET_SESSION_HEADER
    return None


def cookie_name(settings: Settings) -> str:
    # `__Host-` needs Secure, which plain-HTTP local development cannot set.
    return "connect-bff" if settings.env == "local" else "__Host-connect-bff"


# Other organizations this browser is signed in to (the Clients switcher). Each is a full
# session of its own, made by signing in to that organization with its own password,
# code or passkey; the browser only ever holds the opaque cookie values.
MAX_LINKED = 9


def linked_cookie_name(settings: Settings) -> str:
    return f"{cookie_name(settings)}-linked"


def adding_cookie_name(settings: Settings) -> str:
    """Set while a signed-in person signs in to one more organization."""
    return f"{cookie_name(settings)}-adding"


def linked_values(raw: str) -> list[str]:
    # Cookie values are URL-safe base64, which never has a dot.
    return [item for item in raw.split(".") if item][:MAX_LINKED]


class SwitchBody(BaseModel):
    # The organization code (D33) of one the browser is already signed in to.
    code: str = Field(max_length=40)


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


class MfaSetupBody(BaseModel):
    login_challenge: str = Field(max_length=4096)
    setup_ticket: str = Field(max_length=1000)


class MfaSetupConfirmBody(MfaSetupBody):
    # Six digits from the newly added app.
    code: str = Field(min_length=6, max_length=10)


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
    # The organization requires two-step sign-in and the person has no authenticator yet.
    needs_setup: bool = False
    # Second-step ways this person has: "app", "sms", "email".
    methods: tuple[str, ...] = ()
    # The organization requires single sign-on and this person is not the owner.
    saml_only: bool = False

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


async def session_length(bff: Bff, tenant_key: str) -> timedelta:
    """How long a sign-in to this organization lasts: its own setting, never longer than
    the platform's. The platform's when the organization cannot be read."""
    platform_hours = bff.settings.bff_session_absolute_hours
    try:
        record = await bff.databases.registry.by_key(tenant_key)
        async with organization_session(bff.settings, record.id) as session:
            rules = await organization_sign_in_settings(session)
    except Exception:
        log.warning("bff.session_length_unread")
        return bff.absolute
    return timedelta(hours=session_hours_for(rules, platform_hours))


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
    # The caller's address from a trusted proxy only, a body limit, and a log line with no
    # query string. Inside CORS, so a refusal gets CORS headers.
    app.add_middleware(HttpGuard, trusted_proxies=resolved.trusted_proxy_list)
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
        app.state.sign_in_code_sender = build_code_sender(resolved)
    app.include_router(sign_in_extras_router)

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
    async def login(
        request: Request, bff: BffDep, return_to: str = "/", add: bool = False
    ) -> RedirectResponse:
        """`add`: a signed-in person signs in to one more organization (the Clients
        switcher). The sign-in page is always shown, so it is that organization's own
        password or passkey that is checked; the current session is kept beside it."""
        verifier, challenge = pkce_pair()
        state = await bff.store.begin_login(
            verifier=verifier, return_to=safe_return_to(return_to, bff.settings)
        )
        adding = add and bool(request.cookies.get(cookie_name(bff.settings)))
        response = RedirectResponse(
            bff.hydra.authorize_url(
                state=state, challenge=challenge, prompt="login" if adding else ""
            ),
            status_code=303,
        )
        if adding:
            response.set_cookie(
                adding_cookie_name(bff.settings),
                "1",
                max_age=600,
                httponly=True,
                secure=bff.settings.env != "local",
                samesite="lax",
                path="/",
            )
        return response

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
    async def organization(code: str, bff: BffDep) -> dict[str, Any]:
        """The organization a code names, so the login page shows where the person is
        signing in before they type a password (blueprint 13 §2). One 404 for unknown,
        closed and not-yet-ready organizations."""
        record = await accessible_organization(bff.settings, code)
        async with organization_session(bff.settings, record.id) as session:
            sso = await single_sign_on_ready(session)
        return {"code": record.code, "name": record.name, "single_sign_on": sso}

    async def password_attempt(request: Request, body: LoginBody, record: TenantRecord) -> _Attempt:
        """Check the password in one organization's own database (D30). The attempt is
        recorded (and committed) whatever the outcome; the answer is decided after."""
        client = request.client.host if request.client else ""
        identity = _identity(get_bff(request))
        async with organization_session(get_bff(request).settings, record.id) as session:
            # The organization's own lockout count and two-step rule (its sign-in settings).
            rules = await organization_sign_in_settings(session)
            policy = organization_policy(identity.policy, rules)
            result = await build_sign_in(session, identity, policy=policy).execute(
                SignInCommand(
                    email=body.email,
                    password=body.password,
                    client_key=client,
                    user_agent=request.headers.get("user-agent", ""),
                )
            )
            role = None
            needs_code = False
            needs_setup = False
            methods: list[str] = []
            saml_only = False
            if result.outcome == "signed_in" and result.user is not None:
                role = await session.scalar(
                    text("SELECT role FROM user_role WHERE user_id = :user"),
                    {"user": result.user.id},
                )
                if await _mfa(session).required(result.user.id):
                    methods.append("app")
                channel = await sign_in_codes(session, code_sender_of(request)).active_channel(
                    result.user.id
                )
                if channel is not None:
                    methods.append(channel)
                needs_code = bool(methods)
                needs_setup = bool(rules and rules.require_two_step) and not needs_code
                saml_only = await saml_blocks(session, None if role is None else str(role))
        return _Attempt(
            record=record,
            result=result,
            role=role,
            needs_code=needs_code,
            needs_setup=needs_setup,
            methods=tuple(methods),
            saml_only=saml_only,
        )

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
        sso_only = [item for item in signed if item.saml_only]
        signed = [item for item in signed if not item.saml_only]
        if sso_only and not signed:
            raise PermissionDeniedError(
                "your organization signs in with single sign-on. Choose Sign in with your"
                " organization"
            )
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
            if "password_expired" in outcomes:
                raise PermissionDeniedError(
                    "your password has expired. Choose a new one with Forgot password"
                )
            raise UnauthorizedError("the email or password is not right")
        chosen = signed[0]
        record, result, needs_code = chosen.record, chosen.result, chosen.needs_code
        if result.user is None:  # signed_in says otherwise; kept for the type checker
            raise UnauthorizedError("the email or password is not right")
        if chosen.needs_setup:
            # The organization requires two-step sign-in and this person has no
            # authenticator yet: they add one now, and the sign-in finishes with its first
            # code. No session until then.
            ticket = mfa_ticket.issue(
                bff.box,
                mfa_ticket.Ticket(
                    tenant_id=record.id, tenant_key=record.key, user_id=result.user.id
                ),
                login_challenge=body.login_challenge,
                now=utcnow(),
                setup=True,
            )
            return {"mfa_setup_required": True, "setup_ticket": ticket}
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
            return {"mfa_required": True, "mfa_ticket": ticket, "methods": list(chosen.methods)}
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
            policy = organization_policy(
                sign_in_policy(bff.settings), await organization_sign_in_settings(session)
            )
            outcome = await SignInSecondStep(
                mfa=_mfa(session),
                events=SqlAuthEventLog(session),
                policy=policy,
                codes=sign_in_codes(session, code_sender_of(request)),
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

    def setup_ticket(bff: Bff, value: str, login_challenge: str) -> mfa_ticket.Ticket:
        found = mfa_ticket.read(
            bff.box, value, login_challenge=login_challenge, now=utcnow(), setup=True
        )
        if found is None:
            raise UnauthorizedError("this sign-in has expired. Start again")
        return found

    @app.post("/bff/hydra/login/mfa/setup")
    async def hydra_login_mfa_setup(body: MfaSetupBody, bff: BffDep) -> JSONResponse:
        """Two-step sign-in is required and the person has no authenticator: the key and
        QR code for their app. Asking again replaces a key that was never confirmed."""
        ticket = setup_ticket(bff, body.setup_ticket, body.login_challenge)
        async with organization_session(bff.settings, ticket.tenant_id) as session:
            user = await SqlUserRepository(session).get(ticket.user_id)
            if user is None or not user.is_active:
                raise UnauthorizedError("this sign-in has expired. Start again")
            started = await _mfa(session).start(user.id, email=user.email)
        return JSONResponse(
            {"key": started.key, "uri": started.uri}, headers={"Cache-Control": "no-store"}
        )

    @app.post("/bff/hydra/login/mfa/setup/confirm")
    async def hydra_login_mfa_setup_confirm(
        request: Request, body: MfaSetupConfirmBody, bff: BffDep
    ) -> JSONResponse:
        """The first code from the new app turns it on and finishes the sign-in. The ten
        recovery codes come back once. Wrong codes count like wrong passwords."""
        ticket = setup_ticket(bff, body.setup_ticket, body.login_challenge)
        client = request.client.host if request.client else ""
        codes: list[str] = []
        wrong = False
        async with organization_session(bff.settings, ticket.tenant_id) as session:
            policy = organization_policy(
                sign_in_policy(bff.settings), await organization_sign_in_settings(session)
            )
            outcome = await FirstCode(
                mfa=_mfa(session), events=SqlAuthEventLog(session), policy=policy
            ).execute(ticket.user_id, body.code, client_key=client)
            if outcome == "throttled":
                raise RateLimitedError("too many attempts; try again later")
            if isinstance(outcome, list):
                codes = outcome
            else:
                wrong = True
        if wrong:
            # Raised after the session committed, so the wrong code is counted.
            raise ValidationError("that code is not right. Check the time on your phone")
        redirect = await asyncio.to_thread(
            bff.hydra.accept_login,
            body.login_challenge,
            subject=str(ticket.user_id),
            tenant_key=ticket.tenant_key,
            amr=["pwd", "otp"],
        )
        return JSONResponse(
            {"redirect_to": redirect, "recovery_codes": codes},
            headers={"Cache-Control": "no-store"},
        )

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
            blocked = False
            if result.user is not None:
                role = await session.scalar(
                    text("SELECT role FROM user_role WHERE user_id = :user"),
                    {"user": result.user.id},
                )
                blocked = await saml_blocks(session, None if role is None else str(role))
        if blocked:
            raise PermissionDeniedError(
                "your organization signs in with single sign-on. Choose Sign in with your"
                " organization"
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
        request: Request, bff: BffDep, code: str = "", state: str = "", error: str = ""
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
            absolute=await session_length(bff, tenant_key),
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
        previous = request.cookies.get(cookie_name(bff.settings), "")
        linked = linked_values(request.cookies.get(linked_cookie_name(bff.settings), ""))
        if request.cookies.get(adding_cookie_name(bff.settings)):
            # One more organization: the session that was active stays, beside the others.
            keep = [
                value
                for value in dict.fromkeys([previous, *linked])
                if value and await bff.store.get(value, idle=bff.idle) is not None
            ][:MAX_LINKED]
            _set_linked(response, bff.settings, keep)
        else:
            # An ordinary sign-in ends every other session this browser held, so a
            # shared computer never carries one person's organizations to the next.
            for value in [previous, *linked]:
                await _end(bff, value)
            response.delete_cookie(linked_cookie_name(bff.settings), path="/")
        response.delete_cookie(adding_cookie_name(bff.settings), path="/")
        return response

    # The session

    async def current(request: Request, bff: Bff) -> BffSession:
        found = await bff.store.get(
            request.cookies.get(cookie_name(bff.settings), ""), idle=bff.idle
        )
        if found is None:
            raise UnauthorizedError("sign-in required")
        return await fresh(bff, found)

    async def fresh(bff: Bff, found: BffSession) -> BffSession:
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
        # Signing out signs out of every organization this browser held.
        for value in linked_values(request.cookies.get(linked_cookie_name(bff.settings), "")):
            await _end(bff, value)
        response = JSONResponse({"logout_url": logout_url})
        response.delete_cookie(cookie_name(bff.settings), path="/")
        response.delete_cookie(linked_cookie_name(bff.settings), path="/")
        return response

    # The Clients switcher and the agency overview. Each organization is asked with its
    # own session's token, so the API checks the person against that organization as for
    # any request; the browser names no tenant and holds no token.

    async def held(request: Request, bff: Bff) -> list[tuple[str, BffSession, bool]]:
        """Every live session this browser holds: (cookie value, session, active)."""
        found: list[tuple[str, BffSession, bool]] = []
        active = request.cookies.get(cookie_name(bff.settings), "")
        values = [active, *linked_values(request.cookies.get(linked_cookie_name(bff.settings), ""))]
        for value in dict.fromkeys(values):
            if not value:
                continue
            session = await bff.store.get(value, idle=bff.idle)
            if session is not None:
                found.append((value, await fresh(bff, session), value == active))
        if not found or not found[0][2]:
            raise UnauthorizedError("sign-in required")
        return found

    async def ask(request: Request, bff: Bff, session: BffSession, path: str) -> Any:
        client: httpx.AsyncClient = request.app.state.http
        try:
            answer = await client.get(
                f"{bff.settings.bff_api_url.rstrip('/')}/api/v1/{path}",
                headers={"authorization": f"Bearer {session.tokens.access_token}"},
            )
        except httpx.HTTPError:
            return None
        return answer.json() if answer.status_code == 200 else None

    async def organization_of(request: Request, bff: Bff, session: BffSession) -> dict[str, str]:
        me = await ask(request, bff, session, "auth/me")
        tenants = me.get("tenants") if isinstance(me, dict) else None
        if not isinstance(tenants, list) or len(tenants) != 1 or not isinstance(tenants[0], dict):
            return {}
        first: dict[str, Any] = tenants[0]
        return {
            "id": str(first.get("id", "")),
            "name": str(first.get("name", "")),
            "code": str(first.get("code", "")),
        }

    @app.get("/bff/organizations")
    async def organizations(request: Request, bff: BffDep) -> dict[str, Any]:
        """The organizations this browser is signed in to, the active one first."""
        items: list[dict[str, Any]] = []
        for _value, session, active in await held(request, bff):
            found = await organization_of(request, bff, session)
            if found:
                items.append({"name": found["name"], "code": found["code"], "active": active})
        return {"items": items}

    @app.post("/bff/switch")
    async def switch(request: Request, body: SwitchBody, bff: BffDep) -> JSONResponse:
        """Make another organization this browser is already signed in to the active one.
        Only sessions this browser holds can be chosen; anything else needs a sign-in."""
        require_csrf(request)
        sessions = await held(request, bff)
        wanted = body.code.strip().upper()
        target = ""
        for value, session, active in sessions:
            if active:
                continue
            found = await organization_of(request, bff, session)
            if found and found["code"].upper() == wanted:
                target = value
                break
        if not target:
            raise UnauthorizedError("sign in to that organization first")
        rest = [value for value, _session, _active in sessions if value != target]
        response = JSONResponse({"switched": True})
        response.set_cookie(
            cookie_name(bff.settings),
            target,
            httponly=True,
            secure=bff.settings.env != "local",
            samesite="lax",
            path="/",
        )
        _set_linked(response, bff.settings, rest)
        return response

    @app.get("/bff/agency")
    async def agency(request: Request, bff: BffDep) -> dict[str, Any]:
        """For each organization this browser is signed in to: live campaigns, sends
        today, replies needing a person and campaigns paused for deliverability. Each is
        read with that organization's own token; nothing is combined across them."""
        items: list[dict[str, Any]] = []
        for _value, session, active in await held(request, bff):
            found = await organization_of(request, bff, session)
            if not found:
                continue
            summary = await ask(
                request, bff, session, f"tenants/{found['id']}/sales-agent/agency-summary"
            )
            items.append(
                {
                    "name": found["name"],
                    "code": found["code"],
                    "active": active,
                    "summary": summary if isinstance(summary, dict) else None,
                }
            )
        return {"items": items}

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
            # The digital PIN, for a route that asks for it (platform/auth/digital_pin.py).
            "x-connect-pin",
        ):
            if name in request.headers:
                headers[name] = request.headers[name]
        held = _held_session(path, bff.settings)
        if held is not None and (held_token := request.cookies.get(held[0])):
            headers[held[1]] = held_token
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
        response = Response(
            content=upstream.content, status_code=upstream.status_code, headers=forwarded
        )
        if held is not None and held[2] in upstream.headers:
            token = upstream.headers[held[2]]
            if token:
                response.set_cookie(
                    held[0],
                    token,
                    httponly=True,
                    secure=bff.settings.env != "local",
                    samesite="lax",
                    path="/",
                )
            else:
                response.delete_cookie(held[0], path="/")
        elif held is not None and upstream.status_code == 401:
            response.delete_cookie(held[0], path="/")
        return response

    return app


def _set_linked(response: Response, settings: Settings, values: list[str]) -> None:
    if not values:
        response.delete_cookie(linked_cookie_name(settings), path="/")
        return
    response.set_cookie(
        linked_cookie_name(settings),
        ".".join(values[:MAX_LINKED]),
        httponly=True,
        secure=settings.env != "local",
        samesite="lax",
        path="/",
    )


async def _end(bff: Bff, cookie: str) -> None:
    """Sign one held session out: its refresh token revoked and its row deleted."""
    if not cookie:
        return
    found = await bff.store.get(cookie, idle=bff.idle)
    if found is None:
        return
    await asyncio.to_thread(bff.hydra.revoke, found.tokens.refresh_token)
    await bff.store.delete(found.id)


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
        # As the API: requests are logged by the app without the query string, and the app
        # decides which proxies to believe.
        access_log=False,
        proxy_headers=False,
    )
