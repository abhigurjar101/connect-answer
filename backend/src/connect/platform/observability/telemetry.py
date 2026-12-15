"""OpenTelemetry and Sentry setup. Both stay off until their settings are present.

Traces go over OTLP to the cluster's OpenTelemetry collector (blueprint 02: "Azure Monitor
via the OTel collector"), which redacts again and forwards them (D48). Spans carry the route,
the SQL statement shape and the outbound host. Every span is scrubbed before it leaves the
process: URLs keep only their host and route template (a path can hold a token, a search a
patient's name), exception
events keep only the exception type, and error statuses keep no description, because an
exception message can carry a patient's details.
"""

from collections.abc import Sequence
from urllib.parse import urlsplit, urlunsplit

from fastapi import FastAPI
from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import Status

from connect.platform.config.settings import Settings

_URL_KEYS = ("url.full", "http.url")
_PATH_KEYS = ("url.path", "http.target")
_QUERY_KEYS = ("url.query",)
_configured = False


def _host_only(url: str, route: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, route, "", ""))


def scrubbed(span: ReadableSpan) -> ReadableSpan:
    """The span without real paths, query strings, exception messages or error
    descriptions. A path can carry a token or an id (`/outreach/t/o/{token}`), so a URL
    keeps only its host and, for our own routes, the route template."""
    attributes = dict(span.attributes or {})
    route = attributes.get("http.route")
    template = route if isinstance(route, str) else ""
    for key in _URL_KEYS:
        if isinstance(attributes.get(key), str):
            attributes[key] = _host_only(str(attributes[key]), template)
    for key in _PATH_KEYS:
        if key in attributes:
            if template:
                attributes[key] = template
            else:
                attributes.pop(key)
    for key in _QUERY_KEYS:
        attributes.pop(key, None)
    events = [
        Event(
            event.name,
            {"exception.type": (event.attributes or {}).get("exception.type", "")},
            event.timestamp,
        )
        if event.name == "exception"
        else event
        for event in span.events
    ]
    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=attributes,
        events=events,
        links=span.links,
        kind=span.kind,
        status=Status(span.status.status_code),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


class ScrubbingExporter(SpanExporter):
    """Hands each span to `inner` only after `scrubbed`."""

    def __init__(self, inner: SpanExporter) -> None:
        self._inner = inner

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._inner.export([scrubbed(span) for span in spans])

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)


def configure_telemetry(settings: Settings, app: FastAPI | None = None) -> None:
    global _configured
    if settings.sentry_dsn:
        import sentry_sdk

        sentry_sdk.init(dsn=settings.sentry_dsn, environment=settings.env, send_default_pii=False)
    endpoint = settings.otel_exporter_otlp_endpoint
    if not endpoint:
        return
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    if not _configured:
        _configured = True
        resource = Resource.create(
            {"service.name": "connect-answer-ai", "deployment.environment": settings.env}
        )
        provider = TracerProvider(resource=resource)
        exporter = OTLPSpanExporter(endpoint=endpoint, insecure=not endpoint.startswith("https"))
        provider.add_span_processor(BatchSpanProcessor(ScrubbingExporter(exporter)))
        trace.set_tracer_provider(provider)
        # Bound SQL values can hold patient data: statements only, never their parameters.
        AsyncPGInstrumentor(capture_parameters=False).instrument()
        HTTPXClientInstrumentor().instrument()
    if app is not None:
        FastAPIInstrumentor.instrument_app(app, excluded_urls="health,health/live,health/ready")
