"""FastAPI application factory."""

from collections.abc import Awaitable, Callable

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from connect.hosts.api.errors import install_error_handlers
from connect.hosts.api.health import readiness
from connect.hosts.api.health import router as health_router
from connect.integrations.email.smtp import SmtpEmailSender
from connect.integrations.llm.anthropic.client import AnthropicLanguageModel
from connect.modules.concierge.api.dependencies import ConciergeHandlers, build_handlers
from connect.modules.concierge.api.routes import router as concierge_router
from connect.modules.concierge.infrastructure.email_notifier import EmailLeadNotifier
from connect.modules.tenants.api.routes import router as tenant_router
from connect.platform.common.ids import new_id
from connect.platform.config.settings import Settings, load_settings
from connect.platform.observability.logging import configure_logging
from connect.platform.observability.telemetry import configure_telemetry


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
    return build_handlers(
        model=AnthropicLanguageModel(
            api_key=settings.anthropic_api_key,
            model=settings.concierge_model,
        ),
        notifier=EmailLeadNotifier(
            sender=SmtpEmailSender(
                host=settings.smtp_host,
                port=settings.smtp_port,
                sender=settings.email_from,
            ),
            to=settings.concierge_leads_to,
        ),
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or load_settings()
    configure_logging(resolved)
    configure_telemetry(resolved)
    app = FastAPI(title="Connect Answer AI", version="0.1.0")
    app.state.settings = resolved
    app.state.concierge = concierge_handlers(resolved)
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
    def ready() -> dict[str, str]:
        return readiness(resolved)

    app.include_router(tenant_router, prefix="/api/v1")
    app.include_router(concierge_router, prefix="/api/v1")
    return app
