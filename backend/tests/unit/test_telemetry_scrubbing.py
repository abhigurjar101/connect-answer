"""Spans leave the process without patient details (D48): no query strings (a search can
hold a name), no exception messages, no error descriptions. All values are invented."""

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Status, StatusCode

from connect.platform.observability.telemetry import ScrubbingExporter

NAME = "Jane Fictional"


def test_query_strings_exception_messages_and_error_descriptions_are_dropped() -> None:
    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(ScrubbingExporter(memory)))
    tracer = provider.get_tracer("test")

    with tracer.start_as_current_span(
        "GET /contacts",
        attributes={
            "url.full": f"https://app.example.test/api/v1/tenants/t/contacts?search={NAME}",
            "http.target": f"/api/v1/tenants/t/contacts?search={NAME}",
            "url.query": f"search={NAME}",
            "http.route": "/api/v1/tenants/{tenant_id}/contacts",
        },
    ) as span:
        span.record_exception(ValueError(f"Key (name)=({NAME}) already exists"))
        span.set_status(Status(StatusCode.ERROR, f"ValueError: {NAME}"))

    (kept,) = memory.get_finished_spans()
    assert NAME not in repr(kept.to_json())
    attributes = kept.attributes or {}
    assert attributes["url.full"] == (
        "https://app.example.test/api/v1/tenants/{tenant_id}/contacts"
    )
    assert attributes["http.target"] == "/api/v1/tenants/{tenant_id}/contacts"
    assert "url.query" not in attributes
    assert attributes["http.route"] == "/api/v1/tenants/{tenant_id}/contacts"
    (event,) = kept.events
    assert dict(event.attributes or {}) == {"exception.type": "ValueError"}
    assert kept.status.status_code is StatusCode.ERROR
    assert kept.status.description is None


def test_a_token_in_a_path_never_leaves_and_an_outbound_url_keeps_only_its_host() -> None:
    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(ScrubbingExporter(memory)))
    tracer = provider.get_tracer("test")
    token = "tok-fictional-0123456789"
    with tracer.start_as_current_span(
        "GET /api/v1/outreach/t/o/{token}",
        attributes={
            "url.path": f"/api/v1/outreach/t/o/{token}",
            "http.target": f"/api/v1/outreach/t/o/{token}",
            "http.route": "/api/v1/outreach/t/o/{token}",
        },
    ):
        pass
    with tracer.start_as_current_span(
        "GET", attributes={"url.full": f"https://payer.example.test/members/{token}?x=1"}
    ):
        pass

    server, client = memory.get_finished_spans()
    assert token not in repr(server.to_json()) and token not in repr(client.to_json())
    assert (server.attributes or {})["url.path"] == "/api/v1/outreach/t/o/{token}"
    assert (client.attributes or {})["url.full"] == "https://payer.example.test"
