"""The messages on an order, sending later and the order status form over HTTP, with the
intake desk in memory. The wording is changed on the messaging routes
(`test_messaging_api.py`)."""

import asyncio
import base64
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake"
FIRST_PAGE = CPAP_FAX.split("\f")[0]


def _client(*, administrator: bool = True) -> tuple[TestClient, World]:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=USER, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(USER, administrator=administrator),
        desk=world.desk,
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


def test_the_timeline_send_later_cancel_and_the_form() -> None:
    http, world = _client()
    case = asyncio.run(world.one(FIRST_PAGE))
    shown = http.get(f"{BASE}/cases/{case.id}")
    assert shown.json()["form_reference"] == world.case(case).form_reference

    timeline = http.get(f"{BASE}/cases/{case.id}/messages").json()
    assert timeline["kinds"]["follow_up"] == "Follow-up after the setup"
    assert [m["kind"] for m in timeline["messages"]][-1] == "order_received"
    request = next(m for m in timeline["messages"] if m["kind"] == "doctor_request")
    assert (request["status_label"], request["channel"], request["audience"]) == (
        "Sent",
        "fax",
        "doctor",
    )

    refused = http.post(
        f"{BASE}/cases/{case.id}/messages",
        json={"kind": "follow_up", "channel": "text", "send_at": None},
    )
    assert refused.status_code == 400 and "no recorded consent" in refused.text

    assert case.patient_id is not None
    asyncio.run(
        world.patients.save_consent(TENANT, case.patient_id, Consent(text=True, phone="5550100142"))
    )
    later = (NOW + timedelta(hours=2)).isoformat()
    scheduled = http.post(
        f"{BASE}/cases/{case.id}/messages",
        json={"kind": "follow_up", "channel": "text", "send_at": later},
    )
    assert scheduled.status_code == 200, scheduled.text
    first = scheduled.json()["messages"][0]
    assert (first["kind"], first["status"], first["by_person"]) == ("follow_up", "scheduled", True)

    cancelled = http.post(f"{BASE}/cases/{case.id}/messages/{first['id']}/cancel", json={})
    assert cancelled.status_code == 200
    assert cancelled.json()["messages"][0]["status_label"] == "Cancelled"

    form = http.get(f"{BASE}/cases/{case.id}/form")
    assert form.status_code == 200, form.text
    payload = form.json()
    assert payload["content_type"] == "application/pdf"
    assert payload["file_name"].startswith("order-status-OS-")
    assert base64.b64decode(payload["data"]).startswith(b"%PDF")
