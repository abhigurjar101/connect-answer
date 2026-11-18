"""The browser's edge: cookie sessions, the platform sign-in, and the proxy to the API
(ADR-003; blueprint 006, 015; decisions D6, D7).

Tokens never reach JavaScript. The browser holds one HttpOnly cookie; the BFF keeps the
tokens Hydra issued, refreshes them, and calls the API with `Authorization: Bearer`. The BFF
grants nothing itself: who may do what is decided by the API on every call.

    GET  /bff/login?return_to=/app        start a sign-in (PKCE) and go to Hydra
    GET  /bff/hydra/login                  Hydra asks who this is → the login page
    POST /bff/hydra/login                  the login page sends email, password, tenant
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

from connect.hosts.api.errors import install_error_handlers
from connect.hosts.bff.hydra import HydraClient, expires_soon, pkce_pair
from connect.hosts.bff.store import BffSession, BffStore
from connect.modules.identity.api.dependencies import (
    IdentityRuntime,
    build_handlers,
    sign_in_policy,
)
from connect.modules.identity.application.commands import SignInCommand
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.tenants.infrastructure.directory import SqlMembershipDirectory
from connect.modules.tenants.infrastructure.invitation_desk import SqlInvitationDesk
from connect.modules.tenants.infrastructure.registrar import SqlOrganizationRegistrar
from connect.modules.tenants.infrastructure.staff_repository import SqlOrganizationInvitationDesk
from connect.platform.auth.hydra import HydraTokenVerifier
from connect.platform.common.errors import (
    PermissionDeniedError,
    RateLimitedError,
    ServiceUnavailableError,
    UnauthorizedError,
)
from connect.platform.config.settings import Settings, load_settings
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import Databases, get_databases
from connect.platform.security.secrets import build_secret_box
from connect.platform.tenancy.context import apply_session_context
from connect.platform.tenancy.directory import ACCESSIBLE_STATUSES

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
    email: str = Field(max_length=320)
    password: str = Field(max_length=500)
    # The organization to sign in to, by key; needed only when the person is in several.
    tenant_key: str = Field(default="", max_length=40)


class Bff:
    """What the routes need, built once per process."""

    def __init__(
        self, settings: Settings, databases: Databases, hydra: HydraClient, store: BffStore
    ) -> None:
        self.settings = settings
        self.databases = databases
        self.hydra = hydra
        self.store = store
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
        directory=SqlMembershipDirectory,
        registrar=SqlOrganizationRegistrar,
        invitation_desk=SqlInvitationDesk,
        organization_invitation_desk=SqlOrganizationInvitationDesk,
    )


async def _tenant_keys(bff: Bff, tenant_ids: list[UUID]) -> dict[UUID, tuple[str, str]]:
    """Registry key and name of each tenant, for active tenants only."""
    if not tenant_ids:
        return {}
    session = bff.databases.control_plane()
    try:
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        rows = (
            await session.execute(
                text(
                    "SELECT id, key, name FROM tenants WHERE id = ANY(:ids) AND status = 'active'"
                ),
                {"ids": tenant_ids},
            )
        ).all()
        await session.rollback()
    finally:
        await session.close()
    return {row.id: (row.key, row.name) for row in rows}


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
        app.state.bff = Bff(resolved, databases, hydra, BffStore(databases.platform, box))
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

    @app.post("/bff/hydra/login")
    async def hydra_login_submit(request: Request, body: LoginBody, bff: BffDep) -> dict[str, Any]:
        runtime = _identity(bff)
        session = bff.databases.control_plane()
        try:
            handlers = build_handlers(session, runtime)
            client = request.client.host if request.client else ""
            result = await handlers.sign_in.execute(
                SignInCommand(
                    email=body.email,
                    password=body.password,
                    client_key=client,
                    user_agent=request.headers.get("user-agent", ""),
                )
            )
            await handlers.commit()
            if result.outcome == "throttled":
                raise RateLimitedError("too many attempts; try again later")
            if result.outcome == "unverified":
                raise PermissionDeniedError("confirm your email address first")
            if result.outcome != "signed_in" or result.user is None:
                raise UnauthorizedError("the email or password is not right")
            user_id = result.user.id
            access = [
                item
                for item in await handlers.directory.tenants_for(user_id)
                if item.lifecycle_status in ACCESSIBLE_STATUSES
            ]
            await session.commit()
        finally:
            await session.close()
        keys = await _tenant_keys(bff, [item.tenant_id for item in access])
        choices = [{"key": key, "name": name} for key, name in keys.values()]
        if not choices:
            raise PermissionDeniedError("your workspace is not ready yet; try again in a minute")
        chosen = body.tenant_key or (choices[0]["key"] if len(choices) == 1 else "")
        if chosen not in {item["key"] for item in choices}:
            return JSONResponse(  # type: ignore[return-value]
                status_code=409,
                content={
                    "error": {"code": "choose_tenant", "message": "choose an organization"},
                    "tenants": choices,
                },
            )
        redirect = await asyncio.to_thread(
            bff.hydra.accept_login,
            body.login_challenge,
            subject=str(user_id),
            tenant_key=chosen,
            amr=["pwd"],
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

    # The API, as the signed-in person

    @app.api_route("/bff/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def proxy(path: str, request: Request, bff: BffDep) -> Response:
        require_csrf(request)
        found = await current(request, bff)
        headers = {"authorization": f"Bearer {found.tokens.access_token}"}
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
