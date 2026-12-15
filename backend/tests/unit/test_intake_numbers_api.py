"""Intake's numbers report and usage over HTTP, with the store in memory and the
database's counts canned: what the routes return and the permission each asks for. All
data is invented."""

import asyncio
from datetime import date

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.numbers import (
    Denial,
    FaxCounts,
    IntakeNumbers,
    UsageCount,
)
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.modules.intake.tests.test_numbers import CannedFigures
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake"


def _client(figures: CannedFigures | None) -> tuple[TestClient, World]:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=USER, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(USER, administrator=True),
        desk=IntakeDesk(world.store, world.engine, files=world.files, now=lambda: world.clock),
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
        numbers=IntakeNumbers(world.store, figures, now=lambda: world.clock),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


def test_the_report_returns_every_number_with_its_meaning() -> None:
    figures = CannedFigures()
    figures.fax_counts = FaxCounts(received=4, failed=1, pages=9)
    figures.denied = [Denial(TENANT, None, "P1", "", "Chart notes missing")]
    http, world = _client(figures)
    asyncio.run(world.one())

    found = http.get(f"{BASE}/report", params={"start": "2026-11-01", "end": "2026-11-23"})
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["time_zone"] == "America/New_York"
    assert (body["start"], body["end"]) == ("2026-11-01", "2026-11-23")
    assert body["exception_percent"] == 25 and body["touchless_percent"] is None
    assert body["faxes"]["pages"] == 9
    assert body["denials"][0]["bucket"] == "missing_notes"
    assert body["denials"][0]["payer"] == "Sample Health"
    assert body["rejections"][0] == {
        "key": "missing_notes",
        "label": "Missing notes or records",
        "count": 1,
    }
    assert len(body["orders_now"]) == 1 and body["orders_now"][0]["patient"] == "T.S."
    assert body["fax_kinds"][0]["label"] == "New order"
    assert body["document_kinds"][0]["label"] == "Prescription"
    assert {"touchless", "revenue_waiting", "rejections"} <= set(body["means"])

    backwards = http.get(f"{BASE}/report", params={"start": "2026-11-02", "end": "2026-11-01"})
    assert backwards.status_code == 400


def test_usage_returns_days_months_and_units() -> None:
    figures = CannedFigures()
    figures.usage_rows = [UsageCount(date(2026, 11, 3), "faxes_received", 2)]
    http, _world = _client(figures)
    found = http.get(f"{BASE}/usage")
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["start"] == "2026-11-01" and len(body["days"]) == 23
    assert body["months"][0]["counts"]["faxes_received"] == 2
    assert body["months"][0]["counts"]["ai_calls"] == 0
    assert body["units"][0]["key"] == "faxes_received"


def test_without_the_database_counts_the_routes_say_so() -> None:
    http, _world = _client(None)
    assert http.get(f"{BASE}/report").status_code == 404
    assert http.get(f"{BASE}/usage").status_code == 404


def test_the_report_needs_reports_read_and_usage_needs_settings_read() -> None:
    app = create_app(Settings(env="local", anthropic_api_key=""))
    paths = app.openapi()["paths"]
    prefix = "/api/v1/tenants/{tenant_id}/intake"
    assert paths[prefix + "/report"]["get"]["x-required-permission"] == {
        "code": "intake.reports",
        "level": "read",
    }
    assert paths[prefix + "/usage"]["get"]["x-required-permission"] == {
        "code": "intake.settings",
        "level": "read",
    }
    # The numbers it extends ask for the same permission as before.
    assert paths[prefix + "/numbers"]["get"]["x-required-permission"]["code"] == "intake.reports"
