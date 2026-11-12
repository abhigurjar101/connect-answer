"""OpenTelemetry and Sentry setup. Both stay off until their settings are present."""

from connect.platform.config.settings import Settings


def configure_telemetry(settings: Settings) -> None:
    if settings.sentry_dsn:
        import sentry_sdk

        sentry_sdk.init(dsn=settings.sentry_dsn, environment=settings.env, send_default_pii=False)
    if not settings.otel_exporter_otlp_endpoint:
        return
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider

    provider = TracerProvider(resource=Resource.create({"service.name": "connect-answer-ai"}))
    trace.set_tracer_provider(provider)
