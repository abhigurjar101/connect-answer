"""FastAPI application factory."""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from connect.hosts.ai import build_writer
from connect.hosts.api.errors import install_error_handlers
from connect.hosts.api.health import readiness
from connect.hosts.api.health import router as health_router
from connect.hosts.email import build_email_sender
from connect.hosts.mail import build_microsoft_mail
from connect.hosts.payments import (
    audit_recorder,
    build_payments,
    has_employee,
    member_role,
    setup_check,
)
from connect.integrations.email.google import GoogleMailClient
from connect.integrations.llm.anthropic.client import AnthropicLanguageModel
from connect.integrations.telephony.vapi.client import VapiVoiceAgent
from connect.integrations.web.pages import SafePageReader
from connect.modules.concierge.api.dependencies import ConciergeHandlers, build_handlers
from connect.modules.concierge.api.routes import router as concierge_router
from connect.modules.concierge.infrastructure.email_notifier import EmailLeadNotifier
from connect.modules.concierge.infrastructure.lead_store import SqlLeadStore
from connect.modules.concierge.infrastructure.voice_call_log import SqlVoiceCallLog
from connect.modules.identity.api.dependencies import IdentityRuntime, sign_in_policy
from connect.modules.identity.api.routes import router as identity_router
from connect.modules.identity.infrastructure.authenticator import SqlSessionAuthenticator
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.people import SqlPeopleDirectory
from connect.modules.identity.infrastructure.token_resolver import SqlTokenPrincipalResolver
from connect.modules.outreach.api.brain_routes import router as outreach_brain_router
from connect.modules.outreach.api.dependencies import OutreachRuntime
from connect.modules.outreach.api.email_routes import router as outreach_email_router
from connect.modules.outreach.api.mailbox_routes import public_router as outreach_public_router
from connect.modules.outreach.api.mailbox_routes import router as outreach_mailbox_router
from connect.modules.outreach.api.reply_routes import router as outreach_reply_router
from connect.modules.outreach.api.report_routes import public_router as outreach_track_router
from connect.modules.outreach.api.report_routes import router as outreach_report_router
from connect.modules.outreach.api.routes import router as outreach_router
from connect.modules.plans.api.dependencies import PlansRuntime
from connect.modules.plans.api.routes import client_router as billing_client_router
from connect.modules.plans.api.routes import employees_router
from connect.modules.plans.api.routes import staff_router as billing_staff_router
from connect.modules.tenants.api.routes import router as tenant_router
from connect.modules.tenants.api.setup_dependencies import TenantRuntime
from connect.modules.tenants.api.setup_routes import router as tenant_setup_router
from connect.modules.tenants.api.staff_routes import router as staff_router
from connect.modules.tenants.infrastructure.directory import SqlMembershipDirectory
from connect.modules.tenants.infrastructure.invitation_desk import SqlInvitationDesk
from connect.modules.tenants.infrastructure.registrar import SqlOrganizationRegistrar
from connect.modules.tenants.infrastructure.staff_repository import (
    SqlOrganizationInvitationDesk,
    SqlTenantCatalog,
)
from connect.platform.auth.hydra import HydraTokenVerifier
from connect.platform.common.ids import new_id
from connect.platform.config.settings import Settings, load_settings
from connect.platform.observability.logging import configure_logging
from connect.platform.observability.telemetry import configure_telemetry
from connect.platform.persistence.databases import get_databases, set_databases
from connect.platform.persistence.engine import get_platform_sessionmaker, get_sessionmaker
from connect.platform.security.secrets import build_secret_box


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("x-request-id") or str(new_id())
        structlog.contextvars.bind_contextvars(request_id=request_id)
        try:
            response = await call_next(request)
        finally:
            structlog.contextvars.clear_contextvars()
        response.headers["x-request-id"] = request_id
        return response


def concierge_handlers(settings: Settings) -> ConciergeHandlers:
    """Build the public concierge once per process. Its limits live in memory."""
    voice_agent = VapiVoiceAgent(
        api_key=settings.vapi_api_key,
        assistant_id=settings.vapi_concierge_assistant_id,
        phone_number_id=settings.vapi_phone_number_id,
    )
    return build_handlers(
        model=AnthropicLanguageModel(
            api_key=settings.anthropic_api_key,
            model=settings.concierge_model,
        ),
        notifier=EmailLeadNotifier(
            sender=build_email_sender(settings),
            to=settings.concierge_leads_to,
        ),
        voice_agent=voice_agent if voice_agent.configured else None,
        voice_log=SqlVoiceCallLog(get_platform_sessionmaker(settings))
        if voice_agent.configured
        else None,
        voice_daily_cap=settings.voice_call_daily_cap,
        voice_number_cooldown=timedelta(hours=settings.voice_call_number_cooldown_hours),
        lead_store=SqlLeadStore(get_platform_sessionmaker(settings)),
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or load_settings()
    configure_logging(resolved)
    configure_telemetry(resolved)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        yield
        # Engines belong to this event loop: close them with it.
        await set_databases(None)

    app = FastAPI(title="Connect Answer AI", version="0.1.0", lifespan=lifespan)
    app.state.settings = resolved
    app.state.concierge = concierge_handlers(resolved)
    identity = IdentityRuntime(
        hasher=Argon2PasswordHasher(),
        policy=sign_in_policy(resolved),
        directory=SqlMembershipDirectory,
        registrar=SqlOrganizationRegistrar,
        invitation_desk=SqlInvitationDesk,
        organization_invitation_desk=SqlOrganizationInvitationDesk,
    )
    app.state.identity = identity
    app.state.tenants = TenantRuntime(people_directory=SqlPeopleDirectory)
    app.state.plans = PlansRuntime(
        payments=build_payments(resolved),
        card_form_key=resolved.fluidpay_public_key if resolved.fluidpay_api_key else "",
        card_form_url=resolved.fluidpay_base_url,
        tenants=SqlTenantCatalog,
        audit=audit_recorder,
        member_role=member_role,
        setup_complete=setup_check(get_databases(resolved)),
        free_hire_emails=resolved.free_hire_email_set,
    )
    app.state.outreach = OutreachRuntime(
        member_role=member_role,
        has_employee=has_employee,
        google=GoogleMailClient(),
        microsoft=build_microsoft_mail(resolved),
        # Without a real public address Google could not send people back, so the
        # mailbox stays switched off rather than showing a localhost address.
        secrets=build_secret_box(resolved.secret_key if resolved.api_public_url_usable else ""),
        api_public_url=resolved.api_public_url,
        web_base_url=resolved.web_base_url,
        writer=build_writer(resolved),
        pages=SafePageReader(),
    )
    app.state.session_authenticator = SqlSessionAuthenticator(
        get_sessionmaker(resolved), policy=identity.policy, directory=identity.directory
    )
    if resolved.hydra_public_url:
        # Platform access tokens from the BFF (ADR-003).
        app.state.hydra_verifier = HydraTokenVerifier(
            issuer=resolved.hydra_public_url, audience=resolved.hydra_audience
        )
        app.state.token_resolver = SqlTokenPrincipalResolver(
            get_sessionmaker(resolved), directory=identity.directory
        )
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["x-request-id"],
    )
    install_error_handlers(app)
    app.include_router(health_router)

    @app.get("/health/ready", tags=["health"])
    async def ready() -> dict[str, str]:
        return await readiness(resolved)

    app.include_router(identity_router, prefix="/api/v1")
    app.include_router(tenant_router, prefix="/api/v1")
    app.include_router(tenant_setup_router, prefix="/api/v1")
    app.include_router(staff_router, prefix="/api/v1")
    app.include_router(billing_staff_router, prefix="/api/v1")
    app.include_router(billing_client_router, prefix="/api/v1")
    app.include_router(employees_router, prefix="/api/v1")
    app.include_router(outreach_router, prefix="/api/v1")
    app.include_router(outreach_mailbox_router, prefix="/api/v1")
    app.include_router(outreach_reply_router, prefix="/api/v1")
    app.include_router(outreach_brain_router, prefix="/api/v1")
    app.include_router(outreach_email_router, prefix="/api/v1")
    app.include_router(outreach_report_router, prefix="/api/v1")
    app.include_router(outreach_track_router, prefix="/api/v1")
    app.include_router(outreach_public_router, prefix="/api/v1")
    app.include_router(concierge_router, prefix="/api/v1")
    return app
