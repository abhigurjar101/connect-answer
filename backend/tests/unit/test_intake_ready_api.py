"""Client wireframes W12 to W14 over HTTP, with the intake desk in memory: the case header,
the clean order check, Save draft, Send reminder now, the message preview, "Opened" on the
messages and the permission each new route asks for. All data is invented."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.application.ready import ReadyDesk
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake"


def _client() -> tuple[TestClient, World]:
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
        steps=world.desk_steps(),
        ready=ReadyDesk(world.store, world.engine, now=lambda: world.clock),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


async def _waiting_for_patient(world: World):  # type: ignore[no-untyped-def]
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    await world.patients.save_consent(
        TENANT, case.patient_id, Consent(text=True, phone="5550100142")
    )
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("retry", {}), by=USER)
    return world.case(case)


def test_the_header_clean_order_preview_and_reminder_over_http() -> None:
    http, world = _client()
    case = asyncio.run(_waiting_for_patient(world))

    header = http.get(f"{BASE}/cases/{case.id}/header")
    assert header.status_code == 200, header.text
    body = header.json()
    assert body["page_count"] == 2 and body["fax_number"] == ""
    assert body["ack"]["state"] == "not_sent"

    clean = http.get(f"{BASE}/cases/{case.id}/clean-order")
    assert clean.status_code == 200, clean.text
    assert [line["key"] for line in clean.json()["lines"]] == [
        "documents",
        "rules",
        "rx",
        "same_similar",
        "eligibility",
        "prior_auth",
    ]

    preview = http.get(
        f"{BASE}/cases/{case.id}/messages/preview",
        params={"kind": "registration_link", "channel": "text"},
    )
    assert preview.status_code == 200, preview.text
    shown = preview.json()
    assert shown["stop_line"] is True and shown["segments"] >= 1
    assert "[secure link]" in shown["body"]

    too_soon = http.post(f"{BASE}/cases/{case.id}/patient-steps/remind")
    assert too_soon.status_code == 409, too_soon.text
    world.later(hours=25)
    sent = http.post(f"{BASE}/cases/{case.id}/patient-steps/remind")
    assert sent.status_code == 200, sent.text

    listed = http.get(f"{BASE}/cases/{case.id}/messages").json()["messages"]
    assert any(m["kind"] == "registration_link" and m["attempt"] >= 1 for m in listed)
    assert all(m["opened"] is False for m in listed)


def test_save_draft_over_http() -> None:
    http, world = _client()
    case = asyncio.run(world.one())
    world.later(hours=25)
    asyncio.run(world.engine.run_due(TENANT))
    items = [i for i in world.store.needs.values() if i.case_id == case.id and i.state == "open"]
    assert items
    wrong = http.put(f"{BASE}/cases/{case.id}/drafts/{items[0].id}", json={"values": {"x": "1"}})
    # Only a "Field to confirm" item takes a draft, and only its own fields.
    assert wrong.status_code == 400, wrong.text
    empty = http.get(f"{BASE}/cases/{case.id}/drafts/{items[0].id}")
    assert empty.status_code == 200 and empty.json()["values"] == {}


def test_each_new_route_asks_for_its_permission() -> None:
    app = create_app(Settings(env="local", anthropic_api_key=""))
    paths = app.openapi()["paths"]
    prefix = "/api/v1/tenants/{tenant_id}/intake"
    wanted = {
        ("get", "/cases/{case_id}/header"): ("intake.orders", "read"),
        ("get", "/cases/{case_id}/clean-order"): ("intake.orders", "read"),
        ("get", "/cases/{case_id}/drafts/{item_id}"): ("intake.orders", "read"),
        ("get", "/cases/{case_id}/messages/preview"): ("intake.orders", "read"),
    }
    for (method, path), (code, level) in wanted.items():
        declared = paths[prefix + path][method]["x-required-permission"]
        assert declared == {"code": code, "level": level}, path
    review = paths[prefix + "/cases/{case_id}/messages"]["post"]["x-required-permission"]
    for method, path in (
        ("put", "/cases/{case_id}/drafts/{item_id}"),
        ("post", "/cases/{case_id}/patient-steps/remind"),
    ):
        assert paths[prefix + path][method]["x-required-permission"] == review, path
